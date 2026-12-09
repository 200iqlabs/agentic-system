"""Tests of `sync.py bring` — another branch brought into the main branch on throwaway repositories: a session
branch with no upstream brought from its own worktree, the rule for state files (the person's answer of 27.11 in task
example-department-9057, variant B), a stop on another file finished by `land`, the refusals, and the repository's
patterns of state files.

    tools/py -m unittest tools/sync-mechanical/tests/test_bring.py
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(TOOL))
from test_sync import SyncCase, Station, git, norm  # noqa: E402
import sync as S  # noqa: E402

T1 = "2026-11-20 10:00:00 +0000"
T2 = "2026-11-21 10:00:00 +0000"
T3 = "2026-11-22 10:00:00 +0000"
LINES = 8


def state(name: str, **changed: str) -> str:
    """An OS task: a front matter with an id, then eight lines; `changed` replaces lines by number (`l1=…`)."""
    body = [changed.get(f"l{n}", f"linia {n}") for n in range(1, LINES + 1)]
    return f"---\nid: OS-{name}\n---\n" + "".join(line + "\n" for line in body)


def commit_at(station: Station, when: str, msg: str, **files: str) -> str:
    """A commit with the author date `when`."""
    saved = os.environ.get("GIT_AUTHOR_DATE")
    os.environ["GIT_AUTHOR_DATE"] = when
    try:
        return station.commit(msg, **files)
    finally:
        if saved is None:
            os.environ.pop("GIT_AUTHOR_DATE", None)
        else:
            os.environ["GIT_AUTHOR_DATE"] = saved


def archive(station: Station, name: str) -> None:
    """The OS task moved to `work-notes/_archive/` as it is, in the working tree; the next commit takes the move."""
    old = station.path / "work-notes" / f"{name}.md"
    new = station.path / "work-notes" / "_archive" / f"{name}.md"
    new.parent.mkdir(parents=True, exist_ok=True)
    new.write_bytes(old.read_bytes())
    old.unlink()


class Bring(SyncCase):
    def setUp(self):
        super().setUp()
        self.cfg["bring"] = {"state_files": ["work-notes/*.md"]}

    def blob(self, ref: str, rel: str) -> str:
        return git(self.origin, "rev-parse", f"{ref}:{rel}")

    def present(self, ref: str, rel: str) -> bool:
        return bool(git(self.origin, "ls-tree", "--name-only", ref, "--", rel))

    def test_session_branch_without_upstream_lands_from_its_worktree(self):
        wt = self.tmp / "wt-sesja"
        git(self.a.path, "worktree", "add", "-q", "-b", "sesja", str(wt))
        session = Station(wt)
        tip = session.commit("sesja: praca z drzewa roboczego", **{"sesja.txt": "z drzewa\n"})
        theirs = self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        self.age_everything()

        res = S.bring(wt, self.cfg, "sesja")
        self.assertEqual((res["result"], res["stage"]), ("ok", "done"), res)
        self.assertEqual(res["ref"], "refs/heads/sesja")
        merge = self.merge_on_origin()
        subject = git(self.origin, "log", "-1", "--format=%s", merge)
        self.assertTrue(subject.startswith("chore(repo): wprowadzenie gałęzi sesja"), subject)
        first, second = self.parents(merge)
        self.assertEqual(second, tip, "the session branch is the merge commit's second parent")
        git(self.origin, "merge-base", "--is-ancestor", theirs, first)   # the first parent holds the other station
        self.assertEqual(git(self.a.path, "rev-parse", "master"), self.origin_head())
        self.assertEqual(git(self.a.path, "rev-parse", "refs/heads/sesja"), tip, "the branch is not moved")
        self.assertEqual(git(wt, "rev-parse", "HEAD"), tip)
        self.assertEqual(git(wt, "symbolic-ref", "--short", "HEAD"), "sesja", "its worktree stays on it")
        self.assertEqual(git(wt, "status", "--porcelain"), "")
        self.assertEqual(self.worktrees(self.a), 2, "the scratch worktree is gone, the session's stays")

    def test_state_files_keep_the_newer_main_version(self):
        b = self.b
        b.commit("work-notes", **{f"work-notes__{n}.md": state(n) for n in "abcdef"})
        b.push()
        git(b.path, "checkout", "-q", "-b", "nocna")
        b.write("work-notes/a.md", state("a", l1="linia 1 nocna"))      # (a) older than the main branch
        b.write("work-notes/d.md", state("d", l1="linia 1 nocna"))      # (d) changed, archived on the main branch
        archive(b, "e")                                               # (e) archived, changed on the main branch
        commit_at(b, T1, "nocna: starszy stan")
        b.write("work-notes/b.md", state("b", l1="linia 1 nocna"))      # (b) newer than the main branch
        commit_at(b, T3, "nocna: nowszy stan")
        b.write("work-notes/c.md", state("c", l1="linia 1 nocna"))      # (c) changed on the branch only
        b.write("work-notes/f.md", state("f", l1="linia 1 nocna"))      # (f) the same author date
        b.write("nocna.txt", "z nocy\n")
        commit_at(b, T2, "nocna: stan z tą samą datą")
        git(b.path, "push", "-q", "origin", "nocna")
        night = b.head()
        git(b.path, "checkout", "-q", "master")
        for n in "abef":
            b.write(f"work-notes/{n}.md", state(n, l8="linia 8 master"))
        archive(b, "d")
        b.write("work-notes/_archive/d.md", state("d", l8="linia 8 master"))
        main = commit_at(b, T2, "master: nowszy stan")
        b.push()
        self.age_everything()

        res = S.bring(self.a.path, self.cfg, "nocna")
        self.assertEqual((res["result"], res["stage"]), ("ok", "done"), res)
        stale = ["work-notes/a.md", "work-notes/d.md", "work-notes/e.md"]
        self.assertEqual(res["stale"], stale)
        # (a) merged cleanly by git, the main branch newer: the main branch's version byte for byte
        self.assertEqual(self.blob("master", "work-notes/a.md"), self.blob(main, "work-notes/a.md"))
        # (b) the branch newer: both changes
        text = git(self.origin, "show", "master:work-notes/b.md")
        self.assertIn("linia 1 nocna", text)
        self.assertIn("linia 8 master", text)
        # (c) changed on the branch only: the branch's version
        self.assertEqual(self.blob("master", "work-notes/c.md"), self.blob(night, "work-notes/c.md"))
        # (d) archived on the main branch, changed on the branch: no old path, the archive as on the main branch
        self.assertFalse(self.present("master", "work-notes/d.md"))
        self.assertEqual(self.blob("master", "work-notes/_archive/d.md"), self.blob(main, "work-notes/_archive/d.md"))
        # (e) archived on the branch, changed on the main branch: the old path from the main branch, no archive
        self.assertEqual(self.blob("master", "work-notes/e.md"), self.blob(main, "work-notes/e.md"))
        self.assertFalse(self.present("master", "work-notes/_archive/e.md"))
        # (f) equal author dates: an ordinary merge with both changes
        text = git(self.origin, "show", "master:work-notes/f.md")
        self.assertIn("linia 1 nocna", text)
        self.assertIn("linia 8 master", text)
        self.assertTrue(self.present("master", "nocna.txt"))

        merge = self.merge_on_origin()
        self.assertEqual(self.parents(merge)[1], night)
        body = git(self.origin, "log", "-1", "--format=%B", merge)
        listed = sorted(line[2:].split(" — ")[0] for line in body.splitlines() if line.startswith("- "))
        self.assertEqual(listed, stale, body)
        self.assertEqual(git(self.origin, "rev-parse", "nocna"), night, "the night branch is not moved")

    def test_other_files_follow_step_five_and_land_after_settling(self):
        b = self.b
        git(b.path, "checkout", "-q", "-b", "nocna")
        commit_at(b, T1, "nocna: notatka", **{"notes.md": "updated: 2026-09-28\n\nline from nocna\n"})
        git(b.path, "push", "-q", "origin", "nocna")
        night = b.head()
        git(b.path, "checkout", "-q", "master")
        commit_at(b, T2, "master: notatka", **{"notes.md": "updated: 2026-09-28\n\nline from master\n"})
        b.push()
        origin = self.origin_head()
        self.age_everything()

        res = S.bring(self.a.path, self.cfg, "nocna")
        self.assertEqual((res["result"], res["stage"]), ("konflikt", "branch"), res)
        state_file = Path(res["handoff"]).parent / "state.json"
        stopped = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(stopped["bring"]["sha"], night)
        self.assertEqual(stopped["bring"]["branch"], "nocna")
        self.assertEqual(self.origin_head(), origin, "nothing of the branch is pushed")
        self.assertIn("gałąź nocna nie wprowadzona", res["sentence"])

        # While that stop waits, a second bring stops in the ordinary pass and says the branch was not brought.
        again = S.bring(self.a.path, self.cfg, "nocna")
        self.assertEqual((again["result"], again["stage"]), ("konflikt", "sync"), again)
        self.assertEqual(again["handoff"], res["handoff"], again)
        self.assertIn("Gałąź nocna nie została wprowadzona", again["sentence"])
        self.assertEqual(self.origin_head(), origin, "nothing of the branch is pushed")

        wt = Path(stopped["worktree"])
        (wt / "notes.md").write_bytes(b"updated: 2026-09-28\n\nline from master\nline from nocna\n")
        git(wt, "add", "notes.md")
        git(wt, "commit", "--no-edit", "--cleanup=strip")
        self.age_everything()
        landed = S.land(self.a.path, self.cfg, wt)
        self.assertEqual(landed["result"], "ok", landed)
        git(self.origin, "merge-base", "--is-ancestor", night, "master")
        self.assertEqual(norm(self.a.read("notes.md")), "updated: 2026-09-28\n\nline from master\nline from nocna\n")

    def test_refusals_change_nothing(self):
        git(self.a.path, "branch", "stara")
        # `a$(id)` and `x;y` pass `git check-ref-format`, but a shell reads them — refused like the narrow tool does.
        for name in ("nie-ma-takiej-galezi", "master", "-x", "a$(id)", "x;y"):
            with self.subTest(name=name):
                before, origin = self.a.snapshot(), self.origin_head()
                res = S.bring(self.a.path, self.cfg, name)
                self.assertEqual(res["result"], "blad", res)
                self.assertEqual(self.a.snapshot(), before)
                self.assertEqual(self.origin_head(), origin)
        before, origin = self.a.snapshot(), self.origin_head()
        res = S.bring(self.a.path, self.cfg, "stara")
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("nic do wprowadzenia", res["sentence"])
        self.assertEqual(self.a.snapshot(), before)
        self.assertEqual(self.origin_head(), origin)


class RepositoryPatterns(unittest.TestCase):
    def test_repository_patterns(self):
        cfg = S.load_config(S.DEFAULT_CONFIG)
        for path in ("departments/D/tasks/x.md",
                     "departments/D/projects/P/tasks/_archive/x.md", "company/tasks/x.md"):
            with self.subTest(path=path):
                self.assertTrue(S.is_state_path(path, cfg))
        for path in ("tools/tasks/README.md",):
            with self.subTest(path=path):
                self.assertFalse(S.is_state_path(path, cfg))


if __name__ == "__main__":
    unittest.main()
