"""Tests of the deployment-configuration reader.

Run: tools/py -m unittest tools/deployment/test_deployment.py

Everything works on files written into a temporary folder and on an environment passed
in as a mapping: no `.env` is read, nothing is called, and the real environment of the
station is never consulted except where a test patches it.
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import deployment  # noqa: E402


class ToolDir(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tool = Path(self._tmp.name)

    def write(self, text: str) -> Path:
        path = self.tool / deployment.FILE_NAME
        path.write_text(text, encoding="utf-8")
        return path


class ReadTest(ToolDir):
    def test_flat_pairs_are_read_in_file_order(self) -> None:
        path = self.write("crm_base: base_123\nregister_table: table_9\n")
        self.assertEqual(list(deployment.read(path).items()),
                         [("crm_base", "base_123"), ("register_table", "table_9")])

    def test_a_missing_file_is_an_empty_mapping(self) -> None:
        self.assertEqual(deployment.read(self.tool / deployment.FILE_NAME), {})

    def test_comments_and_blank_lines_are_not_values(self) -> None:
        path = self.write("# crm_base: old\n\ncrm_base: base_123   # note: with a colon\n")
        self.assertEqual(deployment.read(path), {"crm_base": "base_123"})

    def test_a_key_with_an_empty_value_is_an_absent_key(self) -> None:
        path = self.write("crm_base:\nworkspace:    # to be filled in\nchat: -100123\n")
        self.assertEqual(deployment.read(path), {"chat": "-100123"})

    def test_a_value_keeps_its_colons_and_an_unspaced_hash(self) -> None:
        path = self.write("callback: https://localhost:8443/callback\n"
                          "entry: https://app.example.test/#/entries/{entry_id}\n")
        self.assertEqual(deployment.read(path), {
            "callback": "https://localhost:8443/callback",
            "entry": "https://app.example.test/#/entries/{entry_id}",
        })

    def test_a_quoted_value_keeps_a_spaced_hash_and_loses_its_quotes(self) -> None:
        path = self.write("label: \"north # south\"   # the comment starts here\n"
                          "other: 'a b'\n")
        self.assertEqual(deployment.read(path), {"label": "north # south", "other": "a b"})

    def test_anything_but_a_flat_pair_stops_the_read_naming_the_line(self) -> None:
        for body in ("bases:\n  crm: base_123\n",      # nesting
                     "crm_base: base_123\n- item\n",    # a list item
                     "crm_base:base_123\n",             # no space after the colon
                     "just a sentence\n",
                     "two words: value\n"):
            with self.subTest(body=body):
                path = self.write(body)
                with self.assertRaises(deployment.DeploymentError) as stop:
                    deployment.read(path)
                self.assertIn(str(path), str(stop.exception))
                self.assertRegex(str(stop.exception), r"line \d+")

    def test_a_key_written_twice_stops_the_read(self) -> None:
        path = self.write("crm_base: one\ncrm_base: two\n")
        with self.assertRaises(deployment.DeploymentError) as stop:
            deployment.read(path)
        self.assertIn("line 2", str(stop.exception))

    def test_a_yaml_library_reads_the_same_mapping(self) -> None:
        try:
            import yaml
        except ImportError:
            self.skipTest("no YAML library on this interpreter")
        path = self.write("# header\ncrm_base: base_123   # CRM_BASE_ID\n"
                          "callback: https://localhost:8443/callback\n"
                          "label: \"north # south\"\n")
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(deployment.read(path), {k: str(v) for k, v in loaded.items()})


class ResolveTest(ToolDir):
    def setUp(self) -> None:
        super().setUp()
        self.write("crm_base: base_shared\n")

    def test_a_station_with_no_override_gets_the_shared_value(self) -> None:
        self.assertEqual(deployment.resolve(self.tool, "crm_base", "CRM_BASE_ID", environ={}),
                         "base_shared")

    def test_the_station_variable_wins_over_the_file(self) -> None:
        env = {"CRM_BASE_ID": "base_test"}
        self.assertEqual(deployment.resolve(self.tool, "crm_base", "CRM_BASE_ID", environ=env),
                         "base_test")

    def test_variables_are_tried_in_the_order_given(self) -> None:
        env = {"LEGACY_BASE_ID": "base_legacy", "CRM_BASE_ID": "base_named"}
        self.assertEqual(
            deployment.resolve(self.tool, "crm_base", "CRM_BASE_ID", "LEGACY_BASE_ID", environ=env),
            "base_named")
        self.assertEqual(
            deployment.resolve(self.tool, "crm_base", "CRM_BASE_ID", "LEGACY_BASE_ID",
                               environ={"LEGACY_BASE_ID": "base_legacy"}),
            "base_legacy")

    def test_an_empty_or_blank_variable_is_an_unset_one(self) -> None:
        for empty in ("", "   "):
            self.assertEqual(
                deployment.resolve(self.tool, "crm_base", "CRM_BASE_ID",
                                   environ={"CRM_BASE_ID": empty}),
                "base_shared")

    def test_a_value_in_neither_home_is_an_error_naming_both(self) -> None:
        with self.assertRaises(deployment.DeploymentError) as stop:
            deployment.resolve(self.tool, "register_table", "REGISTER_TABLE_ID", environ={})
        message = str(stop.exception)
        self.assertIn("register_table", message)
        self.assertIn(deployment.FILE_NAME, message)
        self.assertIn("REGISTER_TABLE_ID", message)

    def test_a_default_is_returned_for_a_setting_the_tool_can_work_without(self) -> None:
        self.assertEqual(
            deployment.resolve(self.tool, "entry_address", "ENTRY_ADDRESS", default="", environ={}),
            "")

    def test_the_process_environment_is_the_default_source_of_overrides(self) -> None:
        with mock.patch.dict(os.environ, {"CRM_BASE_ID": "base_from_process"}):
            self.assertEqual(deployment.resolve(self.tool, "crm_base", "CRM_BASE_ID"),
                             "base_from_process")

    def test_a_missing_file_is_reported_as_a_missing_key_not_a_crash(self) -> None:
        (self.tool / deployment.FILE_NAME).unlink()
        with self.assertRaises(deployment.DeploymentError):
            deployment.resolve(self.tool, "crm_base", environ={})


class CommandTest(ToolDir):
    def run_command(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = deployment.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def setUp(self) -> None:
        super().setUp()
        self.write("crm_base: base_shared\nregister_table: table_9\n")

    def test_get_prints_the_value_alone(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "CRM_BASE_ID"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(self.run_command("get", str(self.tool), "crm_base"),
                             (0, "base_shared\n", ""))

    def test_get_ignores_a_station_variable_nobody_named(self) -> None:
        with mock.patch.dict(os.environ, {"CRM_BASE_ID": "base_test"}):
            code, out, _ = self.run_command("get", str(self.tool), "crm_base")
            self.assertEqual((code, out), (0, "base_shared\n"))
            code, out, _ = self.run_command("get", str(self.tool), "crm_base",
                                            "--override", "CRM_BASE_ID")
            self.assertEqual((code, out), (0, "base_test\n"))

    def test_get_of_an_absent_key_exits_one_with_a_message(self) -> None:
        code, out, err = self.run_command("get", str(self.tool), "workspace")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("workspace", err)

    def test_list_prints_every_pair(self) -> None:
        self.assertEqual(self.run_command("list", str(self.tool)),
                         (0, "crm_base: base_shared\nregister_table: table_9\n", ""))

    def test_list_of_a_tool_without_the_file_exits_one(self) -> None:
        (self.tool / deployment.FILE_NAME).unlink()
        code, out, err = self.run_command("list", str(self.tool))
        self.assertEqual((code, out), (1, ""))
        self.assertIn(deployment.FILE_NAME, err)


class MainBranchTest(ToolDir):
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(deployment, "HERE", self.tool)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_repository_file_names_the_main_branch(self) -> None:
        (self.tool / deployment.FILE_NAME).write_text("main_branch: trunk\n", encoding="utf-8")
        self.assertEqual(deployment.main_branch(environ={}), "trunk")

    def test_the_variable_wins_over_the_file(self) -> None:
        (self.tool / deployment.FILE_NAME).write_text("main_branch: trunk\n", encoding="utf-8")
        self.assertEqual(deployment.main_branch(environ={"DEPLOYMENT_MAIN_BRANCH": "master"}), "master")

    def test_with_neither_the_branch_is_main(self) -> None:
        self.assertEqual(deployment.main_branch(environ={}), "main")
        (self.tool / deployment.FILE_NAME).write_text("main_branch:\n", encoding="utf-8")
        self.assertEqual(deployment.main_branch(environ={}), "main")


if __name__ == "__main__":
    unittest.main()
