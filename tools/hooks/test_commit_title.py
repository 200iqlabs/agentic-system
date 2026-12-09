"""Tests for the title-length check in tools/hooks/commit-msg.
Run with `tools/py -m unittest tools/hooks/test_commit_title.py`.

The real hook runs in a throwaway repository that holds a copy of text_length.py and a settings
file of a chosen variant, with a stand-in `tools/py`. What is known exactly: a long title is
refused under variants `a` and `b` with a message that says what to shorten, passes under
`report`, a short one never starts Python at all, and a merge is not asked about its title.
"""

import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

# The bash on PATH: a bare "bash" makes Windows start WSL's bash from System32, which sees no Windows paths.
BASH = shutil.which("bash") or "bash"

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / "tools/hooks/commit-msg"
MODULE = REPO / "tools/context-lint/text_length.py"

SETTINGS = textwrap.dedent("""\
    variant: report
    enforce_commit_title: {enforce}
    baseline_commit: abc
    limits: {{commit_title: 100, commit_title_max: 200, decision_title: 100, task_title: 80, file_description: 200, status_closed_row: 300}}
    commit_title_guard: 60
    """)


@unittest.skipIf(shutil.which("bash") is None, "the hook is a bash script")
class CommitTitleHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.addCleanup(self.tmp.cleanup)
        (self.root / "tools/context-lint").mkdir(parents=True)
        shutil.copy(MODULE, self.root / "tools/context-lint/text_length.py")
        py = self.root / "tools/py"
        py.write_text(f'#!/usr/bin/env bash\ntouch "{self.root}/python-started"\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        py.chmod(py.stat().st_mode | stat.S_IXUSR)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def switch(self, enforce):
        (self.root / "tools/context-lint/text_length.yaml").write_text(
            SETTINGS.format(enforce="true" if enforce else "false"), encoding="utf-8")

    def commit_msg(self, message):
        msg = self.root / "MSG"
        msg.write_text(message, encoding="utf-8")
        return subprocess.run([BASH, str(HOOK), str(msg)], cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def started(self):
        return (self.root / "python-started").exists()

    LONG = "feat(x): " + "efekt zmiany opisany bardzo szczegółowo " * 4 + "\n\nTreść commita.\n"            # 169: a warning
    TOO_LONG = "feat(x): " + "efekt zmiany opisany bardzo szczegółowo " * 6 + "\n\nTreść commita.\n"        # 249: a refusal

    def test_a_title_over_the_first_limit_passes_with_a_warning_while_the_switch_is_on(self):
        self.switch(True)
        proc = self.commit_msg(self.LONG)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("skróć poniżej 100 znaków", proc.stderr)
        self.assertIn("treści commita", proc.stderr)

    def test_a_title_over_the_second_limit_is_refused_with_advice(self):
        self.switch(True)
        proc = self.commit_msg(self.TOO_LONG)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("hak go odrzuca", proc.stderr)
        self.assertIn("treści commita", proc.stderr)

    def test_a_long_title_passes_in_silence_while_the_switch_is_off(self):
        self.switch(False)
        for message in (self.LONG, self.TOO_LONG):
            proc = self.commit_msg(message)
            self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))

    def test_a_title_at_the_limit_passes_under_a(self):
        self.switch(True)
        proc = self.commit_msg("x" * 100 + "\n\n" + "treść " * 50 + "\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_a_short_title_does_not_start_python(self):
        self.switch(True)
        proc = self.commit_msg("fix(x): krótko\n\nDługa treść. " + "a" * 500 + "\n")
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(self.started())

    def test_comment_lines_and_blank_lines_before_the_title_are_skipped(self):
        self.switch(True)
        proc = self.commit_msg("# komentarz edytora\n\n" + self.TOO_LONG)
        self.assertEqual(proc.returncode, 1)

    def test_a_merge_is_not_asked_about_its_title(self):
        self.switch(True)
        (self.root / ".git/MERGE_HEAD").write_text("0" * 40 + "\n", encoding="utf-8")
        proc = self.commit_msg("Merge branch '" + "x" * 250 + "'\n")
        self.assertEqual(proc.returncode, 0)

    def test_a_broken_settings_file_lets_the_commit_through_with_a_warning(self):
        (self.root / "tools/context-lint/text_length.yaml").write_text("variant: off\n", encoding="utf-8")
        proc = self.commit_msg(self.LONG)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("niesprawdzona", proc.stderr)


if __name__ == "__main__":
    unittest.main()
