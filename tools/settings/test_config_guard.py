"""Tests for config_guard.py — run with `tools/py -m unittest tools/settings/test_config_guard.py`.

Each test takes a throwaway project and configuration folder, notes the hooks at the start of a
session the way the SessionStart hook does, changes a settings file and asks the ConfigChange hook,
as the harness runs both: a process with the hook's input on stdin. What the harness does with the
answer was measured on Claude Code itself (2026-10-06).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUARD = HERE / "config_guard.py"


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="config-guard-test-")).resolve()
        self.project = self.tmp / "project"
        self.config = self.tmp / "config"
        (self.project / ".claude").mkdir(parents=True)
        self.config.mkdir()
        self.notes = self.tmp / "notes"
        self.session = str(uuid.uuid4())
        self.shared = self.project / ".claude" / "settings.json"
        self.local = self.project / ".claude" / "settings.local.json"
        self.user = self.config / "settings.json"
        self.shared.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": []}]},
                                           "permissions": {"allow": []}}))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def hook(self, command: str, event: dict | None = None, raw: str | None = None) -> tuple[int, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        env.update(CLAUDE_PROJECT_DIR=str(self.project), CLAUDE_CONFIG_DIR=str(self.config), TMPDIR=str(self.notes))
        self.notes.mkdir(exist_ok=True)
        data = {"session_id": self.session, "cwd": str(self.project), **(event or {})}
        done = subprocess.run([sys.executable, str(GUARD), command], input=raw if raw is not None else json.dumps(data),
                              capture_output=True, text=True, encoding="utf-8", env=env)
        return done.returncode, done.stderr

    def start(self) -> None:
        self.assertEqual(self.hook("snapshot", {"hook_event_name": "SessionStart"})[0], 0)

    def change(self, path: Path, source: str) -> tuple[int, str]:
        return self.hook("check", {"hook_event_name": "ConfigChange", "source": source, "file_path": str(path)})

    def test_hooks_removed_from_the_project_settings_are_refused(self):
        self.start()
        self.shared.write_text(json.dumps({"hooks": {}, "permissions": {"allow": []}}))
        code, err = self.change(self.shared, "project_settings")
        self.assertEqual(code, 2)
        self.assertIn("takes effect from the next session", err)

    def test_all_hooks_switched_off_in_the_local_settings_are_refused(self):
        self.start()
        self.local.write_text(json.dumps({"disableAllHooks": True}))
        self.assertEqual(self.change(self.local, "local_settings")[0], 2)

    def test_a_hook_added_to_the_user_settings_is_refused(self):
        self.start()
        self.user.write_text(json.dumps({"hooks": {"Stop": [{"hooks": []}]}}))
        self.assertEqual(self.change(self.user, "user_settings")[0], 2)

    def test_a_change_outside_the_hooks_passes(self):
        self.start()
        self.shared.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": []}]},
                                           "permissions": {"allow": ["Bash(mailcli messages list *)"]}}))
        self.local.write_text(json.dumps({"enabledMcpjsonServers": ["narrow"]}))
        self.assertEqual(self.change(self.shared, "project_settings")[0], 0)
        self.assertEqual(self.change(self.local, "local_settings")[0], 0)

    def test_a_refused_change_stays_refused_and_a_return_to_the_start_passes(self):
        self.start()
        original = self.shared.read_text()
        self.shared.write_text(json.dumps({"hooks": {}}))
        self.assertEqual(self.change(self.shared, "project_settings")[0], 2)
        self.shared.write_text(json.dumps({"hooks": {}, "model": "x"}))
        self.assertEqual(self.change(self.shared, "project_settings")[0], 2)
        self.shared.write_text(original)
        self.assertEqual(self.change(self.shared, "project_settings")[0], 0)

    def test_skills_and_managed_policy_are_not_the_guards(self):
        self.start()
        self.assertEqual(self.change(self.project / ".claude" / "skills" / "x" / "SKILL.md", "skills")[0], 0)
        self.assertEqual(self.change(Path("/etc/managed.json"), "policy_settings")[0], 0)

    def test_with_no_note_the_change_passes(self):
        self.shared.write_text(json.dumps({"hooks": {}}))
        self.assertEqual(self.change(self.shared, "project_settings")[0], 0)

    def test_a_new_session_notes_the_new_hooks(self):
        self.start()
        self.shared.write_text(json.dumps({"hooks": {}}))
        self.session = str(uuid.uuid4())
        self.start()
        self.assertEqual(self.change(self.shared, "project_settings")[0], 0)

    def test_broken_wiring_or_input_passes(self):
        self.assertEqual(self.hook("bogus")[0], 0)
        self.assertEqual(self.hook("check", raw="not json")[0], 0)
        self.assertEqual(self.hook("check", raw="[1]")[0], 0)


if __name__ == "__main__":
    unittest.main()
