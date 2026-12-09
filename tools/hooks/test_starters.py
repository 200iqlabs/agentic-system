"""Tests for starters.py — run with `tools/py -m unittest tools/hooks/test_starters.py`.

Each test builds a throwaway git checkout and writes starters into git's own hooks folder by
hand, the way the installer would; the installer itself is not run."""

import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import starters  # noqa: E402

STARTER = "#!/bin/sh\n# Written by {installer}. It runs tools/hooks/{name}\nexec bash tools/hooks/{name} \"$@\"\n"


class Starters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.root, check=True)
        self.hooks = self.root / ".git" / "hooks"
        self.hooks.mkdir(exist_ok=True)

    def starter(self, name, installer=starters.DEFAULT_INSTALLER, text=None):
        (self.hooks / name).write_text(text or STARTER.format(installer=installer, name=name),
                                       encoding="utf-8")

    def run_check(self, *args) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = starters.main(["check", "--root", str(self.root), *args])
        return code, out.getvalue()

    def test_every_starter_in_place(self):
        for name in starters.DEFAULT_HOOKS:
            self.starter(name)
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertNotIn("Install", out)

    def test_a_missing_starter_names_the_installer_and_installs_nothing(self):
        for name in starters.DEFAULT_HOOKS[1:]:
            self.starter(name)
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("pre-commit: missing", out)
        self.assertIn(f"bash {starters.DEFAULT_INSTALLER}", out)
        self.assertFalse((self.hooks / "pre-commit").exists())

    def test_a_hook_another_tool_wrote_is_foreign(self):
        for name in starters.DEFAULT_HOOKS:
            self.starter(name)
        self.starter("post-commit", text="#!/bin/sh\ngit lfs post-commit \"$@\"\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("post-commit: foreign", out)

    def test_a_starter_that_runs_another_file_is_foreign(self):
        for name in starters.DEFAULT_HOOKS:
            self.starter(name)
        self.starter("pre-commit", text=STARTER.format(installer=starters.DEFAULT_INSTALLER,
                                                       name="post-commit"))
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("pre-commit: foreign", out)

    def test_a_deployment_installer_and_its_own_hooks(self):
        own = "tools/acme-hooks/install.sh"
        for name in ("pre-commit", "post-commit"):
            self.starter(name, installer=own)
        code, out = self.run_check("--installer", own, "--hooks", "pre-commit", "post-commit")
        self.assertEqual(code, 0, out)
        code, out = self.run_check()
        self.assertEqual(code, 1, "the foundation's installer is not named in these starters")
        self.assertIn("pre-commit: foreign", out)

    def test_hooks_path_set_defers_to_the_wrapper_report(self):
        subprocess.run(["git", "config", "core.hooksPath", ".githooks"], cwd=self.root, check=True)
        code, out = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn("the tool that set it keeps", out)

    def test_not_a_checkout(self):
        with tempfile.TemporaryDirectory() as other:
            out = io.StringIO()
            with redirect_stdout(out):
                code = starters.main(["check", "--root", other])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
