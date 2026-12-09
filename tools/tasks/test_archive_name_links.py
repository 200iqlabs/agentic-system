"""Tests for the links inside a file the close pass moves into the archive under a taken name —
run with `tools/py -m unittest tools/tasks/test_archive_name_links.py`.

Codex's review of the close pass (21.11.2026): two tasks archived together, one linking the
other by its plain name, while the archive holds an older task of that name. The linked task
goes in as `<name>-<id>.md`, and the link — read from where the linking file now lies — looks
alive, leads to the older task, and was never repaired. A link inside a moved file is read from
where the file was (`relink.carried`). The cases of a taken name otherwise: `test_close.py`
(`NameTakenInArchive`) and `test_relink.py` (`NameTakenInArchiveTest`).
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import relink  # noqa: E402
import test_close  # noqa: E402  — its throwaway repository, not its tests

ENTITY = test_close.ENTITY


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   cwd=root, check=True, capture_output=True)


class LinkInsideAMovedFile(unittest.TestCase):
    OLD = "context/projects/ALPHA/tasks/_archive/fix-export.md"
    TASK = "context/projects/ALPHA/tasks/fix-export.md"
    NEW = "context/projects/ALPHA/tasks/_archive/fix-export-ex-1.md"
    OTHER = "context/projects/ALPHA/tasks/other.md"
    MOVED = "context/projects/ALPHA/tasks/_archive/other.md"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        git(self.root, "init", "-q")
        self.write(self.OLD, "---\nid: OLD-7\n---\nOld task.\n")
        self.write(self.TASK, "---\nid: EX-1\n---\nTask.\n")
        self.write(self.OTHER, "---\nid: EX-2\n---\n"
                               "See [EX-1](fix-export.md), [notes](../data/notes.md), [root](context/x.md).\n")
        self.write("context/projects/ALPHA/data/notes.md", "Notes.\n")
        self.write("context/x.md", "x\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")
        git(self.root, "mv", self.TASK, self.NEW)
        git(self.root, "mv", self.OTHER, self.MOVED)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def links(self, moves=None):
        return {l.target: l for l in relink.scan(self.root, moves=moves) if l.path == self.MOVED}

    def test_read_from_where_the_file_was_it_follows_the_renamed_task(self):
        links = self.links({self.TASK: self.NEW, self.OTHER: self.MOVED})
        self.assertEqual((links["fix-export.md"].kind, links["fix-export.md"].fix),
                         ("moved", "fix-export-ex-1.md"))
        self.assertEqual((links["../data/notes.md"].kind, links["../data/notes.md"].fix),
                         ("moved", "../../data/notes.md"))
        self.assertNotIn("context/x.md", links, "a path from the root stays alive as written")

    def test_without_the_callers_moves_the_plain_name_reads_as_alive(self):
        """What the review found: the link looks alive and leads to the other task."""
        self.assertNotIn("fix-export.md", self.links())


class TwoTasksArchivedTogether(test_close.Repo):
    def test_a_task_archived_beside_it_links_it_under_its_new_name(self):
        self.board()
        self.write(f"{ENTITY}/tasks/_archive/first.md",
                   "---\nid: TST-9\ntitle: \"Old task of the same name\"\nowner: alice\nstatus: done\n"
                   "priority: normal\ncreated: 2026-08-01\nclosed: 2026-08-15\n---\n\nOld body.\n")
        self.task("first", "TST-1")
        self.task("second", "TST-2")
        self.write(f"{ENTITY}/data/notes.md", "Notes.\n")
        self.commit_all()
        self.task("first", "TST-1", status="done", closed="2026-09-30",
                  body="\nSee [the next](second.md).\n")
        self.task("second", "TST-2", status="done", closed="2026-09-30",
                  body="\nSee [the first](first.md) and [notes](../data/notes.md).\n")
        self.commit_all("close both")
        self.close("commit")
        second = self.read(f"{ENTITY}/tasks/_archive/second.md")
        self.assertIn("[the first](first-tst-1.md)", second)
        self.assertIn("[notes](../../data/notes.md)", second)
        self.assertIn("[the next](second.md)", self.read(f"{ENTITY}/tasks/_archive/first-tst-1.md"))
        self.assertEqual(self.status(), "")


if __name__ == "__main__":
    unittest.main()
