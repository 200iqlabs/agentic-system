"""Tests for the probe's own reporting — run with `tools/py -m unittest tools/settings/test_probe.py`.

Whether Claude Code accepts a file only Claude Code can say, so these tests put a stand-in named
`claude` first on PATH. It leaves the probe's file behind, as a harness that ran the hook would —
unless the settings file it was started on carries the word `reject-me`, or the stand-in is told
to run no hook at all. What is checked is what the probe makes of each, and what it hands the
harness it starts.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBE = HERE / "probe.py"

STAND_IN = """#!/bin/sh
if [ "$1" = "--version" ]; then echo "0.0.0 (stand-in)"; exit 0; fi
env > "$STAND_IN_ENV_DUMP"
if [ "$STAND_IN_RUNS_HOOKS" = "no" ]; then exit 1; fi
if grep -q reject-me .claude/settings.json; then exit 1; fi
echo ran > probe-hook-ran.txt
exit 1
"""


@unittest.skipIf(os.name == "nt" or shutil.which("sh") is None, "the stand-in is a shell script")
class Probe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.dump = self.root / "env.txt"
        self.file = self.root / "settings.json"
        self.file.write_text(json.dumps({"hooks": {"Stop": []}}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def stand_in(self) -> None:
        path = self.bin / "claude"
        path.write_text(STAND_IN, encoding="utf-8", newline="\n")
        path.chmod(0o755)

    def probe(self, *args: str, runs_hooks: str = "yes", path: str | None = None):
        env = dict(os.environ, STAND_IN_RUNS_HOOKS=runs_hooks, STAND_IN_ENV_DUMP=str(self.dump),
                   CLAUDE_CODE_SESSION_ID="host-session", CLAUDE_CODE_MESSAGING_TOKEN="secret",
                   ANTHROPIC_API_KEY="the-users-real-key",
                   PATH=path if path is not None else f"{self.bin}{os.pathsep}{os.environ['PATH']}")
        return subprocess.run([sys.executable, str(PROBE), "--file", str(self.file), *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=env, cwd=self.root)

    def test_a_harness_that_ran_the_probe_hook_accepts_the_file(self):
        self.stand_in()
        proc = self.probe()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("accepted", proc.stdout)
        self.assertIn("2 of 2", proc.stdout)

    def test_a_file_whose_hook_did_not_run_is_rejected(self):
        self.stand_in()
        self.file.write_text(json.dumps({"reject-me": True}), encoding="utf-8")
        proc = self.probe()
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("rejected", proc.stdout)
        self.assertIn("0 of 2", proc.stdout)

    def test_a_station_that_runs_no_hook_at_all_cannot_tell(self):
        self.stand_in()
        proc = self.probe(runs_hooks="no")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("cannot tell", proc.stderr)
        self.assertNotIn("rejected", proc.stdout)

    def test_without_the_harness_the_probe_cannot_tell(self):
        proc = self.probe(path=str(self.bin))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("cannot tell", proc.stderr)

    def test_a_file_that_is_not_json_cannot_be_probed(self):
        self.stand_in()
        self.file.write_text("{ not json", encoding="utf-8")
        proc = self.probe()
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)

    def test_no_runs_is_not_an_answer(self):
        self.stand_in()
        proc = self.probe("--runs", "0")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertNotIn("accepted", proc.stdout)

    def test_the_file_under_test_is_left_as_it_was(self):
        self.stand_in()
        before = self.file.read_bytes()
        self.probe()
        self.assertEqual(self.file.read_bytes(), before)

    def test_the_harness_is_started_as_a_stranger_to_the_session_and_the_station(self):
        self.stand_in()
        self.probe()
        handed = dict(line.split("=", 1) for line in
                      self.dump.read_text(encoding="utf-8").splitlines() if "=" in line)
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", handed)
        self.assertNotIn("CLAUDE_CODE_MESSAGING_TOKEN", handed)
        self.assertEqual(handed["ANTHROPIC_API_KEY"], "probe-not-a-key")
        self.assertEqual(handed["ANTHROPIC_BASE_URL"], "http://127.0.0.1:9")
        self.assertIn("settings-probe-", handed["CLAUDE_CONFIG_DIR"])
        self.assertFalse(Path(handed["CLAUDE_CONFIG_DIR"]).exists())


if __name__ == "__main__":
    unittest.main()
