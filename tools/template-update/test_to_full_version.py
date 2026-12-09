"""Tests for to_full_version.py, the start of the move to Pro — run with
`tools/py -m unittest tools/template-update/test_to_full_version.py`.

The releases are small git repositories in a temporary directory, with a stand-in move script. Nothing goes to the
network.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import to_full_version as start  # noqa: E402

ENV = {**os.environ, "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid",
       "GIT_COMMITTER_NAME": "T", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1"}
SCRIPT = "tools/template-update/to_full_version.py"


def sh(cwd, *cmd):
    proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, env=ENV)
    if proc.returncode:
        raise AssertionError(f"{cmd}: {proc.stdout.decode()} {proc.stderr.decode()}")
    return proc.stdout.decode()


def repo(root: Path, files: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    sh(root, "git", "init", "-q", "-b", "main")
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    sh(root, "git", "add", "-A")
    sh(root, "git", "commit", "-q", "-m", "c", "--no-verify")
    return root


def stand_in(answer: str, log: Path, code: int = 3) -> str:
    """A move script that answers `--protocol` with `answer`, otherwise writes its arguments and exits `code`."""
    return ("import json, sys\n"
            "if '--protocol' in sys.argv:\n"
            f"    print({answer!r}); sys.exit(0)\n"
            f"json.dump(sys.argv[1:], open({str(log)!r}, 'w'))\n"
            f"sys.exit({code})\n")


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = start.main(list(argv))
    return code, out.getvalue() + err.getvalue()


class Start(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="move-start-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = repo(self.tmp / "here", {"a.txt": "a\n"})
        self.log = self.tmp / "args.json"
        self.before = set(Path(tempfile.gettempdir()).glob("to-pro-*"))

    def release(self, answer="move-to-pro/1 pro", code=3, name="release"):
        return repo(self.tmp / name, {SCRIPT: stand_in(answer, self.log, code)})

    def test_protocol(self):
        self.assertEqual(run("--protocol"), (0, "move-to-pro/1 basic\n"))

    def test_not_a_git_repository(self):
        (self.tmp / "plain").mkdir()
        code, out = run("--source", str(self.release()), "--target", str(self.tmp / "plain"))
        self.assertEqual(code, 2)
        self.assertIn("not a git repository", out)

    def test_release_without_the_script(self):
        other = repo(self.tmp / "other", {"x.txt": "x\n"})
        code, out = run("--source", str(other), "--target", str(self.root))
        self.assertEqual(code, 2)
        self.assertIn("is not a release of the Pro version", out)

    def test_basic_release(self):
        code, out = run("--source", str(self.release("move-to-pro/1 basic")), "--target", str(self.root))
        self.assertEqual(code, 2)
        self.assertIn("is the Basic release", out)

    def test_other_answer(self):
        code, out = run("--source", str(self.release("something else")), "--target", str(self.root))
        self.assertEqual(code, 2)
        self.assertIn("does not answer as a Pro release", out)

    def test_hands_over(self):
        release = self.release()
        code, _ = run("--source", str(release), "--target", str(self.root))
        self.assertEqual(code, 3)
        args = json.loads(self.log.read_text(encoding="utf-8"))
        self.assertEqual(args[0], "--release")
        self.assertEqual(args[2:6], ["--source", str(release), "--ref", "main"])
        self.assertEqual(args[6], "--target")
        self.assertEqual(Path(args[7]).resolve(), self.root.resolve())
        self.assertNotIn("--apply", args)
        code, _ = run("--source", str(release), "--target", str(self.root), "--apply")
        self.assertIn("--apply", json.loads(self.log.read_text(encoding="utf-8")))
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("to-pro-*")), self.before)   # cleaned up

    def test_relative_local_source(self):
        release = self.release()
        cwd = os.getcwd()
        os.chdir(self.tmp)
        try:
            code, _ = run("--source", "release", "--target", str(self.root))
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 3)

    def test_password_is_not_printed(self):
        code, out = run("--source", "https://u:tok@127.0.0.1:9/x.git", "--target", str(self.root))
        self.assertEqual(code, 2)
        self.assertNotIn("tok", out)
        self.assertIn("with your own access", out)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("to-pro-*")), self.before)


if __name__ == "__main__":
    unittest.main()
