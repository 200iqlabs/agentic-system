"""Tests for deadline.py — run: tools/py -m unittest tools/hooks/test_deadline.py"""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import deadline  # noqa: E402

ECHO = "import sys; data = sys.stdin.read(); print('out:' + data); print('err', file=sys.stderr); sys.exit(3)"


def wrapped(*args: str, stdin: str = "", budget: str = "5") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HERE / "deadline.py"), "--budget", budget, "--what", "widok testowy",
         "--manual", "tools/py ręcznie.py", *args],
        input=stdin, capture_output=True, text=True, encoding="utf-8")


class DeadlineTest(unittest.TestCase):
    def test_a_command_in_time_passes_through_unchanged(self):
        proc = wrapped("--", sys.executable, "-c", ECHO, stdin='{"hook": 1}')
        self.assertEqual(proc.stdout, 'out:{"hook": 1}\n')
        self.assertEqual(proc.stderr, "err\n")
        self.assertEqual(proc.returncode, 3)

    def test_a_command_past_the_budget_is_stopped_and_named(self):
        start = time.monotonic()
        proc = wrapped("--tool", "mcp__narzedzie", "--", sys.executable, "-c", "import time; time.sleep(30)",
                       budget="0.5")
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("nie zdążył w 0.5 s", proc.stdout)
        self.assertIn("widok testowy nie doszedł", proc.stdout)
        self.assertIn("`tools/py ręcznie.py`", proc.stdout)
        self.assertIn("`mcp__narzedzie`", proc.stdout)

    def test_work_left_in_the_background_does_not_hold_the_hook(self):
        spawn = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(6)']);"
                 " print('gotowe')")
        start = time.monotonic()
        proc = wrapped("--", sys.executable, "-c", spawn, budget="4")
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(proc.stdout, "gotowe\n")

    @unittest.skipIf(os.name == "nt", "process groups are POSIX code; Windows stops the command alone, as before")
    def test_past_the_budget_what_the_command_started_is_stopped_too(self):
        # 6.12.2026: the onboarding hook's probes, children of the stopped command, ran on as orphans.
        with tempfile.TemporaryDirectory() as tmp:
            mark = Path(tmp) / "late.txt"
            child = f"import time, pathlib; time.sleep(2); pathlib.Path({str(mark)!r}).write_text('late')"
            spawn = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]);"
                     " time.sleep(30)")
            proc = wrapped("--", sys.executable, "-c", spawn, budget="0.7")
            self.assertIn("nie zdążył", proc.stdout)
            time.sleep(3)
            self.assertFalse(mark.exists(), "a child of the stopped command ran on")

    @unittest.skipIf(os.name == "nt", "process groups are POSIX code; Windows stops the command alone, as before")
    def test_work_detached_on_purpose_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            mark = Path(tmp) / "detached.txt"
            child = f"import time, pathlib; time.sleep(1.5); pathlib.Path({str(mark)!r}).write_text('done')"
            spawn = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}],"
                     " start_new_session=True); time.sleep(30)")
            wrapped("--", sys.executable, "-c", spawn, budget="0.7")
            deadline_at = time.monotonic() + 10
            while not mark.exists() and time.monotonic() < deadline_at:
                time.sleep(0.2)
            self.assertTrue(mark.exists(), "detached work was stopped with the command")

    def test_no_tool_no_tool_clause(self):
        proc = wrapped("--", sys.executable, "-c", "import time; time.sleep(30)", budget="0.5")
        self.assertNotIn("wąskim narzędziem", proc.stdout)

    def test_the_launcher_and_python_run_on_this_interpreter(self):
        self.assertEqual(deadline.child_argv(["/repo/tools/py", "x.py"])[0], sys.executable)
        self.assertEqual(deadline.child_argv(["python3", "x.py"])[0], sys.executable)
        self.assertEqual(deadline.child_argv(["node", "x.js"]), ["node", "x.js"])

    def test_a_missing_command_is_refused(self):
        proc = wrapped()
        self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
