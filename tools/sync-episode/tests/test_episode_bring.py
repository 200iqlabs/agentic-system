"""Tests of `episode.py bring` — another branch brought into the main branch, and a stop of it
finished as an episode to origin.

    tools/py -m unittest tools/sync-episode/tests/test_episode_bring.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_episode import Stations  # noqa: E402

BOARD = "departments/DEMO/status.md"


class Bring(Stations):
    def setUp(self) -> None:
        super().setUp()
        # episode.py hands git a clean environment without the GIT_* identity of `self.env`, so each repository
        # carries its own: on a station with no global identity the merge commit must still be written.
        for station in (self.root, self.other):
            self.run_git(station, "config", "user.name", "Test")
            self.run_git(station, "config", "user.email", "test@example.invalid")

    def test_bring_refuses_a_name_that_is_no_branch(self):
        head = self.git("rev-parse", "HEAD")
        origin = self.run_git(self.origin, "rev-parse", "master")
        # `--branch=-x`: as two words argparse would read `-x` as an option of its own and never reach the tool.
        for args in (("--branch", "a..b"), ("--branch=-x",)):
            with self.subTest(args=args):
                code, refused = self.tool("bring", *args)
                self.assertEqual((code, refused["result"]), (1, "refused"), refused)
                self.assertEqual(self.git("rev-parse", "HEAD"), head)
                self.assertEqual(self.run_git(self.origin, "rev-parse", "master"), origin)

    def test_a_night_branch_stop_is_an_episode_to_the_end(self):
        self.run_git(self.other, "checkout", "-q", "-b", "nocna")
        self.add_row(self.other, "| 2026-11-05 | wiersz nocy |", "docs(DEMO): wiersz gałęzi nocnej")
        self.run_git(self.other, "push", "-q", "origin", "nocna")
        night = self.run_git(self.other, "rev-parse", "nocna")
        self.add_row(self.root, "| 2026-11-06 | wiersz tej stacji |", "docs(DEMO): wiersz tej stacji")

        code, brought = self.tool("bring", "--branch", "nocna")
        self.assertEqual((code, brought["result"], brought["stage"]), (0, "konflikt", "branch"), brought)
        run = brought["run"]
        self.assertTrue(run, brought)
        self.assertNotIn("wiersz nocy", self.run_git(self.origin, "show", f"master:{BOARD}"),
                         "nothing of the branch is pushed")

        code, shown = self.tool("show", "--run", run)
        self.assertEqual(code, 0, shown)
        self.assertEqual(shown["bring"]["branch"], "nocna")
        self.assertFalse(shown["origin_moved"], shown)
        board = shown["files"][0]
        self.assertEqual(board["path"], BOARD)

        code, done = self.tool("resolve", "--run", run, "--path", BOARD,
                               "--anchor", board["hunks"][0]["anchor"], "--mode", "union-rows")
        self.assertEqual((code, done["unmerged_left"]), (0, []), done)
        code, finished = self.tool("finish", "--run", run)
        self.assertEqual((code, finished["result"]), (0, "committed"), finished)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)

        on_origin = self.run_git(self.origin, "show", f"master:{BOARD}")
        self.assertIn("wiersz nocy", on_origin)
        self.assertIn("wiersz tej stacji", on_origin)
        self.run_git(self.origin, "merge-base", "--is-ancestor", night, "master")


if __name__ == "__main__":
    unittest.main()
