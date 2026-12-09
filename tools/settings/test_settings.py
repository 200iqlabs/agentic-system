"""Tests for the generated block of the harness settings file —
run with `tools/py -m unittest tools/settings/test_settings.py`.

Each test writes sources, a configuration and a settings file into a throwaway directory and
runs the real script on it. Git is not needed: the root is passed.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The neutral configuration the tests were written for: tools/_neutral/ keeps it, and the configuration
# beside this file is this repository's own, which the tool reads by default.
NEUTRAL_CONFIG = HERE.parents[1] / "tools" / "_neutral" / "tools" / "settings" / "config.yaml"
SCRIPT = HERE / "settings.py"
FOUNDATION_ROOT = HERE.parents[1]


def group(command: str, **extra) -> dict:
    return {**extra, "hooks": [{"type": "command", "command": command, "timeout": 5}]}


START = group("tools/py tools/state/line.py")
END = group("tools/py tools/state/close.py")
STATUS = {"type": "command", "command": "tools/py tools/state/line.py"}
OWN_START = group("echo my own start hook")
OWN_TOOL = group("echo my own tool hook", matcher="Bash")
OWN_KEYS = {"permissions": {"allow": ["Bash(tools/*)"]}, "model": "some-model"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.settings = self.root / ".claude" / "settings.json"
        self.write_json("tools/settings/foundation.json",
                        {"description": "test source",
                         "hooks": {"SessionStart": [START], "SessionEnd": [END]},
                         "statusLine": STATUS})
        self.configure(["tools/settings/foundation.json"])

    def tearDown(self):
        self.tmp.cleanup()

    def write_json(self, rel: str, data) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def configure(self, sources: list[str], own_keys: list[str] | None = None) -> None:
        path = self.root / "config.yaml"
        lines = ["sources:"] + [f"  - {s}" for s in sources] if sources else ["sources: []"]
        if own_keys:
            lines += ["own_keys:"] + [f"  - {k}" for k in own_keys]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def run_tool(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args, "--root", str(self.root),
             "--config", str(self.root / "config.yaml")],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=self.root)

    def build(self, *args: str) -> subprocess.CompletedProcess:
        return self.run_tool("build", *args)

    def check(self) -> subprocess.CompletedProcess:
        return self.run_tool("check")

    def read(self) -> dict:
        return json.loads(self.settings.read_text(encoding="utf-8"))

    def assert_clean(self) -> None:
        proc = self.check()
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stdout + proc.stderr)

    def finding(self) -> list[str]:
        proc = self.check()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        lines = proc.stdout.splitlines()
        self.assertEqual(len(lines), 1, proc.stdout)
        parts = lines[0].split("\t")
        self.assertEqual(len(parts), 4, lines[0])
        self.assertEqual(parts[0], "ERROR")
        self.assertEqual(parts[2], ".claude/settings.json")
        return parts


class Build(Base):
    def test_a_file_that_does_not_exist_is_created_with_the_block_and_the_marker(self):
        proc = self.build()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.read()
        self.assertEqual(data["hooks"], {"SessionStart": [START], "SessionEnd": [END]})
        self.assertEqual(data["statusLine"], STATUS)
        self.assertEqual(data["AUTO"]["groups"], [{"event": "SessionStart", "count": 1},
                                                  {"event": "SessionEnd", "count": 1}])
        self.assertEqual(data["AUTO"]["keys"], ["statusLine"])
        self.assertEqual(data["AUTO"]["sources"], ["tools/settings/foundation.json"])
        self.assert_clean()

    def test_the_marker_names_events_as_values_never_as_keys(self):
        # Claude Code 2.1.285 switches the whole file off when any object in it, under any
        # name, has the key `PreToolUse` with a value that is not a list (README.md).
        self.write_json("tools/settings/foundation.json", {"hooks": {"PreToolUse": [START]}})
        self.build()

        def keys(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    yield key
                    yield from keys(value)
            elif isinstance(node, list):
                for item in node:
                    yield from keys(item)

        self.assertNotIn("PreToolUse", set(keys(self.read()["AUTO"])))
        self.assertEqual(self.read()["AUTO"]["groups"], [{"event": "PreToolUse", "count": 1}])

    def test_the_marker_stands_before_the_block_and_own_keys_before_the_marker(self):
        self.write_json(".claude/settings.json", {"hooks": {"PreToolUse": [OWN_TOOL]}, **OWN_KEYS})
        self.build()
        self.assertEqual(list(self.read()),
                         ["permissions", "model", "AUTO", "hooks", "statusLine"])

    def test_own_keys_and_own_hook_groups_are_kept_and_go_after_the_generated_ones(self):
        self.write_json(".claude/settings.json",
                        {**OWN_KEYS, "hooks": {"SessionStart": [OWN_START], "PreToolUse": [OWN_TOOL]}})
        self.build()
        data = self.read()
        self.assertEqual(data["permissions"], OWN_KEYS["permissions"])
        self.assertEqual(data["model"], "some-model")
        self.assertEqual(data["hooks"]["SessionStart"], [START, OWN_START])
        self.assertEqual(data["hooks"]["PreToolUse"], [OWN_TOOL])
        self.assert_clean()

    def test_a_second_build_writes_nothing(self):
        self.write_json(".claude/settings.json", {**OWN_KEYS, "hooks": {"SessionStart": [OWN_START]}})
        self.build()
        first = self.settings.read_bytes()
        proc = self.build()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("up to date", proc.stdout)
        self.assertEqual(self.settings.read_bytes(), first)

    def test_hooks_already_typed_into_the_file_are_adopted_not_doubled(self):
        # The first build in a repository whose file already holds the block's hooks by hand.
        self.write_json(".claude/settings.json",
                        {**OWN_KEYS, "hooks": {"SessionStart": [START, OWN_START], "SessionEnd": [END]},
                         "statusLine": STATUS})
        self.assertEqual(self.finding()[1], "missing")
        self.build()
        data = self.read()
        self.assertEqual(data["hooks"], {"SessionStart": [START, OWN_START], "SessionEnd": [END]})
        self.assertEqual(data["AUTO"]["groups"], [{"event": "SessionStart", "count": 1},
                                                  {"event": "SessionEnd", "count": 1}])
        self.assert_clean()

    def test_a_changed_source_replaces_the_block_and_keeps_own_groups(self):
        self.write_json(".claude/settings.json", {"hooks": {"SessionStart": [OWN_START]}})
        self.build()
        newer = group("tools/py tools/state/line.py --fresh")
        self.write_json("tools/settings/foundation.json",
                        {"hooks": {"SessionStart": [newer], "Stop": [END]}})
        parts = self.finding()
        self.assertEqual(parts[1], "stale")
        self.assertEqual(self.build().returncode, 0)
        data = self.read()
        self.assertEqual(data["hooks"], {"SessionStart": [newer, OWN_START], "Stop": [END]})
        self.assertNotIn("statusLine", data)
        self.assertNotIn("SessionEnd", data["hooks"])
        self.assert_clean()

    def test_two_sources_are_joined_in_order(self):
        self.write_json("tools/settings/department.json", {"hooks": {"SessionStart": [END]}})
        self.configure(["tools/settings/foundation.json", "tools/settings/department.json"])
        self.build()
        self.assertEqual(self.read()["hooks"]["SessionStart"], [START, END])
        self.assertEqual(self.read()["AUTO"]["groups"], [{"event": "SessionStart", "count": 2},
                                                          {"event": "SessionEnd", "count": 1}])
        self.assert_clean()

    def test_no_sources_take_the_block_and_the_marker_out_and_leave_the_rest(self):
        self.write_json(".claude/settings.json", {**OWN_KEYS, "hooks": {"SessionStart": [OWN_START]}})
        self.build()
        self.configure([])
        self.assertEqual(self.build().returncode, 0)
        self.assertEqual(self.read(), {**OWN_KEYS, "hooks": {"SessionStart": [OWN_START]}})
        self.assert_clean()

    def test_no_sources_and_no_marker_leave_the_file_as_it_was_typed(self):
        self.settings.parent.mkdir(parents=True)
        typed = '{"model":   "some-model"}\n'
        self.settings.write_text(typed, encoding="utf-8")
        self.configure([])
        self.assertEqual(self.build().returncode, 0)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), typed)

    def test_stdout_prints_the_file_and_writes_nothing(self):
        proc = self.build("--stdout")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["hooks"]["SessionStart"], [START])
        self.assertFalse(self.settings.exists())

    def test_a_dry_run_writes_nothing(self):
        proc = self.build("--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("dry run", proc.stdout)
        self.assertFalse(self.settings.exists())


class OwnAndGenerated(Base):
    """Where the repository's own entries meet the block — nothing lost, nothing doubled."""

    def test_an_own_group_that_moves_into_a_source_is_not_doubled(self):
        self.write_json(".claude/settings.json",
                        {"hooks": {"SessionStart": [OWN_START], "Stop": [OWN_TOOL]}})
        self.build()
        self.write_json("tools/settings/foundation.json",
                        {"hooks": {"SessionStart": [START, OWN_START], "SessionEnd": [END],
                                   "Stop": [OWN_TOOL]},
                         "statusLine": STATUS})
        self.assertEqual(self.build().returncode, 0)
        data = self.read()
        self.assertEqual(data["hooks"]["SessionStart"], [START, OWN_START])
        self.assertEqual(data["hooks"]["Stop"], [OWN_TOOL])
        self.assert_clean()

    def test_a_key_the_source_gains_later_does_not_replace_the_files_own(self):
        mine = {"type": "command", "command": "echo mine"}
        self.write_json("tools/settings/foundation.json", {"hooks": {"SessionStart": [START]}})
        self.write_json(".claude/settings.json", {"statusLine": mine})
        self.assertEqual(self.build().returncode, 0)
        self.write_json("tools/settings/foundation.json",
                        {"hooks": {"SessionStart": [START]}, "statusLine": STATUS})
        typed = self.settings.read_bytes()
        proc = self.build()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("own_keys", proc.stderr)
        self.assertEqual(self.settings.read_bytes(), typed)

    def test_a_key_listed_as_the_repositorys_own_is_left_to_it_for_good(self):
        mine = {"type": "command", "command": "echo mine"}
        self.write_json(".claude/settings.json", {"statusLine": mine})
        self.configure(["tools/settings/foundation.json"], own_keys=["statusLine"])
        self.assertEqual(self.build().returncode, 0)
        data = self.read()
        self.assertEqual(data["statusLine"], mine)
        self.assertEqual(data["AUTO"]["keys"], [])
        self.assertEqual(data["hooks"]["SessionStart"], [START])
        self.assert_clean()

    def test_a_lost_marker_is_said_when_groups_are_kept_as_own(self):
        self.build()
        data = self.read()
        data.pop("AUTO")
        self.write_json(".claude/settings.json", data)
        newer = group("tools/py tools/state/line.py --fresh")
        self.write_json("tools/settings/foundation.json", {"hooks": {"SessionStart": [newer]}})
        proc = self.build("--force")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("carried no marker", proc.stdout)
        self.assertEqual(self.read()["hooks"]["SessionStart"], [newer, START])

    def test_a_marker_that_names_other_sources_than_the_configuration_is_stale(self):
        self.build()
        (self.root / "tools/settings/foundation.json").rename(self.root / "tools/settings/moved.json")
        self.configure(["tools/settings/moved.json"])
        self.assertEqual(self.finding()[1], "stale")
        self.assertEqual(self.build().returncode, 0)
        self.assertEqual(self.read()["AUTO"]["sources"], ["tools/settings/moved.json"])
        self.assert_clean()

    @unittest.skipIf(not hasattr(Path, "symlink_to") or sys.platform == "win32",
                     "needs symbolic links")
    def test_a_settings_file_that_is_a_link_stays_a_link(self):
        real = self.root / "shared" / "settings.json"
        real.parent.mkdir()
        real.write_text(json.dumps(OWN_KEYS), encoding="utf-8")
        self.settings.parent.mkdir(parents=True)
        self.settings.symlink_to(real)
        proc = self.build()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(self.settings.is_symlink())
        self.assertIn("AUTO", json.loads(real.read_text(encoding="utf-8")))
        self.assertIn(".claude/settings.json", proc.stdout)
        self.assert_clean()


class EditedByHand(Base):
    def edit(self, change) -> bytes:
        self.write_json(".claude/settings.json", {**OWN_KEYS, "hooks": {"SessionStart": [OWN_START]}})
        self.build()
        data = self.read()
        change(data)
        self.write_json(".claude/settings.json", data)
        return self.settings.read_bytes()

    def assert_refused(self, typed: bytes) -> None:
        proc = self.build()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("edited by hand", proc.stderr)
        self.assertEqual(self.settings.read_bytes(), typed)

    def test_a_changed_command_inside_the_block_is_reported_and_build_refuses(self):
        def change(data):
            data["hooks"]["SessionStart"][0]["hooks"][0]["command"] = "echo patched by hand"
        typed = self.edit(change)
        parts = self.finding()
        self.assertEqual(parts[1], "edited")
        self.assertIn("hooks.SessionStart", parts[3])
        self.assert_refused(typed)

    def test_a_changed_generated_key_is_reported(self):
        typed = self.edit(lambda data: data["statusLine"].update(command="echo mine"))
        parts = self.finding()
        self.assertEqual(parts[1], "edited")
        self.assertIn("statusLine", parts[3])
        self.assert_refused(typed)

    def test_an_own_group_put_before_the_generated_ones_is_reported(self):
        typed = self.edit(lambda data: data["hooks"]["SessionEnd"].insert(0, OWN_TOOL))
        self.assertEqual(self.finding()[1], "edited")
        self.assert_refused(typed)

    def test_a_removed_generated_group_is_reported(self):
        typed = self.edit(lambda data: data["hooks"].pop("SessionEnd"))
        parts = self.finding()
        self.assertEqual(parts[1], "edited")
        self.assertIn("hooks.SessionEnd", parts[3])
        self.assert_refused(typed)

    def test_an_own_group_added_after_the_generated_ones_is_not_an_edit(self):
        self.edit(lambda data: data["hooks"]["SessionStart"].append(OWN_TOOL))
        self.assert_clean()

    def test_an_own_key_changed_is_not_an_edit(self):
        self.edit(lambda data: data.update(model="another-model"))
        self.assert_clean()

    def test_force_says_what_it_took_out_and_doubles_nothing(self):
        self.write_json("tools/settings/foundation.json",
                        {"hooks": {"SessionStart": [START, END]}})
        self.write_json(".claude/settings.json", {})
        self.build()
        data = self.read()
        data["hooks"]["SessionStart"].insert(0, OWN_TOOL)
        self.write_json(".claude/settings.json", data)
        proc = self.build("--force")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read()["hooks"]["SessionStart"], [START, END])
        self.assertIn("overwritten in hooks.SessionStart: echo my own tool hook", proc.stdout)
        self.assert_clean()

    def test_force_writes_the_block_again_and_keeps_what_lies_after_it(self):
        def change(data):
            data["hooks"]["SessionStart"][0]["hooks"][0]["command"] = "echo patched by hand"
        self.edit(change)
        proc = self.build("--force")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read()["hooks"]["SessionStart"], [START, OWN_START])
        self.assert_clean()

    def test_a_status_line_of_the_files_own_is_not_taken_over_silently(self):
        self.write_json(".claude/settings.json", {"statusLine": {"type": "command", "command": "echo mine"}})
        typed = self.settings.read_bytes()
        proc = self.build()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("statusLine", proc.stderr)
        self.assertEqual(self.settings.read_bytes(), typed)
        self.assertEqual(self.build("--force").returncode, 0)
        self.assertEqual(self.read()["statusLine"], STATUS)


class RejectedByTheHarness(Base):
    """Shapes Claude Code was measured to switch a whole settings file off on (README.md)."""

    def findings(self) -> list[list[str]]:
        proc = self.check()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        return [line.split("\t") for line in proc.stdout.splitlines()]

    def test_an_object_with_the_key_pretooluse_and_no_list_is_reported_wherever_it_stands(self):
        self.build()
        data = self.read()
        data["notes"] = {"counts": {"PreToolUse": 1}}
        self.write_json(".claude/settings.json", data)
        rows = self.findings()
        self.assertEqual([(r[0], r[1], r[2]) for r in rows],
                         [("ERROR", "rejected", ".claude/settings.json")])
        self.assertIn("`notes.counts.PreToolUse`", rows[0][3])

    def test_a_list_under_pretooluse_is_the_harnesss_own_shape(self):
        self.build()
        data = self.read()
        data["hooks"]["PreToolUse"] = [OWN_TOOL]
        data["notes"] = {"PreToolUse": []}
        self.write_json(".claude/settings.json", data)
        self.assert_clean()

    def test_a_timeout_that_is_not_a_number_is_reported(self):
        self.build()
        data = self.read()
        data["hooks"]["Stop"] = [{"hooks": [{"type": "command", "command": "echo x", "timeout": "five"}]}]
        self.write_json(".claude/settings.json", data)
        rows = self.findings()
        self.assertEqual(rows[0][1], "rejected")
        self.assertIn("hooks.Stop[0].hooks[0].timeout", rows[0][3])

    def test_the_stations_own_settings_file_is_checked_too(self):
        self.build()
        self.write_json(".claude/settings.local.json", {"memo": {"PreToolUse": "later"}})
        rows = self.findings()
        self.assertEqual((rows[0][1], rows[0][2]), ("rejected", ".claude/settings.local.json"))

    def test_a_source_is_checked_too(self):
        bad = {"hooks": [{"type": "command", "command": "echo x", "timeout": "5"}]}
        self.write_json("tools/settings/foundation.json", {"hooks": {"SessionStart": [bad]}})
        rows = self.findings()
        self.assertIn(("rejected", "tools/settings/foundation.json"), [(r[1], r[2]) for r in rows])

    def test_build_says_so_when_the_file_it_writes_holds_such_a_shape(self):
        self.write_json(".claude/settings.json", {"notes": {"PreToolUse": 1}})
        proc = self.build()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("a shape the harness rejects", proc.stdout)

    def test_the_marker_the_tool_writes_never_holds_such_a_shape(self):
        self.write_json("tools/settings/foundation.json",
                        {"hooks": {"PreToolUse": [START], "SessionStart": [START]}})
        self.build()
        self.assert_clean()


class CannotRun(Base):
    def assert_exit_2(self, proc: subprocess.CompletedProcess, word: str) -> None:
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn(word, proc.stderr)
        self.assertEqual(proc.stdout, "")

    def test_a_settings_file_that_is_not_json_is_left_alone(self):
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text("{ not json", encoding="utf-8")
        self.assert_exit_2(self.build(), "not valid JSON")
        self.assert_exit_2(self.check(), "not valid JSON")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{ not json")

    def test_a_source_setting_a_key_it_may_not_is_refused(self):
        self.write_json("tools/settings/foundation.json", {"permissions": {"allow": ["Bash(*)"]}})
        self.assert_exit_2(self.build(), "permissions")
        self.assertFalse(self.settings.exists())

    def test_one_key_set_by_two_sources_is_refused(self):
        self.write_json("tools/settings/department.json", {"statusLine": STATUS})
        self.configure(["tools/settings/foundation.json", "tools/settings/department.json"])
        self.assert_exit_2(self.build(), "two sources")

    def test_a_source_that_does_not_exist_is_named(self):
        self.configure(["tools/settings/gone.json"])
        self.assert_exit_2(self.check(), "tools/settings/gone.json")


class Shipped(unittest.TestCase):
    """The source and the configuration the foundation ships."""

    def test_the_shipped_source_builds_a_block_the_check_accepts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "tools/settings").mkdir(parents=True)
            shutil.copy2(HERE / "foundation.json", root / "tools/settings" / "foundation.json")
            shutil.copy2(NEUTRAL_CONFIG, root / "tools/settings" / "config.yaml")
            for command in ("build", "check"):
                proc = subprocess.run(
                    [sys.executable, str(SCRIPT), command, "--root", str(root),
                     "--config", str(root / "tools/settings/config.yaml")],
                    capture_output=True, text=True, encoding="utf-8", errors="replace")
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("AUTO", json.loads((root / ".claude/settings.json").read_text(encoding="utf-8")))

    def test_the_shipped_settings_file_passes_the_check_of_rejected_shapes(self):
        sys.path.insert(0, str(HERE))
        try:
            import settings as tool
        finally:
            sys.path.pop(0)
        for rel in (".claude/settings.json", "tools/settings/foundation.json"):
            data = json.loads((FOUNDATION_ROOT / rel).read_text(encoding="utf-8"))
            self.assertEqual(tool.rejected_shapes(data), [], rel)

    def test_every_script_the_shipped_source_starts_exists_and_starts_through_the_entry_point(self):
        source = json.loads((HERE / "foundation.json").read_text(encoding="utf-8"))
        commands = [hook["command"] for groups in source.get("hooks", {}).values()
                    for group in groups for hook in group["hooks"]]
        if "statusLine" in source:
            commands.append(source["statusLine"]["command"])
        self.assertTrue(commands)
        for command in commands:
            words = [w.strip('"') for w in command.split()]
            paths = [w.split("}/", 1)[1] for w in words if "}/" in w]
            self.assertEqual(paths[0], "tools/py", command)
            for rel in paths:
                self.assertTrue((FOUNDATION_ROOT / rel).is_file(), f"{rel} (from: {command})")


if __name__ == "__main__":
    unittest.main()
