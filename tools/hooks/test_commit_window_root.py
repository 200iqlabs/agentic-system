"""The commit-message window's journal written from a copy of its code — run with
`tools/py -m unittest tools/hooks/test_commit_window_root.py`.

A hook may run a copy of commit_window.py taken out of the git index, from a temporary directory.
The journal lives in the station's state directory, keyed by the repository's root; keyed by the
copy's folder instead, every commit would write a journal of its own that the weekly review —
which runs the repository's file from the root — never reads. The state directory of the test
lies in its own temporary folder (XDG_STATE_HOME), never the station's.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CODE = ("tools/hooks/commit_window.py", "tools/hooks/deployment.yaml", "tools/state/patch.py")
CODE_DIRS = ("tools/common", "tools/deployment")


class HeldCopy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="window-root-")).resolve()
        self.held = self.tmp / "held"
        self.disk = self.tmp / "disk"              # the repository's own code, beside its data
        self.root = self.disk
        for base in (self.held, self.disk):
            for rel in CODE:
                (base / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / rel, base / rel)
            for rel in CODE_DIRS:
                shutil.copytree(REPO / rel, base / rel, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True)
        self.state = self.tmp / "state"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_window(self, base: Path, *args: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "AGENT_STATE_DIR"}
        env.update(XDG_STATE_HOME=str(self.state), PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, str(base / "tools/hooks/commit_window.py"), *args], cwd=self.root,
                              capture_output=True, text=True, encoding="utf-8", env=env)

    def journal(self, base: Path, *args: str) -> list[dict]:
        done = self.run_window(base, "problems", "--json", *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_note_from_a_copy_lands_in_the_journal_the_repository_reads(self):
        done = self.run_window(self.held, "note", "stale-taken", "from the copy", "--root", str(self.root))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([e["detail"] for e in self.journal(self.disk)], ["from the copy"])
        self.assertEqual([e["detail"] for e in self.journal(self.held)], ["from the copy"])   # root from git
        keyed = sorted(p.name.rsplit("-", 1)[0] for p in (self.state / "agentic-state").iterdir())
        self.assertEqual(keyed, ["disk"], "a journal keyed by the copy's folder")

    def test_root_parses_before_and_after_the_command(self):
        for args in (["--root", str(self.root), "thresholds"], ["thresholds", "--root", str(self.root)]):
            done = self.run_window(self.held, *args)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(len(done.stdout.split()), 3)


if __name__ == "__main__":
    unittest.main()
