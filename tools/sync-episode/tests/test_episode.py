"""Tests of the episode tool — a stopped synchronisation finished step by step.

    tools/py -m unittest tools/sync-episode/tests/test_episode.py

Every test builds a throwaway clone with a bare origin beside it and a second clone that plays the other station.
The clone holds, committed, the tool's script and what it builds on — the mechanical synchronisation (with a test
configuration: no collision tools, no events, no generators), resolve.py, the protected list with
this repository's configuration and task contract, the bundled YAML library, the deployment reader. Each test makes
the two stations write two different rows into one table, runs the real `sync.py run --operator` — which stops on
the conflict exactly as on a station and leaves the episode — and then drives the tool the way an agent would.
Nothing reaches a real remote: origin is the bare repository in the test's folder.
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
REPO = HERE.parents[2]
COPIED = ["tools/sync-episode/episode.py", "tools/sync-episode/config.yaml", "tools/sync-mechanical/sync.py",
          "tools/sync-git/resolve.py",
          "tools/sync-episode/protected_list.py", "tools/tasks/layout.py",
          "tools/tasks/schema.yaml", "tools/deployment/deployment.py", "tools/deployment/deployment.yaml",
          "skills/sa-skill-creator/scripts/lesson_bank.py", "tools/rules/store.py"]
IDENTITY = {"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
SYNC_CONFIG = """activity:
  window_minutes: 60
  transcripts: false
  files: false
  index_lock_wait_s: 0
  lock_stale_minutes: 30
append_only: []
generated:
  keep_on_merge: []
  regions: []
  regen: []
  scopes: []
tools:
  resolve: tools/sync-git/resolve.py
  collisions: []
events:
  append: null
network_timeout_s: 60
keep_days: 30
"""
BOARD = """# DEMO — tablica

| Data | Co |
|---|---|
| 2026-11-01 | start projektu |
"""
RULES = """schema: rule-store/1
home: DEMO
rules: []
"""


class Stations(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sync-episode-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("GIT_", "CLAUDE_CODE_", "SYNC_MECHANICAL_"))}
        self.env.update(IDENTITY, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, TMPDIR=str(self.tmp),
                        DEPLOYMENT_MAIN_BRANCH="master", PYTHONUTF8="1")
        self.root = self.tmp / "work"
        for rel in COPIED:
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, self.root / rel)
        shutil.copytree(REPO / "tools/_vendor", self.root / "tools/_vendor",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "tools/sync-mechanical/config.yaml").write_text(SYNC_CONFIG, encoding="utf-8")
        self.write("departments/DEMO/status.md", BOARD)
        self.write("departments/DEMO/rules.yaml", RULES)
        self.git("init", "-q", "-b", "master", ".")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")
        self.origin = self.tmp / "origin.git"
        self.run_git(self.tmp, "clone", "-q", "--bare", str(self.root), str(self.origin))
        self.git("remote", "add", "origin", str(self.origin))
        self.git("fetch", "-q", "origin")
        self.git("branch", "-q", "-u", "origin/master")
        self.other = self.tmp / "other"
        self.run_git(self.tmp, "clone", "-q", str(self.origin), str(self.other))

    # ── helpers ──

    def run_git(self, cwd: Path, *args: str) -> str:
        r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=self.env)
        if r.returncode:
            raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
        return r.stdout.strip()

    def git(self, *args: str) -> str:
        return self.run_git(self.root, *args)

    def write(self, rel: str, text: str, base: Path | None = None) -> None:
        path = (base or self.root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        # newline="\n": the same bytes on every station — on Windows text mode would write CRLF
        path.write_text(text, encoding="utf-8", newline="\n")

    def add_row(self, station: Path, row: str, message: str, rel: str = "departments/DEMO/status.md") -> None:
        text = (station / rel).read_text(encoding="utf-8").replace("|---|---|\n", f"|---|---|\n{row}\n", 1)
        self.write(rel, text, station)
        self.run_git(station, "commit", "-q", "-am", message)

    def theirs_pushed(self, row: str, extra: tuple[str, str] | None = None) -> None:
        self.add_row(self.other, row, "docs(DEMO): wiersz drugiej stacji")
        if extra:
            self.write(extra[0], extra[1], self.other)
            self.run_git(self.other, "commit", "-q", "-am", "docs(DEMO): reguła drugiej stacji")
        self.run_git(self.other, "push", "-q", "origin", "master")

    def sync(self) -> dict:
        r = subprocess.run([sys.executable, "tools/sync-mechanical/sync.py", "run", "--operator", "--json"],
                           cwd=str(self.root), capture_output=True, text=True, env=self.env, timeout=120)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def tool(self, *args: str) -> tuple[int, dict]:
        r = subprocess.run([sys.executable, "tools/sync-episode/episode.py", *args], cwd=str(self.root),
                           capture_output=True, text=True, env=self.env, timeout=300)
        stream = r.stdout if r.returncode == 0 else r.stderr
        try:
            return r.returncode, json.loads(stream.strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise AssertionError(f"exit {r.returncode}: {r.stdout}\n{r.stderr}") from None

    def stopped(self, extra: tuple[str, str] | None = None, ours_extra: tuple[str, str] | None = None) -> str:
        """Two stations write two rows into one place; the mechanical run stops — the run's id."""
        self.theirs_pushed("| 2026-11-05 | wiersz Alicji |", extra)
        self.add_row(self.root, "| 2026-11-06 | wiersz Boba |", "docs(DEMO): wiersz tej stacji")
        if ours_extra:
            self.write(*ours_extra)
            self.git("commit", "-q", "-am", "docs(DEMO): reguła tej stacji")
        result = self.sync()
        self.assertEqual(result["result"], "konflikt", result)
        return Path(result["handoff"]).parent.name

    def worktree(self, run: str) -> Path:
        state = json.loads((self.root / ".git/sync-mechanical" / run / "state.json").read_text(encoding="utf-8"))
        return Path(state["worktree"])


class FromStopToOrigin(Stations):
    def test_the_whole_episode_lands_both_rows_on_origin(self):
        run = self.stopped()
        code, shown = self.tool("show")
        self.assertEqual(code, 0, shown)
        self.assertEqual((shown["run"], shown["state"]), (run, "merging"))
        board = shown["files"][0]
        self.assertEqual((board["path"], board["kind"], board["protected"]), ("departments/DEMO/status.md", "content", None))
        self.assertEqual(len(board["hunks"]), 1)
        self.assertIn("wiersz Boba", board["hunks"][0]["ours"])
        self.assertIn("wiersz Alicji", board["hunks"][0]["theirs"])
        self.assertTrue(board["hunks"][0]["anchor_unique"])
        self.assertEqual(board["theirs_commits"][0]["subject"], "docs(DEMO): wiersz drugiej stacji")
        self.assertTrue(Path(board["versions"]["theirs"]).is_file(), "the saved versions are readable")

        code, done = self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md",
                               "--anchor", board["hunks"][0]["anchor"], "--mode", "union-rows-bydate")
        self.assertEqual((code, done["staged"], done["unmerged_left"]), (0, True, []), done)
        again = self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md",
                          "--anchor", board["hunks"][0]["anchor"], "--mode", "union-rows-bydate")
        self.assertEqual(again[1]["result"], "already-resolved", "the same call twice is no refusal")

        code, finished = self.tool("finish", "--run", run)
        self.assertEqual((code, finished["result"], finished["integrity"]), (0, "committed", "ok"), finished)
        code, checked = self.tool("check", "--run", run)
        self.assertEqual(code, 0, checked)
        self.assertEqual(checked["markers"], [])

        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)
        on_origin = self.run_git(self.origin, "show", "master:departments/DEMO/status.md")
        self.assertIn("wiersz Boba", on_origin)
        self.assertIn("wiersz Alicji", on_origin)
        self.assertLess(on_origin.index("wiersz Boba"), on_origin.index("wiersz Alicji"), "the newer row on top")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.run_git(self.origin, "rev-parse", "master"))
        self.assertEqual(self.tool("show")[1]["result"], "none", "the episode is gone once it landed")
        code, gone = self.tool("show", "--run", run)
        self.assertEqual(code, 1, "a landed run is no episode any more")

    def test_a_commit_made_meanwhile_is_caught_up_before_landing(self):
        run = self.stopped()
        anchor = self.tool("show")[1]["files"][0]["hunks"][0]["anchor"]
        self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md", "--anchor", anchor,
                  "--mode", "union-rows-bydate")
        self.tool("finish", "--run", run)
        self.write("departments/DEMO/notatka.md", "# notatka innej sesji\n")
        self.git("add", "departments/DEMO/notatka.md")
        self.git("commit", "-q", "-m", "docs(DEMO): notatka innej sesji")
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "konflikt"), landed)
        self.assertEqual(landed["next"], "catch-up, check, then land again")
        code, caught = self.tool("catch-up", "--run", run)
        self.assertEqual((code, caught["result"]), (0, "merged"), caught)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)
        self.assertIn("notatka.md", self.run_git(self.origin, "ls-tree", "-r", "--name-only", "master"))

    def test_a_push_to_origin_meanwhile_is_caught_up_under_the_mechanical_runs_subject(self):
        # 9–11.11.2026: merging origin's new commits in catch-up died loading sync.py for the merge subject (a module
        # with dataclasses has to stand in sys.modules while it loads), and every such episode waited for a person.
        run = self.stopped()
        anchor = self.tool("show")[1]["files"][0]["hunks"][0]["anchor"]
        self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md", "--anchor", anchor,
                  "--mode", "union-rows-bydate")
        self.tool("finish", "--run", run)
        self.write("departments/DEMO/notatka-drugiej-stacji.md", "# notatka drugiej stacji\n", self.other)
        self.run_git(self.other, "add", "departments/DEMO/notatka-drugiej-stacji.md")
        self.run_git(self.other, "commit", "-q", "-m", "docs(DEMO): notatka drugiej stacji")
        self.run_git(self.other, "push", "-q", "origin", "master")
        self.git("fetch", "-q", "origin")
        code, caught = self.tool("catch-up", "--run", run)
        self.assertEqual((code, caught["result"]), (0, "merged"), caught)
        self.assertEqual([m["kind"] for m in caught["merged"]], ["origin"])
        subject = self.run_git(self.worktree(run), "log", "-1", "--format=%s")
        self.assertTrue(subject.startswith("chore(repo): scalenie z originem"), subject)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)
        self.assertIn("notatka-drugiej-stacji.md",
                      self.run_git(self.origin, "ls-tree", "-r", "--name-only", "master"))

    def test_with_the_switch_on_both_versions_stay_marked_and_land(self):
        (self.root / "tools/sync-episode/config.yaml").write_text("nonblocking_dispute: true\n", encoding="utf-8")
        self.git("commit", "-q", "-am", "chore(tools): przełącznik sporu nieblokującego włączony w próbie")
        run = self.stopped()
        shown = self.tool("show")[1]
        self.assertTrue(shown["nonblocking_dispute"])
        anchor = shown["files"][0]["hunks"][0]["anchor"]
        code, done = self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md", "--anchor", anchor,
                               "--mode", "keep-both-marked")
        self.assertEqual((code, done["staged"]), (0, True), done)
        self.tool("finish", "--run", run)
        self.assertEqual(self.tool("check", "--run", run)[1]["markers"], [], "the block is no conflict marker")
        self.assertEqual(self.tool("land", "--run", run)[1]["result"], "ok")
        board = self.run_git(self.origin, "show", "master:departments/DEMO/status.md")
        self.assertIn(f"<!-- do-uzgodnienia: przebieg {run} · wersja 1: Test ", board)
        self.assertIn("<!-- do-uzgodnienia: albo -->", board)
        self.assertLess(board.index("wiersz Boba"), board.index("do-uzgodnienia: albo"))
        self.assertLess(board.index("do-uzgodnienia: albo"), board.index("wiersz Alicji"))

    def test_text_mode_writes_the_given_rows(self):
        run = self.stopped()
        anchor = self.tool("show")[1]["files"][0]["hunks"][0]["anchor"]
        code, done = self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md", "--anchor", anchor,
                               "--mode", "text", "--text", "| 2026-11-06 | wiersz scalony ręcznie |\n")
        self.assertEqual((code, done["staged"]), (0, True), done)
        self.tool("finish", "--run", run)
        self.assertEqual(self.tool("land", "--run", run)[1]["result"], "ok")
        self.assertIn("wiersz scalony ręcznie", self.run_git(self.origin, "show", "master:departments/DEMO/status.md"))


class WhatItRefuses(Stations):
    def test_a_protected_file_stays_with_a_person_and_blocks_the_finish(self):
        run = self.stopped(extra=("departments/DEMO/rules.yaml", RULES.replace("rules: []", "rules: [a]")),
                           ours_extra=("departments/DEMO/rules.yaml", RULES.replace("rules: []", "rules: [b]")))
        shown = self.tool("show")[1]
        rules = next(f for f in shown["files"] if f["path"] == "departments/DEMO/rules.yaml")
        self.assertTrue(rules["protected"], rules)
        code, why = self.tool("resolve", "--run", run, "--path", "departments/DEMO/rules.yaml", "--anchor", "rules:",
                              "--mode", "ours")
        self.assertEqual((code, why["result"]), (1, "refused"))
        self.assertIn("protected", why["why"])
        code, why = self.tool("finish", "--run", run)
        self.assertEqual(code, 1)
        self.assertIn("still in conflict", why["why"])
        code, why = self.tool("land", "--run", run)
        self.assertEqual(code, 1)
        self.assertIn("merge is still under way", why["why"])
        self.assertNotEqual(self.git("rev-parse", "HEAD"), self.run_git(self.origin, "rev-parse", "master"))

    def test_arguments_that_reach_nothing(self):
        run = self.stopped()
        board = "departments/DEMO/status.md"
        # the switch as it stood before 2026-11-06: refusing `keep-both-marked` is what is tested here,
        # whatever value the repository's own config.yaml carries today
        (self.root / "tools/sync-episode/config.yaml").write_text("nonblocking_dispute: false\n", encoding="utf-8")
        anchor = self.tool("show")[1]["files"][0]["hunks"][0]["anchor"]
        for args, words in (
                (("--run", "20991231T000000Z-zzzz"), "no stopped synchronisation"),
                (("--run", "../../etc"), "not a run id"),
                (("--run", run, "--path", "../outside.md"), "no `..`"),
                (("--run", run, "--path", "departments/DEMO/inny.md"), "not a file with a conflict"),
                (("--run", run, "--path", board, "--mode", "force"), "is not one of"),
                (("--run", run, "--path", board, "--mode", "ours", "--anchor", "nie ma takiego fragmentu"),
                 "matches no hunk"),
                (("--run", run, "--path", board, "--mode", "text", "--text", "<<<<<<< HEAD\nx"), "marker"),
                (("--run", run, "--path", board, "--mode", "ours", "--text", "x"), "belongs to mode `text`"),
                (("--run", run, "--path", board, "--mode", "keep-both-marked"), "switched off"),
        ):
            full = list(args)
            if "--path" in full and "--anchor" not in full:
                full += ["--anchor", anchor]
            if "--path" in full and "--mode" not in full:
                full += ["--mode", "ours"]
            if "--path" not in full:
                full += ["--path", board, "--anchor", anchor, "--mode", "ours"]
            with self.subTest(args=args):
                code, why = self.tool("resolve", *full)
                self.assertEqual((code, why["result"]), (1, "refused"), why)
                self.assertIn(words, why["why"])
        self.assertIn("<<<<<<<", (Path(json.loads((self.root / ".git/sync-mechanical" / run / "state.json")
                                                  .read_text())["worktree"]) / board).read_text(),
                      "nothing refused changed the file")

    def test_nothing_to_finish_or_land_before_the_merge_is_settled(self):
        run = self.stopped()
        self.assertEqual(self.tool("finish", "--run", run)[0], 1)
        self.assertEqual(self.tool("catch-up", "--run", run)[0], 1)
        self.assertEqual(self.tool("check", "--run", run)[0], 1)


BANK = "lessons/sa-demo.yaml"


def bank(cases: tuple[str, ...] = ("2026-11-01-ala-1",), lesson: str = "do the base thing") -> str:
    """A lesson bank the bank's own check accepts: one lesson citing the first case, more cases before it."""
    # every line of a case differs from the next one's, so git's conflict covers a whole case on each side
    body = "".join(f"  - id: {c}\n    date: '{c[:10]}'\n    signal: {('failed', 'workaround', 'better_way')[len(c) % 3]}\n"
                   f"    what: run {c} went wrong\n    evidence:\n      - session:{c}\n    recorded_by: {c[11:-2]}\n"
                   for c in cases)
    return ("schema: lesson-bank/1\nskill: sa-demo\nreviewed: '2026-11-01'\ncases:\n" + body +
            f"lessons:\n  - id: demo-lesson\n    kind: rule\n    observed: it happened\n    lesson: {lesson}\n"
            "    applies_to: always\n    does_not_apply_to: never\n    loosens: nothing\n"
            "    cases:\n      - 2026-11-01-ala-1\n    state: proposed\n    proposed_on: '2026-11-01'\n")


class LessonBanks(Stations):
    """A skill's lesson bank is protected only because it is one: it is merged by keeping both sides, validated."""

    def setUp(self) -> None:
        super().setUp()
        self.write(BANK, bank())
        self.git("add", BANK)
        self.git("commit", "-q", "-m", "docs(DEMO): bank lekcji")
        self.git("push", "-q", "origin", "HEAD:master")
        self.run_git(self.other, "pull", "-q")

    def stopped_on_bank(self, theirs: str, ours: str) -> str:
        return self.stopped(extra=(BANK, theirs), ours_extra=(BANK, ours))

    def resolve(self, run: str, anchor: str, mode: str) -> tuple[int, dict]:
        return self.tool("resolve", "--run", run, "--path", BANK, "--anchor", anchor, "--mode", mode)

    def test_both_sides_appended_a_case_and_the_merge_keeps_both(self):
        run = self.stopped_on_bank(bank(("2026-11-01-ala-1", "2026-11-05-carol-1")),
                                   bank(("2026-11-01-ala-1", "2026-11-06-bob-1")))
        code, done = self.resolve(run, "2026-11-05-carol-1", "both-ours-first")
        self.assertEqual((code, done.get("result")), (0, "resolved"), done)
        self.assertEqual((done["hunks_left"], done["staged"]), (0, True), done)
        self.assertNotIn(BANK, done["unmerged_left"])
        shown = next(f for f in self.tool("show")[1]["files"] if f["path"] == BANK)
        self.assertTrue(shown["protected"])
        staged = self.run_git(self.worktree(run), "show", f":{BANK}")
        self.assertIn("2026-11-05-carol-1", staged)
        self.assertIn("2026-11-06-bob-1", staged)
        self.assertLess(staged.index("2026-11-06-bob-1"), staged.index("2026-11-05-carol-1"))

    def test_both_sides_changed_the_same_lesson_and_nothing_is_staged(self):
        run = self.stopped_on_bank(bank(lesson="do the theirs thing"), bank(lesson="do the ours thing"))
        worktree = self.worktree(run)
        before = (worktree / BANK).read_text(encoding="utf-8")
        code, why = self.resolve(run, "do the ours thing", "both-ours-first")
        self.assertEqual((code, why["result"]), (1, "refused"))
        self.assertIn("both sides changed the same lesson — a person settles it", why["why"])
        self.assertEqual((worktree / BANK).read_text(encoding="utf-8"), before)
        self.assertIn(BANK, self.run_git(worktree, "diff", "--name-only", "--diff-filter=U").splitlines())

    def test_a_mode_that_drops_a_side_stays_refused_for_a_bank(self):
        run = self.stopped_on_bank(bank(("2026-11-01-ala-1", "2026-11-05-carol-1")),
                                   bank(("2026-11-01-ala-1", "2026-11-06-bob-1")))
        for mode in ("ours", "theirs", "union-rows-bydate"):
            code, why = self.resolve(run, "2026-11-05-carol-1", mode)
            self.assertEqual((code, why["result"]), (1, "refused"), mode)
            self.assertIn("both-ours-first", why["why"])
        code, why = self.resolve(run, "2026-11-05-carol-1", "keep-both-marked")
        self.assertEqual(code, 1)
        self.assertIn("lesson bank", why["why"])

    def stopped_on_two_shapes(self) -> str:
        """Ours adds a case and leaves `lessons: []`; origin replaces `lessons: []` with a list — as in a real run."""
        base = bank(("2026-11-01-ala-1",)).split("lessons:\n")[0] + "lessons: []\n"
        self.write(BANK, base)
        self.git("commit", "-q", "-am", "docs(DEMO): bank bez lekcji")
        self.git("push", "-q", "origin", "HEAD:master")
        self.run_git(self.other, "pull", "-q")
        ours = bank(("2026-11-01-ala-1", "2026-11-06-bob-1")).split("lessons:\n")[0] + "lessons: []\n"
        return self.stopped_on_bank(bank(), ours)

    def test_a_duplicate_key_is_refused_and_text_is_suggested(self):
        run = self.stopped_on_two_shapes()
        worktree = self.worktree(run)
        before = (worktree / BANK).read_text(encoding="utf-8")
        code, why = self.resolve(run, "2026-11-06-bob-1", "both-ours-first")
        self.assertEqual((code, why["result"]), (1, "refused"), why)
        self.assertIn("`lessons` is there twice", why["why"])
        self.assertIn("mode `text`", why["why"])
        self.assertEqual((worktree / BANK).read_text(encoding="utf-8"), before)

    def test_text_joins_both_sides_into_a_valid_bank(self):
        run = self.stopped_on_two_shapes()
        worktree = self.worktree(run)
        hunk = next(f for f in self.tool("show")[1]["files"] if f["path"] == BANK)["hunks"][0]
        self.assertIn("lessons: []", hunk["ours"])
        joined = hunk["ours"].replace("lessons: []", bank().split("lessons:\n")[1].join(["lessons:\n", ""]).rstrip("\n"))
        code, done = self.tool("resolve", "--run", run, "--path", BANK, "--anchor", "2026-11-06-bob-1",
                               "--mode", "text", "--text", joined)
        self.assertEqual((code, done.get("result"), done.get("staged")), (0, "resolved", True), done)
        staged = self.run_git(worktree, "show", f":{BANK}")
        self.assertIn("2026-11-06-bob-1", staged)
        self.assertIn("demo-lesson", staged)
        self.assertEqual(staged.count("lessons:"), 1)

    def test_another_protected_path_is_still_refused_in_every_mode(self):
        path = "skills/sa-demo/SKILL.md"
        self.write(path, "# demo\n\n- a\n")
        self.git("add", path)
        self.git("commit", "-q", "-m", "docs(DEMO): skill")
        self.git("push", "-q", "origin", "HEAD:master")
        self.run_git(self.other, "pull", "-q")
        self.theirs_pushed("| 2026-11-05 | wiersz Alicji |", (path, "# demo\n\n- a theirs\n"))
        self.write(path, "# demo\n\n- a ours\n")
        self.git("commit", "-q", "-am", "docs(DEMO): skill ours")
        result = self.sync()
        self.assertEqual(result["result"], "konflikt", result)
        run = Path(result["handoff"]).parent.name
        for mode in ("both-ours-first", "union-rows"):
            code, why = self.tool("resolve", "--run", run, "--path", path, "--anchor", "a ours", "--mode", mode)
            self.assertEqual((code, why["result"]), (1, "refused"), mode)
            self.assertIn("is protected", why["why"])


STORE = "departments/DEMO/rules.yaml"


def rule(rid: str, content: str, last: str = "counter: 1", kind: str = "operator-correction", day: str = "01",
         home: str = "DEMO") -> str:
    """One record of a rule store that the store's own check accepts; `last` is its last line."""
    return (f"  - id: {rid}\n    content: {content}\n    scope: {rid} scope\n    anti_scope: {rid} anti scope\n"
            f"    exception_path: ask the person about {rid}\n    source_signal:\n      kind: {kind}\n"
            f"      source: chat, 2026-11-{day}\n    home: {home}\n    state: proposed\n    {last}\n")


BASE_RULE = rule("base-rule", "Do the base thing.")
# two new rules whose last lines differ, so git's conflict covers each rule whole on its side
THEIRS_RULE = rule("theirs-rule", "Do the theirs thing.", kind="incident", day="05")
OURS_RULE = rule("ours-rule", "Do the ours thing.", last="counter: 2", day="06")


def store(*rules: str, home: str = "DEMO") -> str:
    """A rule store of the home `home` that the store's own check accepts, holding these records."""
    return (f"schema: rule-store/1\nhome: {home}\ncovering_role: unsettled\nlast_updated: '2026-11-01'\nrules:\n"
            + "".join(rules))


class RuleStores(Stations):
    """A rule store is protected only because it is one: it is merged by keeping both sides, validated by the rules
    tool's own check, and kept rule by rule as the side that changed each rule has it (the operator, 7.11)."""

    def setUp(self) -> None:
        super().setUp()
        self.write(STORE, store(BASE_RULE))
        self.git("commit", "-q", "-am", "docs(DEMO): magazyn reguł z jedną regułą")
        self.git("push", "-q", "origin", "HEAD:master")
        self.run_git(self.other, "pull", "-q")

    def stopped_on_store(self, theirs: str, ours: str) -> str:
        return self.stopped(extra=(STORE, theirs), ours_extra=(STORE, ours))

    def resolve(self, run: str, anchor: str, mode: str, text: str | None = None) -> tuple[int, dict]:
        given = ("--text", text) if text is not None else ()
        return self.tool("resolve", "--run", run, "--path", STORE, "--anchor", anchor, "--mode", mode, *given)

    def shown(self, path: str = STORE) -> dict:
        return next(f for f in self.tool("show")[1]["files"] if f["path"] == path)

    def unmerged(self, run: str) -> list[str]:
        return self.run_git(self.worktree(run), "diff", "--name-only", "--diff-filter=U").splitlines()

    def test_both_sides_added_a_rule_and_the_merge_keeps_both_on_origin(self):
        run = self.stopped_on_store(store(BASE_RULE, THEIRS_RULE), store(BASE_RULE, OURS_RULE))
        shown = self.shown()
        self.assertTrue(shown["protected"])
        self.assertEqual(len(shown["hunks"]), 1, shown["hunks"])
        code, done = self.resolve(run, "Do the theirs thing.", "both-ours-first")
        self.assertEqual((code, done.get("result")), (0, "resolved"), done)
        self.assertEqual((done["hunks_left"], done["staged"]), (0, True), done)
        self.assertNotIn(STORE, done["unmerged_left"])
        merged = store(BASE_RULE, OURS_RULE, THEIRS_RULE).rstrip("\n")
        self.assertEqual(self.run_git(self.worktree(run), "show", f":{STORE}"), merged)
        board = self.shown("departments/DEMO/status.md")["hunks"][0]["anchor"]
        self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md", "--anchor", board,
                  "--mode", "union-rows-bydate")
        code, finished = self.tool("finish", "--run", run)
        self.assertEqual((code, finished["result"]), (0, "committed"), finished)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)
        self.assertEqual(self.run_git(self.origin, "show", f"master:{STORE}"), merged)

    def test_the_same_rule_changed_on_both_sides_is_refused_in_every_mode_and_nothing_is_written(self):
        run = self.stopped_on_store(store(rule("base-rule", "Do the theirs thing.")),
                                    store(rule("base-rule", "Do the ours thing.")))
        worktree = self.worktree(run)
        before = (worktree / STORE).read_text(encoding="utf-8")
        for mode, text in (("both-ours-first", None), ("union-rows", None),
                           ("text", "    content: Do the ours thing.\n")):
            code, why = self.resolve(run, "Do the ours thing.", mode, text)
            self.assertEqual((code, why["result"]), (1, "refused"), mode)
            self.assertIn("both sides changed the same rule — a person settles it", why["why"])
            self.assertIn("`base-rule`", why["why"])
        self.assertEqual((worktree / STORE).read_text(encoding="utf-8"), before)
        self.assertIn(STORE, self.unmerged(run))

    def test_a_mode_that_drops_a_side_stays_refused_for_a_store(self):
        run = self.stopped_on_store(store(BASE_RULE, THEIRS_RULE), store(BASE_RULE, OURS_RULE))
        for mode in ("ours", "theirs", "union-rows-bydate", "keep-both-marked"):
            code, why = self.resolve(run, "Do the theirs thing.", mode)
            self.assertEqual((code, why["result"]), (1, "refused"), mode)
            self.assertIn("is a rule store", why["why"])
            self.assertIn("both-ours-first", why["why"])

    def stopped_on_two_rules_ending_alike(self) -> str:
        """Both sides add a rule whose last three lines are the same — git leaves those lines once, after the hunk."""
        return self.stopped_on_store(store(BASE_RULE, rule("theirs-rule", "Do the theirs thing.", day="05")),
                                     store(BASE_RULE, rule("ours-rule", "Do the ours thing.", day="06")))

    def test_a_merged_store_that_is_not_valid_is_refused_and_put_back(self):
        run = self.stopped_on_two_rules_ending_alike()
        worktree = self.worktree(run)
        before = (worktree / STORE).read_text(encoding="utf-8")
        code, why = self.resolve(run, "Do the theirs thing.", "both-ours-first")
        self.assertEqual((code, why["result"]), (1, "refused"), why)
        self.assertIn("the merged rule store is not valid", why["why"])
        self.assertIn("rule `ours-rule`: missing `home`", why["why"])
        self.assertIn("mode `text`", why["why"])
        self.assertEqual((worktree / STORE).read_text(encoding="utf-8"), before)
        self.assertIn(STORE, self.unmerged(run))

    def test_text_joins_both_rules_and_a_rule_left_out_is_refused(self):
        run = self.stopped_on_two_rules_ending_alike()
        hunk = self.shown()["hunks"][0]
        code, why = self.resolve(run, "Do the theirs thing.", "text", hunk["ours"] + "\n")
        self.assertEqual((code, why["result"]), (1, "refused"), why)
        self.assertIn("the rule `theirs-rule` is missing", why["why"])
        joined = hunk["ours"] + "\n    home: DEMO\n    state: proposed\n    counter: 1\n" + hunk["theirs"] + "\n"
        code, done = self.resolve(run, "Do the theirs thing.", "text", joined)
        self.assertEqual((code, done.get("result"), done.get("staged")), (0, "resolved", True), done)
        self.assertEqual(self.run_git(self.worktree(run), "show", f":{STORE}"),
                         store(BASE_RULE, rule("ours-rule", "Do the ours thing.", day="06"),
                               rule("theirs-rule", "Do the theirs thing.", day="05")).rstrip("\n"))

    def test_a_rule_one_side_changed_beside_a_rule_the_other_added_is_kept_as_that_side_has_it(self):
        raised = rule("base-rule", "Do the base thing.", last="counter: 2")
        run = self.stopped_on_store(store(BASE_RULE, THEIRS_RULE), store(raised))
        hunk = self.shown()["hunks"][0]
        self.assertEqual(hunk["ours"], "    counter: 2")
        code, why = self.resolve(run, "theirs-rule scope", "both-ours-first")
        self.assertEqual((code, why["result"]), (1, "refused"), why)
        self.assertIn("the key `counter` is there twice", why["why"])
        code, why = self.resolve(run, "theirs-rule scope", "text", hunk["theirs"] + "\n")
        self.assertEqual((code, why["result"]), (1, "refused"), why)
        self.assertIn("the rule `base-rule` is not as the side that changed it has it", why["why"])
        code, done = self.resolve(run, "theirs-rule scope", "text", hunk["ours"] + "\n" + THEIRS_RULE)
        self.assertEqual((code, done.get("result"), done.get("staged")), (0, "resolved", True), done)
        self.assertEqual(self.run_git(self.worktree(run), "show", f":{STORE}"),
                         store(raised, THEIRS_RULE).rstrip("\n"))

    def test_a_store_in_a_skill_folder_is_still_refused_in_every_mode(self):
        path = "skills/sa-demo/rules.yaml"
        base = rule("skill-rule", "Do the skill thing.", home="sa-demo")
        self.write(path, store(base, home="sa-demo"))
        self.git("add", path)
        self.git("commit", "-q", "-m", "docs(DEMO): magazyn reguł skilla")
        self.git("push", "-q", "origin", "HEAD:master")
        self.run_git(self.other, "pull", "-q")
        run = self.stopped(
            extra=(path, store(base, rule("theirs-rule", "Do the theirs thing.", kind="incident", home="sa-demo"),
                               home="sa-demo")),
            ours_extra=(path, store(base, rule("ours-rule", "Do the ours thing.", last="counter: 2", home="sa-demo"),
                                    home="sa-demo")))
        for mode in ("both-ours-first", "union-rows", "text"):
            code, why = self.tool("resolve", "--run", run, "--path", path, "--anchor", "Do the ours thing.",
                                  "--mode", mode, *(("--text", "x\n") if mode == "text" else ()))
            self.assertEqual((code, why["result"]), (1, "refused"), mode)
            self.assertIn("is protected", why["why"])


TASK_PATH = "departments/DEMO/tasks/t2.md"
ARCHIVED = "departments/DEMO/tasks/_archive/t2.md"
TASK = ('---\nid: DEMO-0002\ntitle: "Zadanie próbne"\nowner: alice\nstatus: todo\npriority: normal\n'
        'created: 2026-11-10\n---\n\nTreść zadania.\n')
CLOSED = TASK.replace("status: todo", "status: done").replace("created: 2026-11-10\n",
                                                              "created: 2026-11-10\nclosed: 2026-11-11\n")
STARTED = TASK.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 11.11\n"


class ReservationCopies(Stations):
    """A task reserved by number (tools/task-reserve/) is a commit of its own pushed to origin and a commit with the
    identical patch on our branch — a local copy. Moved to the archive on one side, it is kept by git under both paths
    unless the merge drops the old one; changed on the side that kept it, it is a conflict for a person (the reviews
    of 11.11: both paths landed on origin through a run that stopped after its merge commit, and through catch-up)."""

    def reserve(self, text: str = TASK) -> None:
        """What `reserve.py claim` does: a commit on origin's tip with nothing but the new file, pushed, and a commit
        with the identical patch on our HEAD, which is ahead."""
        self.git("fetch", "-q", "origin")
        env = dict(self.env, GIT_INDEX_FILE=str(self.tmp / "reserve-index"))

        def plumb(*args: str, input: str | None = None) -> str:
            r = subprocess.run(["git", *args], cwd=str(self.root), env=env, input=input, capture_output=True,
                               text=True)
            if r.returncode:
                raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
            return r.stdout.strip()

        blob = plumb("hash-object", "-w", "--stdin", input=text)

        def commit_on(parent: str) -> str:
            plumb("read-tree", parent)
            plumb("update-index", "--add", "--cacheinfo", f"100644,{blob},{TASK_PATH}")
            return plumb("commit-tree", plumb("write-tree"), "-p", parent, "-m", "docs(DEMO): zarezerwowane DEMO-0002")

        claim = commit_on(self.git("rev-parse", "origin/master"))
        self.git("push", "-q", "origin", f"{claim}:refs/heads/master")
        self.git("reset", "-q", "--keep", commit_on(self.git("rev-parse", "HEAD")))

    def archive(self, station: Path, closed: str = CLOSED) -> None:
        (station / ARCHIVED).parent.mkdir(parents=True, exist_ok=True)
        self.run_git(station, "mv", TASK_PATH, ARCHIVED)
        self.write(ARCHIVED, closed, station)
        self.run_git(station, "commit", "-q", "-am", "docs(DEMO): DEMO-0002 zamknięte")

    def started_here(self) -> None:
        self.write(TASK_PATH, STARTED)
        self.git("commit", "-q", "-am", "docs(DEMO): DEMO-0002 zaczęte")

    def archived_on_origin(self) -> None:
        self.run_git(self.other, "pull", "-q")
        self.archive(self.other)
        self.run_git(self.other, "push", "-q", "origin", "master")
        self.git("fetch", "-q", "origin")

    def settled_board(self) -> str:
        run = self.stopped()
        anchor = self.tool("show")[1]["files"][0]["hunks"][0]["anchor"]
        self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md", "--anchor", anchor,
                  "--mode", "union-rows-bydate")
        code, finished = self.tool("finish", "--run", run)
        self.assertEqual((code, finished["result"]), (0, "committed"), finished)
        return run

    def on_origin(self) -> list[str]:
        return self.run_git(self.origin, "ls-tree", "-r", "--name-only", "master").splitlines()

    def assert_waits_for_a_person(self, run: str) -> None:
        shown = self.tool("show", "--run", run)[1]
        self.assertEqual(shown["state"], "merging", shown)
        task = next(f for f in shown["files"] if f["path"] == TASK_PATH)
        self.assertTrue(task["unmerged"], task)
        self.assertIn(task["kind"], ("deleted-on-origin", "deleted-on-our-side"), task)
        code, why = self.tool("resolve", "--run", run, "--path", TASK_PATH, "--anchor", "status", "--mode", "ours")
        self.assertEqual(code, 1, why)
        self.assertIn("a person decides", why["why"])
        code, why = self.tool("finish", "--run", run)
        self.assertEqual(code, 1, why)
        self.assertIn("still in conflict", why["why"])
        code, why = self.tool("land", "--run", run)
        self.assertEqual(code, 1, why)
        self.assertIn("merge is still under way", why["why"])

    def finished_by_a_person(self, run: str) -> None:
        """A person keeps the move — the archived file as the side that moved it has it — and the helper finishes."""
        self.run_git(self.worktree(run), "rm", "-q", TASK_PATH)
        code, finished = self.tool("finish", "--run", run)
        self.assertEqual((code, finished["result"]), (0, "committed"), finished)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)
        self.assertIn(ARCHIVED, self.on_origin())
        self.assertNotIn(TASK_PATH, self.on_origin())

    def test_a_run_whose_only_stop_is_a_moved_and_changed_task_waits_for_a_person(self):
        """Gap C: with no other conflict the run committed its merge and stopped after it, so `show` called the file
        settled, `finish` had nothing to finish and `land` sent both paths to origin."""
        self.add_row(self.root, "| 2026-11-06 | wiersz Boba |", "docs(DEMO): wiersz tej stacji")  # ahead: a copy
        self.reserve()
        self.started_here()
        self.archived_on_origin()
        result = self.sync()
        self.assertEqual(result["result"], "konflikt", result)
        run = Path(result["handoff"]).parent.name
        self.assert_waits_for_a_person(run)
        self.assertNotIn(TASK_PATH, self.on_origin())
        self.finished_by_a_person(run)

    def test_a_task_reserved_and_archived_here_while_the_run_waits_lands_once(self):
        """Gap D: catch-up merged the branch's new commits and origin's with no rule for a moved copy — the claim on
        origin and our archived file both landed."""
        run = self.settled_board()
        self.reserve()
        self.archive(self.root)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["next"]), (0, "catch-up, check, then land again"), landed)
        code, caught = self.tool("catch-up", "--run", run)
        self.assertEqual((code, caught["result"]), (0, "merged"), caught)
        self.assertEqual([m["kind"] for m in caught["merged"]], ["branch", "origin"])
        subject = self.run_git(self.worktree(run), "log", "-1", "--format=%B")
        self.assertTrue(subject.startswith("chore(repo): scalenie z originem"), subject)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)
        self.assertIn(ARCHIVED, self.on_origin())
        self.assertNotIn(TASK_PATH, self.on_origin())
        self.assertEqual(self.run_git(self.origin, "show", f"master:{ARCHIVED}") + "\n", CLOSED)
        self.assertEqual([m["dropped"] for m in caught["merged"]], [[], [TASK_PATH]])

    def test_finish_applies_the_rule_to_a_catch_up_merge_that_was_cut_short(self):
        """A catch-up stopped between its merge and the rule — the process killed, a timeout, an error in the rule —
        left the merge under way with both paths staged, and `finish` committed it as it stood (the review of 11.11):
        `finish` applies the rule to a catch-up merge the ledger does not mark as ruled."""
        run = self.settled_board()
        self.reserve()
        self.archive(self.root)
        wt = self.worktree(run)
        state = json.loads((self.root / ".git/sync-mechanical" / run / "state.json").read_text(encoding="utf-8"))
        result = self.run_git(wt, "rev-parse", "HEAD")
        branch_tip = self.git("rev-parse", "master")
        self.run_git(wt, "merge", "-q", "--no-ff", "--no-edit", "-m", "chore(repo): gałąź", branch_tip)
        caught_up = self.run_git(wt, "rev-parse", "HEAD")
        origin_tip = self.git("rev-parse", "origin/master")
        ledger = {"merges": [{"kind": "origin", "first_parent": state["old"], "merged": state["upstream"]},
                             {"kind": "branch", "first_parent": result, "merged": branch_tip, "ruled": True},
                             {"kind": "origin", "first_parent": caught_up, "merged": origin_tip}]}
        (self.root / ".git/sync-mechanical" / run / "episode.json").write_text(json.dumps(ledger), encoding="utf-8")
        self.run_git(wt, "merge", "-q", "--no-ff", "--no-commit", "-m", "chore(repo): scalenie z originem", origin_tip)
        code, finished = self.tool("finish", "--run", run)
        self.assertEqual((code, finished["result"]), (0, "committed"), finished)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)
        self.assertIn(ARCHIVED, self.on_origin())
        self.assertNotIn(TASK_PATH, self.on_origin())
        self.assertEqual(finished["dropped"], [TASK_PATH])

    def test_a_task_reserved_here_and_archived_on_origin_while_the_run_waits_goes_to_a_person(self):
        """Gap D, changed on the side that kept it: catch-up stops with the kept path a conflict of git's shape."""
        run = self.settled_board()
        self.reserve()
        self.started_here()
        self.archived_on_origin()
        code, caught = self.tool("catch-up", "--run", run)
        self.assertEqual((code, caught["result"], caught.get("merging")), (0, "conflict", "origin"), caught)
        self.assertEqual(caught["unmerged_left"], [TASK_PATH])
        self.assertEqual(caught["moved_and_changed"], [TASK_PATH])
        self.assertEqual(self.run_git(self.worktree(run), "show", f":1:{TASK_PATH}") + "\n", TASK)
        self.assertEqual(self.run_git(self.worktree(run), "show", f":2:{TASK_PATH}") + "\n", STARTED)
        self.assert_waits_for_a_person(run)
        self.finished_by_a_person(run)

    def test_a_task_reserved_and_started_here_while_the_run_waits_merges_on_the_copy(self):
        """The run's own merge settles a reserved task edited before the merge on the copy's content; catch-up did not,
        so the same task reserved while a run waited gave the helper an add/add conflict on every line edited (item 3
        of the review of 12.11)."""
        run = self.settled_board()
        self.reserve()
        self.started_here()
        code, caught = self.tool("catch-up", "--run", run)
        self.assertEqual((code, caught["result"]), (0, "merged"), caught)
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "ok"), landed)
        self.assertEqual(self.run_git(self.origin, "show", f"master:{TASK_PATH}") + "\n", STARTED)

    # A task the number tools recognise: the sequential shape under the copied task contract's prefix.
    NUMBERED = TASK.replace("DEMO-0002", "REPO-2")

    def with_collision_tools(self) -> None:
        """The repository's collision forecast in the clone's config, with the files it runs."""
        for rel in ("tools/sync-git/task_ids.py", "tools/sync-git/common.py"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, self.root / rel)
        config = SYNC_CONFIG.replace("  collisions: []\n", "  collisions:\n"
                                     "    - [tools/sync-git/task_ids.py, collisions, --against, \"{upstream}\"]\n")
        self.write("tools/sync-mechanical/config.yaml", config)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore(tools): prognoza kolizji numerów w próbie")
        self.git("push", "-q", "origin", "master")
        self.run_git(self.other, "pull", "-q")

    def test_a_task_moved_to_two_places_while_the_run_waits_is_a_collision_not_two_paths(self):
        """Reserved while the run waited, archived on our branch and handed to another entity on origin: neither side
        kept the old path, so the moved-copy rule has nothing to drop, and catch-up — with no collision forecast before
        its merges — put the id under two paths (item 2 of the review of 12.11)."""
        self.with_collision_tools()
        run = self.settled_board()
        self.reserve(self.NUMBERED)
        self.archive(self.root, self.NUMBERED.replace("status: todo", "status: done"))
        self.run_git(self.other, "pull", "-q")
        handed = "departments/OTHER/tasks/t2.md"
        (self.other / handed).parent.mkdir(parents=True)
        self.run_git(self.other, "mv", TASK_PATH, handed)
        self.run_git(self.other, "commit", "-q", "-m", "docs(DEMO): REPO-2 oddane innej encji")
        self.run_git(self.other, "push", "-q", "origin", "master")
        self.git("fetch", "-q", "origin")
        code, caught = self.tool("catch-up", "--run", run)
        self.assertEqual((code, caught["result"], caught.get("merging")), (0, "collision", "origin"), caught)
        self.assertIn("REPO-2", json.dumps(caught["collisions"], ensure_ascii=False))
        self.assertEqual([m["kind"] for m in caught["merged"]], ["branch"])
        wt = self.worktree(run)
        self.assertFalse((Path(self.run_git(wt, "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").exists())
        self.assertEqual(self.run_git(wt, "status", "--porcelain"), "")
        code, landed = self.tool("land", "--run", run)
        self.assertEqual((code, landed["result"]), (0, "konflikt"), landed)
        self.assertNotIn(ARCHIVED, self.on_origin())

    def caught_up_on_two_notes(self) -> str:
        """Both stations hold `notes/g[1].md` (a dated note) and `notes/g1.md`; once the run is settled each station
        changes both, so catch-up's merge of origin stops on `g1.md` while resolve.py settles the date of `g[1].md`."""
        self.write("notes/g[1].md", "updated: 2026-11-01\n\nnotatka\n")
        self.write("notes/g1.md", "gamma\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs(DEMO): notatki")
        self.git("push", "-q", "origin", "master")
        self.run_git(self.other, "pull", "-q")
        run = self.settled_board()
        self.write("notes/g[1].md", "updated: 2026-11-07\n\nnotatka\n")
        self.write("notes/g1.md", "gamma from here\n")
        self.git("commit", "-q", "-am", "docs(DEMO): notatki tej stacji")
        self.write("notes/g[1].md", "updated: 2026-11-08\n\nnotatka\n", self.other)
        self.write("notes/g1.md", "gamma from the other station\n", self.other)
        self.run_git(self.other, "commit", "-q", "-am", "docs(DEMO): notatki drugiej stacji")
        self.run_git(self.other, "push", "-q", "origin", "master")
        self.git("fetch", "-q", "origin")
        code, caught = self.tool("catch-up", "--run", run)
        self.assertEqual((code, caught["result"], caught.get("merging")), (0, "conflict", "origin"), caught)
        return run

    def test_a_settled_path_with_a_glob_character_stages_only_itself_in_catch_up(self):
        """`git add -- notes/g[1].md` is a pattern that stages `notes/g1.md` too, markers and all: the conflict left
        for the helper was no conflict any more, `resolve` refused it and `finish` refused the staged markers (item 6
        of the review of 12.11)."""
        run = self.caught_up_on_two_notes()
        shown = self.tool("show", "--run", run)[1]
        self.assertEqual(shown["unmerged_left"], ["notes/g1.md"], shown)
        self.assertEqual(self.run_git(self.worktree(run), "show", ":0:notes/g[1].md") + "\n",
                         "updated: 2026-11-08\n\nnotatka\n")

    def test_show_after_a_catch_up_conflict_names_the_sides_of_that_merge_and_saves_their_versions(self):
        """`show` read the sides of the run — our point before it and origin's of its fetch — so after a catch-up
        stopped the commits it listed and the versions it pointed at belonged to another merge (item 6 of the review
        of 12.11)."""
        run = self.caught_up_on_two_notes()
        shown = self.tool("show", "--run", run)[1]
        self.assertEqual(shown["merge"]["kind"], "origin", shown)
        note = next(f for f in shown["files"] if f["path"] == "notes/g1.md")
        self.assertEqual(note["ours_commits"][0]["subject"], "docs(DEMO): notatki tej stacji")
        self.assertEqual(note["theirs_commits"][0]["subject"], "docs(DEMO): notatki drugiej stacji")
        read = {side: Path(path).read_text(encoding="utf-8") for side, path in note["versions"].items()}
        self.assertEqual(read, {"ours": "gamma from here\n", "theirs": "gamma from the other station\n",
                                "base": "gamma\n"})
        self.assertNotIn("departments/DEMO/status.md", [f["path"] for f in shown["files"]],
                         "the run's own files are settled; the merge under way is catch-up's")

    def test_keep_both_marked_after_a_catch_up_conflict_names_the_authors_of_that_merge(self):
        """`resolve` read the authors from the run's sides, so the block of a catch-up conflict said „nieznany autor”
        twice (the independent review of 12.11, finding 5)."""
        run = self.caught_up_on_two_notes()
        (self.root / "tools/sync-episode/config.yaml").write_text("nonblocking_dispute: true\n", encoding="utf-8")
        note = next(f for f in self.tool("show", "--run", run)[1]["files"] if f["path"] == "notes/g1.md")
        code, done = self.tool("resolve", "--run", run, "--path", "notes/g1.md", "--anchor",
                               note["hunks"][0]["anchor"], "--mode", "keep-both-marked")
        self.assertEqual(code, 0, done)
        block = (self.worktree(run) / "notes/g1.md").read_text(encoding="utf-8").splitlines()[0]
        self.assertIn("wersja 1: Test ", block)
        self.assertNotIn("nieznany autor", block)

    def test_resolve_stages_a_path_with_a_glob_character_and_only_it(self):
        """`git add -- notes/g[1].md` staged `notes/g1.md` too, markers and all: no conflict was left to resolve and
        `finish` refused the staged markers (the independent review of 12.11, finding 6)."""
        self.write("notes/g[1].md", "jeden\n")
        self.write("notes/g1.md", "gamma\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs(DEMO): notatki")
        self.git("push", "-q", "origin", "master")
        self.run_git(self.other, "pull", "-q")
        self.write("notes/g[1].md", "jeden — tu\n")
        self.write("notes/g1.md", "gamma — tu\n")
        self.git("commit", "-q", "-am", "docs(DEMO): notatki tej stacji")
        self.write("notes/g[1].md", "jeden — tam\n", self.other)
        self.write("notes/g1.md", "gamma — tam\n", self.other)
        self.run_git(self.other, "commit", "-q", "-am", "docs(DEMO): notatki drugiej stacji")
        self.run_git(self.other, "push", "-q", "origin", "master")
        result = self.sync()
        self.assertEqual(result["result"], "konflikt", result)
        run = Path(result["handoff"]).parent.name
        g = next(f for f in self.tool("show", "--run", run)[1]["files"] if f["path"] == "notes/g[1].md")
        code, done = self.tool("resolve", "--run", run, "--path", "notes/g[1].md", "--anchor", g["hunks"][0]["anchor"],
                               "--mode", "ours")
        self.assertEqual((code, done["unmerged_left"]), (0, ["notes/g1.md"]), done)

    def test_a_collision_tool_the_branch_adds_meanwhile_runs_in_catch_up(self):
        """catch-up ran the scripts of the result's checkout under the config of the main directory, so a forecast the
        branch added while the run waited was a missing file before every catch-up — the helper looped between land
        and catch-up (the independent review of 12.11, finding 3). It runs the main directory's scripts, as the run
        does."""
        self.with_collision_tools()
        run = self.settled_board()
        self.write("tools/sync-git/newcheck.py", "import sys\nsys.exit(0)\n")
        config = (self.root / "tools/sync-mechanical/config.yaml").read_text(encoding="utf-8")
        self.write("tools/sync-mechanical/config.yaml",
                   config.replace("  collisions:\n", "  collisions:\n    - [tools/sync-git/newcheck.py, \"{upstream}\"]\n", 1))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "chore(tools): nowa prognoza kolizji")
        code, caught = self.tool("catch-up", "--run", run)
        self.assertEqual((code, caught["result"]), (0, "merged"), caught)


NOTE = "departments/DEMO/notatka.md"


class WholeFiles(Stations):
    """A file deleted on one side and changed on the other has no hunk, so `resolve` refused it and every such file
    waited for a person (13.11, gap s1); nor could the tool read a path of the merged tree
    beside the run's saved versions (gap s2), nor the number verifiers' whole output (gap s5)."""

    def stopped_on_a_deletion(self, deleted_on: str) -> str:
        """The note committed on both stations; one side deletes it, the other changes it; the run stops on it."""
        self.write(NOTE, "# notatka\n\nwspólna treść\n")
        self.git("add", NOTE)
        self.git("commit", "-q", "-m", "docs(DEMO): notatka")
        self.git("push", "-q", "origin", "master")
        self.run_git(self.other, "pull", "-q")
        deleting, changing = (self.other, self.root) if deleted_on == "origin" else (self.root, self.other)
        self.run_git(deleting, "rm", "-q", NOTE)
        self.run_git(deleting, "commit", "-q", "-m", "docs(DEMO): notatka usunięta")
        self.write(NOTE, "# notatka\n\nwspólna treść\n\nzmiana drugiej strony\n", changing)
        self.run_git(changing, "commit", "-q", "-am", "docs(DEMO): notatka zmieniona")
        self.run_git(self.other, "push", "-q", "origin", "master")
        result = self.sync()
        self.assertEqual(result["result"], "konflikt", result)
        return Path(result["handoff"]).parent.name

    def settle(self, run: str, mode: str, path: str = NOTE) -> tuple[int, dict]:
        return self.tool("resolve-file", "--run", run, "--path", path, "--mode", mode)

    def test_a_note_deleted_on_origin_and_changed_here_is_deleted_and_lands(self):
        run = self.stopped_on_a_deletion("origin")
        note = next(f for f in self.tool("show")[1]["files"] if f["path"] == NOTE)
        self.assertEqual((note["kind"], note.get("hunks")), ("deleted-on-origin", None), note)
        code, read = self.tool("read", "--run", run, "--path", NOTE)
        self.assertEqual((code, read["in_conflict"], read["kind"]), (0, True, "deleted-on-origin"), read)
        self.assertIn("zmiana drugiej strony", read["ours"]["text"])
        self.assertEqual((read["theirs"], read["base"]["text"]), ({"present": False}, "# notatka\n\nwspólna treść\n"))
        self.assertIn("zmiana drugiej strony", read["merged"]["text"], "the worktree keeps our changed file")
        code, done = self.settle(run, "delete")
        self.assertEqual((code, done["kept"], done["unmerged_left"]), (0, "deleted", []), done)
        self.assertEqual(self.settle(run, "delete")[1]["result"], "already-resolved", "the same call twice is no refusal")
        code, why = self.settle(run, "ours")
        self.assertEqual((code, why["result"]), (1, "refused"), "another value once settled is refused")
        self.assertEqual(self.tool("finish", "--run", run)[1]["result"], "committed")
        code, read = self.tool("read", "--run", run, "--path", NOTE)
        self.assertEqual((code, read["kind"], read["merged"]), (0, "committed", {"present": False}), read)
        self.assertEqual(self.tool("land", "--run", run)[1]["result"], "ok")
        self.assertNotIn(NOTE, self.run_git(self.origin, "ls-tree", "-r", "--name-only", "master"))

    def test_a_note_deleted_here_and_changed_on_origin_keeps_origins_version(self):
        run = self.stopped_on_a_deletion("ours")
        code, done = self.settle(run, "theirs")
        self.assertEqual((code, done["kind"], done["kept"]), (0, "deleted-on-our-side", "theirs"), done)
        self.assertEqual(self.tool("finish", "--run", run)[1]["result"], "committed")
        self.assertEqual(self.tool("land", "--run", run)[1]["result"], "ok")
        self.assertIn("zmiana drugiej strony", self.run_git(self.origin, "show", f"master:{NOTE}"))

    def test_ours_of_the_side_that_deleted_keeps_the_deletion(self):
        run = self.stopped_on_a_deletion("ours")
        code, done = self.settle(run, "ours")
        self.assertEqual((code, done["kept"]), (0, "deleted"), done)

    def test_what_resolve_file_refuses(self):
        rules = "departments/DEMO/rules.yaml"
        run = self.stopped(extra=("departments/DEMO/rules.yaml", RULES.replace("rules: []", "rules: [a]")),
                           ours_extra=("departments/DEMO/rules.yaml", RULES.replace("rules: []", "rules: [b]")))
        for args, words in ((("--path", "departments/DEMO/status.md", "--mode", "ours"), "hunk by hunk"),
                            (("--path", rules, "--mode", "theirs"), "protected"),
                            (("--path", "departments/DEMO/status.md", "--mode", "force"), "is not one of"),
                            (("--path", "../outside.md", "--mode", "ours"), "no `..`"),
                            (("--path", "departments/DEMO/inny.md", "--mode", "ours"), "not a file with a conflict")):
            with self.subTest(args=args):
                code, why = self.tool("resolve-file", "--run", run, *args)
                self.assertEqual((code, why["result"]), (1, "refused"), why)
                self.assertIn(words, why["why"])
        self.assertEqual(sorted(self.tool("show")[1]["unmerged_left"]), ["departments/DEMO/rules.yaml",
                                                                         "departments/DEMO/status.md"],
                         "nothing refused was settled")

    def test_a_binary_file_takes_one_side_never_a_deletion(self):
        art = "departments/DEMO/obraz.bin"
        self.write(art, "\0base\n")
        self.git("add", art)
        self.git("commit", "-q", "-m", "docs(DEMO): obraz")
        self.git("push", "-q", "origin", "master")
        self.run_git(self.other, "pull", "-q")
        (self.other / art).write_bytes(b"\0theirs\n")
        self.run_git(self.other, "commit", "-q", "-am", "docs(DEMO): obraz tam")
        self.run_git(self.other, "push", "-q", "origin", "master")
        (self.root / art).write_bytes(b"\0ours\n")
        self.git("commit", "-q", "-am", "docs(DEMO): obraz tu")
        result = self.sync()
        self.assertEqual(result["result"], "konflikt", result)
        run = Path(result["handoff"]).parent.name
        code, read = self.tool("read", "--run", run, "--path", art)
        self.assertEqual((read["kind"], read["ours"]), ("binary", {"present": True, "binary": True, "bytes": 6}), read)
        code, why = self.settle(run, "delete", art)
        self.assertEqual((code, why["result"]), (1, "refused"), why)
        code, done = self.settle(run, "theirs", art)
        self.assertEqual((code, done["kept"]), (0, "theirs"), done)
        self.assertEqual((self.worktree(run) / art).read_bytes(), b"\0theirs\n")

    def test_read_gives_a_settled_path_and_both_sides_and_refuses_keys(self):
        self.write("departments/DEMO/.env", "KEY=sekret\n")
        self.git("add", "-f", "departments/DEMO/.env")
        self.git("commit", "-q", "-m", "plik z kluczem w próbie")
        self.git("push", "-q", "origin", "master")
        self.run_git(self.other, "pull", "-q")
        run = self.stopped()
        board = "departments/DEMO/status.md"
        anchor = self.tool("show")[1]["files"][0]["hunks"][0]["anchor"]
        self.tool("resolve", "--run", run, "--path", board, "--anchor", anchor, "--mode", "union-rows-bydate")
        code, read = self.tool("read", "--run", run, "--path", board)
        self.assertEqual((code, read["in_conflict"], read["kind"]), (0, False, "settled"), read)
        self.assertIn("wiersz Boba", read["merged"]["text"])
        self.assertIn("wiersz Alicji", read["merged"]["text"])
        self.assertNotIn("wiersz Alicji", read["ours"]["text"])
        self.assertNotIn("wiersz Boba", read["theirs"]["text"])
        for path, words in (("departments/DEMO/.env", "holds keys"), (".git/config", "git's own folder"),
                            ("departments/DEMO/nie-ma.md", "neither side")):
            with self.subTest(path=path):
                code, why = self.tool("read", "--run", run, "--path", path)
                self.assertEqual((code, why["result"]), (1, "refused"), why)
                self.assertIn(words, why["why"])

    def test_check_gives_the_verifiers_whole_output_on_request(self):
        run = self.stopped()
        anchor = self.tool("show")[1]["files"][0]["hunks"][0]["anchor"]
        self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md", "--anchor", anchor,
                  "--mode", "union-rows-bydate")
        self.tool("finish", "--run", run)
        verifier = Path("tools/sync-git/task_ids.py")
        lines = [f"line {n}" for n in range(30)]
        (self.worktree(run) / verifier).parent.mkdir(parents=True, exist_ok=True)
        (self.worktree(run) / verifier).write_text(f"print({chr(10).join(lines)!r})\n", encoding="utf-8")
        short = next(v for v in self.tool("check", "--run", run)[1]["verifiers"] if v["tool"] == "task_ids.py")
        self.assertEqual((short["tail"][0], len(short["tail"]), "output" in short), ("line 18", 12, False), short)
        full = next(v for v in self.tool("check", "--run", run, "--full", "true")[1]["verifiers"]
                    if v["tool"] == "task_ids.py")
        self.assertEqual((full["output"], "tail" in full), (lines, False), full)


    def test_check_lints_each_settled_folder_locally_and_the_whole_repository_once(self):
        """Since 6.12.2026 the check runs the linter's two parts — the folder's own checks per folder, the checks over
        the whole repository once — instead of a full scoped run per folder. The review of that day: an ERROR the
        second part reports on a settled file still blocks, a linter that did not finish is never clean, and a worktree
        whose linter predates the parts gets the scoped run."""
        run = self.stopped()
        anchor = self.tool("show")[1]["files"][0]["hunks"][0]["anchor"]
        self.tool("resolve", "--run", run, "--path", "departments/DEMO/status.md", "--anchor", anchor,
                  "--mode", "union-rows-bydate")
        self.tool("finish", "--run", run)
        wt = self.worktree(run)
        linter = wt / "tools/context-lint/lint.py"
        linter.parent.mkdir(parents=True, exist_ok=True)
        mode = linter.with_name("mode.txt")
        calls = linter.with_name("calls.log")
        linter.write_text(
            "import sys, pathlib\n"
            "here = pathlib.Path(sys.argv[0]).parent\n"
            "words = sys.argv[1:]\n"
            "with open(here / 'calls.log', 'a') as f:\n"
            "    f.write(' '.join(words[2:]) + '\\n')\n"
            "mode = (here / 'mode.txt').read_text().strip() if (here / 'mode.txt').exists() else 'clean'\n"
            "if mode == 'old' and ('--local' in words or '--repo-checks' in words):\n"
            "    sys.stderr.write('lint.py: error: unrecognized arguments: --local\\n'); sys.exit(2)\n"
            "if mode == 'crash':\n"
            "    sys.stderr.write('Traceback (most recent call last):\\nKeyError: x\\n'); sys.exit(1)\n"
            "errors = []\n"
            "if mode == 'repo' and '--repo-checks' in words:\n"
            "    errors = ['ERROR\\tinterpreter-by-name\\tdepartments/DEMO/status.md\\tpython3 named',\n"
            "              'ERROR\\tsection-ref\\tdepartments/OTHER/x.md\\tlinks departments/DEMO/status.md',\n"
            "              'ERROR\\torphan\\ttools/context-graph/graph.yaml\\tgraph could not be built "
            "(departments/DEMO/status.md)',\n"
            "              'ERROR\\tdead-code-path\\ttools/x/run.py\\tline 3: `departments/DEMO/status.md` does not exist',\n"
            "              'ERROR\\tdecision-views\\tregistry/views.md\\tstale row for departments/DEMO/status.md',\n"
            "              'ERROR\\tdead-code-path\\ttools/x/run.py\\tline 4: `departments/OTHER/y.md` does not exist']\n"
            "if mode == 'long' and '--repo-checks' in words:\n"
            "    errors = ['ERROR\\tdead-code-path\\ttools/x/run.py\\t... and 40 more dead path(s) in this file ('\n"
            "              + ', '.join('`tools/' + 'x' * 30 + str(i) + '.md`' for i in range(40))\n"
            "              + ', `departments/DEMO/status.md`)']\n"
            "for e in errors: print(e)\n"
            "sys.stderr.write(f'\\n{len(errors)} findings: {len(errors)} ERROR, 0 WARN (1 entities scanned)\\n')\n"
            "sys.exit(1 if errors else 0)\n", encoding="utf-8")
        for verifier in ("task_ids.py", "counters.py"):
            (wt / "tools/sync-git" / verifier).parent.mkdir(parents=True, exist_ok=True)
            (wt / "tools/sync-git" / verifier).write_text("print('ok')\n", encoding="utf-8")

        def check(how: str) -> dict:
            mode.write_text(how, encoding="utf-8")
            calls.unlink(missing_ok=True)
            code, res = self.tool("check", "--run", run)
            self.assertEqual(code, 0, res)
            res["calls"] = calls.read_text(encoding="utf-8").splitlines()
            return res

        clean = check("clean")
        self.assertEqual(clean["result"], "ok", clean)
        self.assertEqual(clean["calls"], ["--local departments/DEMO", "--repo-checks"])
        repo = check("repo")
        self.assertEqual(repo["result"], "problems", repo)
        # A section reference reported on another folder's file is that folder's; a script whose path the resolution
        # broke (#27), the orphan check that could not run (#20) and an external check that names no subtree are kept,
        # as a scoped run of the folder kept them.
        self.assertEqual([e for item in repo["lint"] for e in item["errors"]],
                         ["ERROR\tinterpreter-by-name\tdepartments/DEMO/status.md\tpython3 named",
                          "ERROR\torphan\ttools/context-graph/graph.yaml\tgraph could not be built "
                          "(departments/DEMO/status.md)",
                          "ERROR\tdead-code-path\ttools/x/run.py\tline 3: `departments/DEMO/status.md` does not exist",
                          "ERROR\tdecision-views\tregistry/views.md\tstale row for departments/DEMO/status.md"])
        # A line longer than the cut that names the settled path past it still says which settled path it is about.
        long = check("long")
        self.assertEqual(long["result"], "problems", long)
        shown = [e for item in long["lint"] for e in item["errors"]]
        self.assertEqual(len(shown), 1, shown)
        self.assertTrue(shown[0].startswith("ERROR\tdead-code-path\ttools/x/run.py\t... and 40 more"), shown)
        self.assertTrue(shown[0].endswith(" ... contains departments/DEMO/status.md"), shown)
        crash = check("crash")
        self.assertEqual(crash["result"], "problems", crash)
        self.assertTrue(all(item["errors"] and "did not finish" in item["errors"][0] for item in crash["lint"]), crash)
        old = check("old")
        self.assertEqual(old["result"], "ok", old)
        self.assertEqual(old["calls"], ["--local departments/DEMO", "departments/DEMO"])
        # The names the filter narrows by are the real linter's: a renamed check would slip out of the narrowing.
        import ast
        tree = ast.parse((REPO / "tools/sync-episode/episode.py").read_text(encoding="utf-8"))
        narrowed = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                        and getattr(node.targets[0], "id", "") == "REPORTED_ON_THEIR_FILE")
        real = (REPO / "tools/context-lint/lint.py").read_text(encoding="utf-8")
        for name in sorted(narrowed):
            self.assertIn(f'"{name}"', real, name)



if __name__ == "__main__":
    unittest.main()
