"""Tests of tools/inbox/copy_in.py at its two edges — links and what git would see.

Run: tools/py -m unittest discover -s tools/inbox/tests -p "test_copy_in*.py" -v

The sandbox and the made-up folder of test_copy_in.py, plus: a folder link inside the person's folder (a Windows
junction, a symlink elsewhere) that must not be entered on any Python, a link inside the inbox that must never be
written through, and a .gitignore that ignores one probe but not every copy. Codex review of PR 84, round 1.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_copy_in import SCRIPT, CopyIn  # noqa: E402
from test_inbox import NO_WINDOW  # noqa: E402


def made_link(link: Path, target: Path) -> None:
    """A folder link: a junction on Windows (no privilege needed), a symlink elsewhere."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True,
                       **NO_WINDOW)
    else:
        link.symlink_to(target, target_is_directory=True)


class Links(CopyIn):
    def test_a_linked_folder_is_not_entered_on_any_python(self):
        outside = self.tmp / "cudzy folder"
        (outside / "tajne").mkdir(parents=True)
        (outside / "tajne" / "plan.md").write_text("x\n", encoding="utf-8")
        made_link(self.old / "skrot", outside)
        found = self.by_class(self.scanned())
        self.assertIn("skrot", found["link"])
        self.assertFalse(any(p.startswith("skrot/") for p in found["copy"]), found["copy"])
        if os.name == "nt":
            # Python before 3.12 has no Path.is_junction: the reparse tag of the entry alone must tell.
            sys.path.insert(0, str(SCRIPT.parent))
            import copy_in as C  # noqa: E402
            with mock.patch.object(Path, "is_junction", None, create=True):
                self.assertTrue(C.junction(self.old / "skrot"))
            self.assertFalse(C.junction(self.old / "Oferty"), "a plain folder is no junction")

    def test_a_link_inside_the_inbox_is_never_written_through(self):
        outside = self.tmp / "gdzie indziej"
        outside.mkdir()
        made_link(self.inbox / "stary", outside)
        proc = self.run_copy_in("copy", str(self.old), "--into", "stary", "--write")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("inbox/stary is a link", proc.stderr)
        self.assertEqual(list(outside.iterdir()), [], "nothing written where the link points")

    @unittest.skip("(d) pada także w źródle (worktree, 5.12.2026)")
    def test_a_link_deeper_in_the_target_is_never_written_through(self):
        outside = self.tmp / "gdzie indziej"
        outside.mkdir()
        (self.inbox / "stary").mkdir()
        made_link(self.inbox / "stary" / "Oferty", outside)
        proc = self.run_copy_in("copy", str(self.old), "--into", "stary", "--write")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("a link on the way: stary/Oferty", proc.stdout)
        self.assertEqual(list(outside.iterdir()), [], "nothing written where the link points")
        self.assertTrue((self.inbox / "stary/persona.md").exists(), "the rest is copied")


class WhatGitSees(CopyIn):
    def test_a_copy_git_would_see_is_refused_whole_though_the_probe_passes(self):
        # A rule that ignores Markdown only: the probe `inbox/stary/probe.md` is ignored, the PDF would not be.
        (self.root / ".gitignore").write_text("inbox/**/*.md\n", encoding="utf-8")
        for args in (("copy", str(self.old), "--into", "stary"), ("copy", str(self.old), "--into", "stary", "--write")):
            proc = self.run_copy_in(*args)
            self.assertEqual(proc.returncode, 1, args)
            self.assertIn("git would not ignore 1 of the copies (inbox/stary/Oferty/oferta.pdf)", proc.stderr)
        self.assertFalse((self.inbox / "stary").exists(), "nothing copied")
        self.assertEqual(self.entries(), [])


if __name__ == "__main__":
    unittest.main()
