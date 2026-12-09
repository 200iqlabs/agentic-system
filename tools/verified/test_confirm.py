"""Tests for confirm.py — run with `tools/py -m unittest tools/verified/test_confirm.py`.

Each test builds a throwaway repository: a git checkout with one entity, the linter's
confirmation scope and a task schema naming the owners. The tool is called in-process
through main(), except once through the command line, so the exit code the command's
caller sees is checked too. Every header the tool writes is read back the way check #23
reads it — through the linter's own check, not a second opinion written here.
"""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import confirm  # noqa: E402

import yaml  # noqa: E402

CONFIG = {
    "scan_roots": [{"path": "context/projects"}],
    "verified_scope": {"dirs": ["data", "deliverables"]},
}
SCHEMA = {
    "owners": ["alice", "bob", "everyone"],
    "default_owner": "alice",
    "shared_owner": "everyone",
}
FACT = "context/projects/ALPHA/data/fact.md"
HEADED = "---\ntitle: \"Pricing note\"\n---\n\nThe price is 9 000.\n"


class ConfirmFixture(unittest.TestCase):
    """A throwaway git checkout the tool resolves as its repository root."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.saved_cwd = os.getcwd()
        os.chdir(self.root)
        self.config = self.dump("lint-config.yaml", CONFIG)
        self.schema = self.dump("task-schema.yaml", SCHEMA)

    def tearDown(self):
        os.chdir(self.saved_cwd)
        self.tmp.cleanup()

    def dump(self, relpath: str, data: dict) -> str:
        path = os.path.join(self.root, relpath)
        with open(path, "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, allow_unicode=True)
        return path

    def write(self, relpath: str, text: str) -> str:
        path = os.path.join(self.root, *relpath.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        return path

    def read(self, relpath: str) -> str:
        with open(os.path.join(self.root, *relpath.split("/")), encoding="utf-8",
                  newline="") as fh:
            return fh.read()

    def confirm(self, relpath: str, *extra: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        argv = [relpath, "--config", self.config, "--schema", self.schema, *extra]
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = confirm.main(argv)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def entries(self, relpath: str) -> list[dict]:
        text = self.read(relpath)
        header = yaml.safe_load(text.split("---\n")[1])
        verified = header["verified"]
        return verified if isinstance(verified, list) else [verified]

    def lint_findings(self) -> list:
        lint = confirm.lint_module()
        saved, lint.REPO_ROOT = lint.REPO_ROOT, self.root
        try:
            findings: list = []
            lint.check_verified_shape(CONFIG, None, findings)
            return findings
        finally:
            lint.REPO_ROOT = saved


class CommandRouteTest(ConfirmFixture):
    """What the person's own invocation writes has not changed."""

    def test_command_entry_carries_no_chat_key(self):
        self.write(FACT, HEADED)
        code, out, _ = self.confirm(FACT)
        self.assertEqual(code, 0)
        [entry] = self.entries(FACT)
        self.assertEqual(entry["by"], "human:alice")
        self.assertEqual(set(entry), {"by", "at"})
        self.assertNotIn("chat:", out)
        self.assertEqual(self.lint_findings(), [])


class ChatRouteTest(ConfirmFixture):
    """A confirmation given in chat is written by the same tool, with the words it rests on."""

    def test_words_are_recorded_under_chat(self):
        self.write(FACT, HEADED)
        words = "Tak, potwierdzam treść fact.md"
        code, out, _ = self.confirm(FACT, "--owner", "bob", "--chat", words)
        self.assertEqual(code, 0)
        [entry] = self.entries(FACT)
        self.assertEqual(entry["by"], "human:bob")
        self.assertEqual(entry["chat"], words)
        self.assertIn("chat:", out)
        self.assertEqual(self.lint_findings(), [])

    def test_words_that_look_like_yaml_come_back_exactly(self):
        self.write(FACT, HEADED)
        words = 'yes: "fact.md" is right # all of it\nand the price too'
        code, _, _ = self.confirm(FACT, "--chat", words)
        self.assertEqual(code, 0)
        [entry] = self.entries(FACT)
        self.assertEqual(entry["chat"], words)
        # one line per key, whatever the words hold, so the block stays readable
        chat_lines = [l for l in self.read(FACT).splitlines() if l.strip().startswith("chat:")]
        self.assertEqual(len(chat_lines), 1)
        self.assertEqual(self.lint_findings(), [])

    def test_words_are_trimmed_not_rewritten(self):
        self.write(FACT, HEADED)
        self.confirm(FACT, "--chat", "   potwierdzam fact.md  \n")
        [entry] = self.entries(FACT)
        self.assertEqual(entry["chat"], "potwierdzam fact.md")

    def test_a_bare_numbered_approval_is_recorded_as_it_stands(self):
        # "1 - ok" to a numbered question that named the file is a confirmation; the entry
        # quotes it as written, with no reason added and nothing expanded.
        self.write(FACT, HEADED)
        self.assertEqual(self.confirm(FACT, "--chat", "1 - ok")[0], 0)
        [entry] = self.entries(FACT)
        self.assertEqual(entry["chat"], "1 - ok")
        self.assertEqual(self.lint_findings(), [])

    def test_empty_words_are_refused_and_the_file_is_untouched(self):
        self.write(FACT, HEADED)
        for words in ("", "   ", "\n\t"):
            with self.subTest(words=words):
                code, _, err = self.confirm(FACT, "--chat", words)
                self.assertEqual(code, 1)
                self.assertIn("no words", err)
                self.assertEqual(self.read(FACT), HEADED)

    def test_chat_entry_is_appended_after_a_command_entry(self):
        self.write(FACT, HEADED)
        self.confirm(FACT)
        first = self.entries(FACT)[0]
        self.confirm(FACT, "--owner", "bob", "--chat", "potwierdzam")
        entries = self.entries(FACT)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0], first)
        self.assertEqual((entries[1]["by"], entries[1]["chat"]), ("human:bob", "potwierdzam"))
        self.assertEqual(self.lint_findings(), [])

    def test_existing_chat_entry_survives_the_next_append(self):
        self.write(FACT, HEADED)
        words = "ok: to jest # dobre"
        self.confirm(FACT, "--chat", words)
        self.confirm(FACT, "--owner", "bob")
        entries = self.entries(FACT)
        self.assertEqual(entries[0]["chat"], words)
        self.assertNotIn("chat", entries[1])

    def test_file_without_a_header_gets_one_and_keeps_its_body(self):
        body = "# Note\n\nThe price is 9 000.\n"
        self.write(FACT, body)
        code, _, _ = self.confirm(FACT, "--chat", "potwierdzam")
        self.assertEqual(code, 0)
        self.assertTrue(self.read(FACT).endswith("---\n\n" + body))
        self.assertEqual(self.entries(FACT)[0]["chat"], "potwierdzam")

    def test_scope_is_refused_the_same_way_with_words(self):
        archived = "context/projects/ALPHA/archive/data/old.md"
        self.write(archived, HEADED)
        code, _, err = self.confirm(archived, "--chat", "potwierdzam old.md")
        self.assertEqual(code, 1)
        self.assertIn("put down", err)
        self.assertEqual(self.read(archived), HEADED)

    def test_shared_owner_is_refused_the_same_way_with_words(self):
        self.write(FACT, HEADED)
        code, _, err = self.confirm(FACT, "--owner", "everyone", "--chat", "potwierdzam")
        self.assertEqual(code, 1)
        self.assertIn("shared_owner", err)
        self.assertEqual(self.read(FACT), HEADED)


class UnconfiguredScopeTest(ConfirmFixture):
    """A config with no scope is refused with the lines that turn confirmations on.

    A repository whose config shipped `verified_scope: {}` keeps that value after /update-tools,
    so the refusal is the one place its owner learns what to write.
    """

    HINT = "    verified_scope:\n      dirs: [data, deliverables]\n      exclude: {}\n"

    def refused(self, config: dict) -> str:
        self.config = self.dump("lint-config.yaml", config)
        self.write(FACT, HEADED)
        code, out, err = self.confirm(FACT)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(self.read(FACT), HEADED)
        return err

    def test_an_empty_scope_names_the_file_and_the_lines_to_write(self):
        err = self.refused({**CONFIG, "verified_scope": {}})
        self.assertIn(self.config, err)
        self.assertIn(self.HINT, err)
        self.assertIn("/update-tools", err)
        self.assertIn("nothing was written", err)

    def test_a_missing_scope_is_refused_the_same_way(self):
        err = self.refused({k: v for k, v in CONFIG.items() if k != "verified_scope"})
        self.assertIn(self.HINT, err)

    def test_the_lines_written_as_named_make_the_file_confirmable(self):
        self.refused({**CONFIG, "verified_scope": {}})
        hinted = yaml.safe_load(self.HINT)
        self.config = self.dump("lint-config.yaml", {**CONFIG, **hinted})
        code, _, _ = self.confirm(FACT)
        self.assertEqual(code, 0)
        self.assertEqual(self.entries(FACT)[0]["by"], "human:alice")

    SHIPPED = HERE.parent / "_client" / "tools" / "context-lint" / "config.yaml"

    @unittest.skipUnless(SHIPPED.is_file(), "the clients' starting configuration lies only in the vendor's "
                                            "repository; a release does not carry it")
    def test_the_named_scope_is_the_one_the_foundation_ships_to_a_client(self):
        with open(self.SHIPPED, encoding="utf-8") as fh:
            shipped = (yaml.safe_load(fh) or {}).get("verified_scope") or {}
        self.assertEqual(list(confirm.SHIPPED_SCOPE_DIRS), shipped["dirs"])


class StationIdentityTest(ConfirmFixture):
    """The actor is the person at this station, not whoever the shared contract defaults to."""

    def station(self, text: str) -> None:
        self.write("CLAUDE.local.md", text)

    def test_station_person_is_the_actor_when_no_owner_is_passed(self):
        self.station("My notes.\n\nperson: bob\n")
        self.write(FACT, HEADED)
        self.assertEqual(self.confirm(FACT, "--chat", "potwierdzam")[0], 0)
        self.assertEqual(self.entries(FACT)[0]["by"], "human:bob")

    def test_explicit_owner_wins_over_the_station(self):
        self.station("person: bob\n")
        self.write(FACT, HEADED)
        self.confirm(FACT, "--owner", "alice")
        self.assertEqual(self.entries(FACT)[0]["by"], "human:alice")

    def test_station_naming_an_unknown_id_is_refused_with_the_file_named(self):
        self.station("person: zoe\n")
        self.write(FACT, HEADED)
        code, _, err = self.confirm(FACT, "--chat", "potwierdzam")
        self.assertEqual(code, 1)
        self.assertIn("CLAUDE.local.md", err)
        self.assertIn("zoe", err)
        self.assertEqual(self.read(FACT), HEADED)

    def test_station_naming_the_shared_owner_is_refused(self):
        self.station("person: everyone\n")
        self.write(FACT, HEADED)
        code, _, err = self.confirm(FACT)
        self.assertEqual(code, 1)
        self.assertIn("CLAUDE.local.md", err)
        self.assertEqual(self.read(FACT), HEADED)


DEPT_SCHEMA = {
    **SCHEMA,
    "departments": {"roots": ["departments"], "marker": "box.yaml", "projects_dir": "projects"},
}
DEPT_CONFIG = {
    **CONFIG,
    "task_registry": {"schema": "task-schema.yaml"},
}
DEPT_FACT = "departments/SALES/data/contract.md"
PROJECT_FACT = "departments/SALES/projects/LAUNCH/deliverables/offer.md"
CUSTOMER_FACT = "departments/SALES/customers/ACME/data/terms.md"


class DepartmentLayoutTest(ConfirmFixture):
    """Files in departments are confirmable exactly where check #23 walks them.

    Both layouts are declared at once, the way a repository moving to departments has them:
    a flat root in the config and a department root in the task contract, which the linter
    adds to the roots it walks. The command must see the same trees, by both routes.
    """

    def setUp(self):
        super().setUp()
        self.config = self.dump("lint-config.yaml", DEPT_CONFIG)
        self.schema = self.dump("task-schema.yaml", DEPT_SCHEMA)
        self.write("departments/SALES/box.yaml", "collections:\n  customers:\n    shape: folder\n")

    def walked_findings(self) -> list:
        """Check #23 over the roots the linter itself builds for this config."""
        lint = confirm.lint_module()
        saved, lint.REPO_ROOT = lint.REPO_ROOT, self.root
        try:
            config = lint.load_config(self.config)
            lint.apply_layout(config)
            findings: list = []
            lint.check_verified_shape(config, None, findings)
            return findings
        finally:
            lint.REPO_ROOT = saved

    def test_department_project_and_collection_files_are_confirmed(self):
        for relpath in (DEPT_FACT, PROJECT_FACT, CUSTOMER_FACT, FACT):
            self.write(relpath, HEADED)
        self.assertEqual(self.confirm(DEPT_FACT)[0], 0)
        self.assertEqual(self.confirm(PROJECT_FACT, "--chat", "potwierdzam offer.md")[0], 0)
        self.assertEqual(self.confirm(CUSTOMER_FACT, "--chat", "1 - ok")[0], 0)
        self.assertEqual(self.confirm(FACT)[0], 0)
        self.assertEqual(self.entries(DEPT_FACT)[0]["by"], "human:alice")
        self.assertEqual(self.entries(PROJECT_FACT)[0]["chat"], "potwierdzam offer.md")
        self.assertEqual(self.entries(CUSTOMER_FACT)[0]["chat"], "1 - ok")
        self.assertEqual(self.walked_findings(), [])

    def test_the_linter_walks_what_the_command_writes_there(self):
        # Proof the agreement is real and not two silences: a malformed entry in the same
        # department tree is reported by the check the confirmation relies on.
        broken = "departments/SALES/data/broken.md"
        self.write(broken, "---\nverified:\n  - by: alice\n---\n\nNo kind on the actor.\n")
        self.assertIn(broken, [f.path for f in self.walked_findings()])

    def test_put_down_material_in_a_department_is_still_refused(self):
        archived = "departments/SALES/archive/data/old.md"
        self.write(archived, HEADED)
        code, _, err = self.confirm(archived, "--chat", "potwierdzam old.md")
        self.assertEqual(code, 1)
        self.assertIn("put down", err)
        self.assertEqual(self.read(archived), HEADED)

    def test_unreadable_layout_keeps_every_root_the_config_names(self):
        # The layout is an addition, never a new way to fail: with the task contract
        # unreadable the flat root still takes confirmations, and a department file is
        # refused with the reason instead of a bare "outside the scope".
        self.config = self.dump("lint-config.yaml",
                                {**CONFIG, "task_registry": {"schema": "missing-schema.yaml"}})
        self.write(FACT, HEADED)
        self.write(DEPT_FACT, HEADED)
        self.assertEqual(self.confirm(FACT, "--chat", "potwierdzam fact.md")[0], 0)
        code, out, err = self.confirm(DEPT_FACT)
        self.assertEqual(code, 1)
        self.assertIn("missing-schema.yaml", err)
        self.assertEqual(out, "")
        self.assertEqual(self.read(DEPT_FACT), HEADED)


COMPANY_FACT = "company/data/policy.md"
COMPANY_DELIVERABLE = "company/deliverables/2026/plan.md"


class CompanyLayoutTest(DepartmentLayoutTest):
    """The company the task contract names is confirmable where check #23 walks it — a
    single entity, not a scope, so it is in neither of the config's lists."""

    def setUp(self):
        super().setUp()
        self.schema = self.dump("task-schema.yaml", {**DEPT_SCHEMA, "company": "company"})
        self.write("company/status.md", "# Status\n")

    def test_company_files_are_confirmed_and_walked(self):
        for relpath in (COMPANY_FACT, COMPANY_DELIVERABLE):
            self.write(relpath, HEADED)
        self.assertEqual(self.confirm(COMPANY_FACT)[0], 0)
        self.assertEqual(self.confirm(COMPANY_DELIVERABLE, "--chat", "potwierdzam plan.md")[0], 0)
        self.assertEqual(self.entries(COMPANY_FACT)[0]["by"], "human:alice")
        self.assertEqual(self.walked_findings(), [])
        broken = "company/data/broken.md"
        self.write(broken, "---\nverified:\n  - by: alice\n---\n\nNo kind on the actor.\n")
        self.assertIn(broken, [f.path for f in self.walked_findings()])

    def test_company_outside_the_contract_is_refused(self):
        self.schema = self.dump("task-schema.yaml", DEPT_SCHEMA)
        self.write(COMPANY_FACT, HEADED)
        code, _, err = self.confirm(COMPANY_FACT)
        self.assertEqual(code, 1)
        self.assertIn("outside the confirmable scope", err)
        self.assertEqual(self.read(COMPANY_FACT), HEADED)

    def test_put_down_material_in_the_company_is_still_refused(self):
        archived = "company/communication/data/note.md"
        self.write(archived, HEADED)
        code, _, err = self.confirm(archived)
        self.assertEqual(code, 1)
        self.assertIn("put down", err)


JUDGE_PATTERNS = ["reviews/judges/**/LABELS.md", "departments/*/reviews/judges/**/LABELS.md"]
DEPT_LABELS = "departments/SALES/reviews/judges/loss-or-gain/LABELS.md"
ROOT_LABELS = "reviews/judges/role-widening/run-2026-10-11/LABELS.md"


class NamedFileTest(DepartmentLayoutTest):
    """A file a pattern of `verified_scope.files` names is confirmable wherever it lies, and
    check #23 walks it there — a judge's label record beside the judge it certifies."""

    def setUp(self):
        super().setUp()
        scope = {**CONFIG["verified_scope"], "files": JUDGE_PATTERNS}
        self.config_data = {**DEPT_CONFIG, "verified_scope": scope}
        self.config = self.dump("lint-config.yaml", self.config_data)

    def walked_findings(self) -> list:
        lint = confirm.lint_module()
        saved, lint.REPO_ROOT = lint.REPO_ROOT, self.root
        try:
            config = lint.load_config(self.config)
            lint.apply_layout(config)
            findings: list = []
            lint.check_verified_shape(config, None, findings)
            return findings
        finally:
            lint.REPO_ROOT = saved

    def test_label_records_in_a_department_and_the_foundation_are_confirmed_and_walked(self):
        for relpath in (DEPT_LABELS, ROOT_LABELS):
            self.write(relpath, HEADED)
        self.assertEqual(self.confirm(DEPT_LABELS)[0], 0)
        self.assertEqual(self.confirm(ROOT_LABELS, "--chat", "potwierdzam etykiety")[0], 0)
        self.assertEqual(self.entries(DEPT_LABELS)[0]["by"], "human:alice")
        self.assertEqual(self.entries(ROOT_LABELS)[0]["chat"], "potwierdzam etykiety")
        self.assertEqual(self.walked_findings(), [])
        # The agreement is real: a malformed entry in either place is reported.
        broken = "---\nverified:\n  - by: alice\n---\n\nNo kind on the actor.\n"
        self.write(DEPT_LABELS, broken)
        self.write(ROOT_LABELS, broken)
        self.assertEqual(sorted({f.path for f in self.walked_findings()}),
                         sorted([DEPT_LABELS, ROOT_LABELS]))

    def test_a_file_beside_the_named_one_is_refused(self):
        beside = "departments/SALES/reviews/judges/loss-or-gain/README.md"
        self.write(beside, HEADED)
        code, _, err = self.confirm(beside)
        self.assertEqual(code, 1)
        self.assertIn("outside the confirmable scope", err)
        self.assertIn("reviews/judges/**/LABELS.md", err)
        self.assertEqual(self.read(beside), HEADED)

    def test_put_down_material_still_outranks_a_pattern(self):
        archived = "reviews/judges/role-widening/archive/LABELS.md"
        self.write(archived, HEADED)
        code, _, err = self.confirm(archived)
        self.assertEqual(code, 1)
        self.assertIn("put down", err)
        self.assertEqual(self.read(archived), HEADED)

    def test_without_patterns_the_label_record_stays_refused(self):
        self.config = self.dump("lint-config.yaml", DEPT_CONFIG)
        self.write(DEPT_LABELS, HEADED)
        code, _, err = self.confirm(DEPT_LABELS)
        self.assertEqual(code, 1)
        self.assertIn("outside the confirmable scope", err)
        self.assertEqual(self.read(DEPT_LABELS), HEADED)


class CommandLineTest(ConfirmFixture):
    """The exit code a caller sees, through the real entry point."""

    def run_cli(self, *extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(HERE / "confirm.py"), FACT,
             "--config", self.config, "--schema", self.schema, *extra],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def test_exit_codes(self):
        self.write(FACT, HEADED)
        refused = self.run_cli("--chat", " ")
        self.assertEqual(refused.returncode, 1, refused.stderr)
        self.assertEqual(self.read(FACT), HEADED)
        written = self.run_cli("--chat", "potwierdzam fact.md")
        self.assertEqual(written.returncode, 0, written.stderr)
        self.assertEqual(self.entries(FACT)[0]["chat"], "potwierdzam fact.md")


if __name__ == "__main__":
    unittest.main()
