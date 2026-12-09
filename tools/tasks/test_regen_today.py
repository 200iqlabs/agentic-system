"""Tests for the move of an entity — the one rule in tools/tasks/regen_today.py that says which
commit counts as work on an entity — run with `tools/py -m unittest tools/tasks/test_regen_today.py`.

Without the contract's `activity` key every commit touching the entity is a move, as it always
was. With it a commit is no move when `skip_merges` is true and the commit has more than one
parent, or when the scopes in the parentheses of its first line hold one of
`housekeeping_scopes`. The date of the last move is what the Quiet section of `/today`, the
heartbeat's `entity-close` signal and the date column of the scope indexes read.

The parser and the rule are checked as plain functions; the dates in throwaway git repositories
whose commits carry fixed dates (GIT_COMMITTER_DATE), so what git says is known.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import yaml

HERE = Path(__file__).resolve().parent
NEUTRAL_SCHEMA = HERE.parents[1] / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
sys.path.insert(0, str(HERE))
import regen  # noqa: E402
import regen_today  # noqa: E402
import task_header  # noqa: E402

ENTITY = "context/projects/ACME"
TODAY = date.today()


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


class CommitScopesTest(unittest.TestCase):
    """`commit_scopes(subject)` — the scopes in the parentheses of a commit's first line."""

    def test_the_scopes_of_a_subject(self):
        for subject, scopes in (
                ("feat(acme): x", ["acme"]),
                ("docs(acme,zamkniecie): x", ["acme", "zamkniecie"]),
                ("feat(acme)!: x", ["acme"]),
                ("feat!(acme): x", ["acme"]),
                ("fix( acme , sys ): x", ["acme", "sys"]),
        ):
            with self.subTest(subject=subject):
                self.assertEqual(regen_today.commit_scopes(subject), scopes)

    def test_a_subject_out_of_the_shape_has_no_scopes(self):
        for subject in ("Merge branch 'x'", "feat(acme) x", "feat: x", "(acme): x", " feat(acme): x", ""):
            with self.subTest(subject=subject):
                self.assertIsNone(regen_today.commit_scopes(subject))

    def test_only_the_first_line_is_read(self):
        self.assertEqual(regen_today.commit_scopes("feat(acme): x\n\nchore(sys): y\n"), ["acme"])
        self.assertEqual(regen_today.commit_scopes("feat(acme): x\r\nchore(sys): y"), ["acme"])
        self.assertIsNone(regen_today.commit_scopes("Tidy up\nchore(sys): y"))

    def test_an_empty_scope_is_no_scope(self):
        self.assertEqual(regen_today.commit_scopes("feat(): x"), [])
        self.assertEqual(regen_today.commit_scopes("feat(acme,,sys): x"), ["acme", "sys"])


class IsMoveTest(unittest.TestCase):
    """`is_move(parent_count, subject, activity)` — the rule of D2."""

    def test_without_the_key_every_commit_is_a_move(self):
        for parents, subject in ((2, "Merge branch 'x'"), (1, "chore(sys): x"), (0, "feat(acme,sys): x")):
            with self.subTest(subject=subject):
                self.assertTrue(regen_today.is_move(parents, subject, None))

    def test_a_key_with_nothing_in_it_leaves_every_commit_a_move(self):
        self.assertTrue(regen_today.is_move(2, "Merge branch 'x'", {}))
        self.assertTrue(regen_today.is_move(1, "chore(sys): x", {}))

    def test_a_merge_is_no_move_when_merges_are_skipped(self):
        self.assertFalse(regen_today.is_move(2, "Merge branch 'x'", {"skip_merges": True}))
        self.assertFalse(regen_today.is_move(3, "feat(acme): octopus", {"skip_merges": True}))
        self.assertTrue(regen_today.is_move(1, "feat(acme): x", {"skip_merges": True}))
        self.assertTrue(regen_today.is_move(0, "feat(acme): root", {"skip_merges": True}))
        self.assertTrue(regen_today.is_move(2, "Merge branch 'x'", {"skip_merges": False}))

    def test_a_housekeeping_scope_beside_the_entity_s_own_makes_it_no_move(self):
        self.assertFalse(regen_today.is_move(1, "feat(acme,sys): x", {"housekeeping_scopes": ["sys"]}))
        self.assertFalse(regen_today.is_move(1, "docs(ACME,zamkniecie): przebieg zamknięcia",
                                             {"housekeeping_scopes": ["zamkniecie"]}))
        self.assertFalse(regen_today.is_move(1, "chore(sys)!: x", {"housekeeping_scopes": ["sys"]}))

    def test_a_housekeeping_scope_only_in_the_body_leaves_it_a_move(self):
        self.assertTrue(regen_today.is_move(1, "feat(ACME): oferta wysłana\n\nchore(sys): y",
                                            {"housekeeping_scopes": ["sys"]}))

    def test_the_scopes_are_compared_exactly(self):
        rule = {"housekeeping_scopes": ["sys"]}
        self.assertTrue(regen_today.is_move(1, "feat(SYS): x", rule))
        self.assertTrue(regen_today.is_move(1, "feat(system): x", rule))
        self.assertTrue(regen_today.is_move(1, "Merge branch 'sys'", rule))


class ActivityShapeTest(unittest.TestCase):
    """The shape rule of the key in `task_header.contract_problems`."""

    def problems(self, value) -> list[str]:
        return task_header.contract_problems({"activity": value})

    def test_a_value_that_is_not_true_or_false_is_named(self):
        found = self.problems({"skip_merges": "tak"})
        self.assertEqual(len(found), 1, found)
        self.assertIn("`activity.skip_merges`", found[0])

    def test_the_instance_shape_and_either_key_alone_are_taken(self):
        for value in ({"skip_merges": True, "housekeeping_scopes": ["chore", "closing"]},
                      {"skip_merges": False}, {"housekeeping_scopes": ["sys", "zamkniecie"]},
                      {"housekeeping_scopes": []}, {"skip_merges": None, "housekeeping_scopes": None}, {}):
            with self.subTest(value=value):
                self.assertEqual(self.problems(value), [])

    def test_an_unknown_key_is_named(self):
        found = self.problems({"skip_merges": True, "skip_merge": True})
        self.assertEqual(len(found), 1, found)
        self.assertIn("`skip_merge`", found[0])

    def test_scopes_must_be_a_list_of_non_empty_texts(self):
        for value in ("sys", ["sys", ""], ["sys", " "], ["sys", 3], {"sys": True}):
            with self.subTest(value=value):
                found = self.problems({"housekeeping_scopes": value})
                self.assertEqual(len(found), 1, found)
                self.assertIn("`activity.housekeeping_scopes`", found[0])

    def test_a_value_that_is_no_mapping_is_named(self):
        for value in (True, ["sys"], "skip_merges"):
            with self.subTest(value=value):
                found = self.problems(value)
                self.assertEqual(len(found), 1, found)
                self.assertIn("`activity`", found[0])


class RepoCase(unittest.TestCase):
    """A throwaway repository with the neutral contract over one flat scope root."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.entity = self.root / ENTITY
        self.write("context/tasks/_index.md", "# Tasks\n")
        self.git("init", "-q", "-b", "master")
        self.counter = 0

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def env(self, day: date | None) -> dict:
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "t",
               "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        if day:
            env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = f"{day.isoformat()}T12:00:00+00:00"
        return env

    def git(self, *args, day: date | None = None) -> str:
        done = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True,
                              encoding="utf-8", env=self.env(day))
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def commit(self, day: date, subject: str, file: str = "notes.md", body: str | None = None) -> None:
        """One commit on `day` changing one file of the entity."""
        self.counter += 1
        self.write(f"{ENTITY}/{file}", f"change {self.counter}\n")
        self.git("add", "-A", "--", ENTITY)
        extra = ["-m", body] if body else []
        self.git("commit", "-q", "--no-verify", "-m", subject, *extra, day=day)

    def configure(self, activity=None, with_key: bool = True, bind: bool = True, **keys) -> None:
        """The neutral contract over one flat scope root, with `activity` when `with_key`, the
        other `keys` set at the top level, and a `drop_report_labels` list removed; written, and
        bound by regen.configure unless `bind` is false."""
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema["entity_roots"] = ["context/projects"]
        schema["departments"] = {"roots": []}
        schema.pop("template_example_entity", None)
        schema["id_prefix"] = "TST"
        if with_key:
            schema["activity"] = activity
        for label in keys.pop("drop_report_labels", ()):
            schema["report_labels"].pop(label, None)
        schema.update(keys)
        self.schema_path = self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        if bind:
            regen.configure(self.root, self.schema_path)

    def merge_history(self) -> None:
        """The entity made 60 days ago; one side changed it 40 days ago, the other 45 days ago,
        and today's merge joins both — a merge `git log -- <entity>` shows, since it differs
        from either parent in the entity."""
        self.commit(ago(60), "feat(ACME): start", "status.md")
        self.git("checkout", "-q", "-b", "side")
        self.commit(ago(40), "feat(ACME): side work", "side.md")
        self.git("checkout", "-q", "master")
        self.commit(ago(45), "feat(ACME): main work", "main.md")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'side'", "side", day=TODAY)


class LastMoveTest(RepoCase):
    """`last_commit_date` — the date of the last move, the one measure of Quiet."""

    def test_without_the_key_a_merge_is_the_last_move(self):
        self.merge_history()
        for activity, with_key in ((None, False), ({}, True), ({"housekeeping_scopes": ["sys"]}, True)):
            with self.subTest(activity=activity, with_key=with_key):
                self.configure(activity, with_key=with_key)
                self.assertEqual(regen_today.last_commit_date(self.entity), TODAY)
                self.assertEqual(regen_today.entity_moves(self.entity, 1),
                                 [(TODAY, "Merge branch 'side'")])

    def test_a_skipped_merge_leaves_the_entity_quiet_since_its_last_ordinary_commit(self):
        self.merge_history()
        self.configure({"skip_merges": True})
        self.assertEqual(regen_today.last_commit_date(self.entity), ago(40))
        self.assertIn(("ACME", 40), regen_today.silent_entities(TODAY, 30))

    def test_a_commit_of_the_close_pass_is_no_move(self):
        self.commit(ago(20), "feat(ACME): oferta")
        self.commit(TODAY, "docs(ACME,zamkniecie): przebieg zamknięcia")
        self.configure({"housekeeping_scopes": ["zamkniecie"]})
        self.assertEqual(regen_today.last_commit_date(self.entity), ago(20))

    def test_a_housekeeping_scope_beside_the_entity_s_own_is_no_move(self):
        self.commit(ago(20), "feat(ACME): oferta")
        self.commit(TODAY, "feat(ACME,sys): nowe narzędzie")
        self.configure({"housekeeping_scopes": ["sys"]})
        self.assertEqual(regen_today.last_commit_date(self.entity), ago(20))

    def test_a_housekeeping_scope_in_the_body_only_leaves_the_commit_a_move(self):
        self.commit(ago(20), "feat(ACME): oferta")
        self.commit(TODAY, "feat(ACME): oferta wysłana", body="chore(sys): y")
        self.configure({"housekeeping_scopes": ["sys"]})
        self.assertEqual(regen_today.last_commit_date(self.entity), TODAY)

    def test_a_body_line_right_under_the_subject_leaves_the_commit_a_move(self):
        # No blank line between them: git's subject (%s) is then the two lines joined, and only
        # its start is read — the scopes of the first line.
        self.commit(ago(20), "feat(ACME): oferta")
        self.commit(TODAY, "feat(ACME): oferta wysłana\nchore(sys): y")
        self.configure({"housekeeping_scopes": ["sys"]})
        self.assertEqual(regen_today.last_commit_date(self.entity), TODAY)
        self.assertEqual(regen_today.entity_moves(self.entity, 1)[0][1], "feat(ACME): oferta wysłana chore(sys): y")

    def test_an_entity_with_no_move_takes_its_oldest_commit_and_stays_quiet(self):
        self.commit(ago(50), "chore(sys): a", "status.md")
        self.commit(ago(10), "docs(ACME,sys): b")
        self.commit(TODAY, "chore(sys): c")
        self.configure({"skip_merges": True, "housekeeping_scopes": ["sys"]})
        self.assertEqual(regen_today.entity_moves(self.entity, 5), [])
        self.assertEqual(regen_today.last_commit_date(self.entity), ago(50))
        self.assertIn(("ACME", 50), regen_today.silent_entities(TODAY, 30))

    def test_an_entity_no_commit_touched_has_no_date(self):
        self.commit(ago(5), "feat(ACME): x")           # some history, none of it the new entity's
        self.write("context/projects/NEW/status.md", "# New\n")
        new = self.root / "context/projects/NEW"
        for activity, with_key in ((None, False), ({"skip_merges": True, "housekeeping_scopes": ["sys"]}, True)):
            with self.subTest(with_key=with_key):
                self.configure(activity, with_key=with_key)
                self.assertIsNone(regen_today.last_commit_date(new))
                self.assertEqual(regen_today.entity_moves(new, 3), [])
                self.assertNotIn("NEW", dict(regen_today.entity_ages(TODAY)))


class EntityMovesTest(RepoCase):
    """`entity_moves(path, limit)` — the last moves, newest first."""

    def setUp(self):
        super().setUp()
        for days, subject in ((70, "feat(ACME): 1"), (65, "chore(sys): h1"), (60, "feat(ACME): 2"),
                              (50, "feat(ACME): 3"), (40, "feat(ACME): 4"), (30, "feat(ACME): 5"),
                              (20, "feat(ACME): 6"), (15, "docs(ACME,sys): h2"), (10, "feat(ACME): 7"),
                              (5, "chore(sys): h3")):
            self.commit(ago(days), subject)

    def test_five_of_seven_moves_newest_first(self):
        self.configure({"housekeeping_scopes": ["sys"]})
        self.assertEqual(regen_today.entity_moves(self.entity, 5),
                         [(ago(10), "feat(ACME): 7"), (ago(20), "feat(ACME): 6"), (ago(30), "feat(ACME): 5"),
                          (ago(40), "feat(ACME): 4"), (ago(50), "feat(ACME): 3")])
        self.assertEqual(len(regen_today.entity_moves(self.entity, 10)), 7)
        self.assertEqual(regen_today.last_commit_date(self.entity), ago(10))

    def test_without_the_key_the_last_commits_are_the_moves(self):
        self.configure(with_key=False)
        self.assertEqual([day for day, _ in regen_today.entity_moves(self.entity, 5)],
                         [ago(5), ago(10), ago(15), ago(20), ago(30)])
        self.assertEqual(regen_today.last_commit_date(self.entity), ago(5))

    def test_a_limit_below_one_gives_nothing(self):
        self.configure({"housekeeping_scopes": ["sys"]})
        self.assertEqual(regen_today.entity_moves(self.entity, 0), [])


class FakeLog:
    """A `git log` process standing in for the real one: its output is the given lines and ends,
    while the process itself has not exited yet — poll() says None until it is killed (code 1)
    or waited for (code 0). With `wait_times_out`, a wait with a timeout on a process nobody
    killed runs out of time instead."""

    def __init__(self, lines: tuple[str, ...], wait_times_out: bool = False):
        self.stdout = io.StringIO("".join(lines))
        self.returncode = None
        self.killed = False
        self.wait_times_out = wait_times_out

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = 1

    def wait(self, timeout=None):
        if self.returncode is None:
            if self.wait_times_out and timeout is not None:
                raise subprocess.TimeoutExpired("git log", timeout)
            self.returncode = 0
        return self.returncode


class MovesStreamTest(RepoCase):
    """`_moves` with the `activity` key reads git's history as a stream: git is stopped only when
    the limit is reached, and waited for when its output ends first."""

    LINES = ("2026-09-10\tfeat(ACME): b\n", "2026-09-05\tchore(sys): h\n", "2026-09-01\tfeat(ACME): a\n")

    def setUp(self):
        super().setUp()
        self.configure({"housekeeping_scopes": ["sys"]})

    def moves(self, fake: FakeLog, limit: int):
        with mock.patch.object(regen_today.subprocess, "Popen", return_value=fake):
            return regen_today._moves(self.entity, limit, ())

    def test_a_history_shorter_than_the_limit_keeps_its_moves_when_git_exits_after_its_output(self):
        fake = FakeLog(self.LINES)
        found = self.moves(fake, 5)
        self.assertEqual(found, ([(date(2026, 9, 10), "feat(ACME): b"), (date(2026, 9, 1), "feat(ACME): a")],
                                 date(2026, 9, 1)))
        self.assertFalse(fake.killed, "git was killed after its output had ended")

    def test_git_is_stopped_once_the_limit_is_reached(self):
        fake = FakeLog(self.LINES)
        self.assertEqual(self.moves(fake, 1), ([(date(2026, 9, 10), "feat(ACME): b")], None))
        self.assertTrue(fake.killed)

    def test_git_that_does_not_exit_after_its_output_counts_as_a_history_it_cannot_give(self):
        fake = FakeLog(self.LINES, wait_times_out=True)
        self.assertEqual(self.moves(fake, 5), ([], None))
        self.assertTrue(fake.killed)



# --- the report as a whole: optional sections, board rows, `--skip-staged`, `--json` -----

DAY = "2026-09-15"
BOARD_HEAD = "# Status\n\n| State | Topic | Waiting on | Note |\n|---|---|---|---|\n"
BOARD_TAIL = "\n## Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n"
EXTERNAL_LABELS = ("external_heading", "external_empty", "external_line")


def task_text(task_id: str, title: str = "A task", **fields) -> str:
    values = {"id": task_id, "title": f'"{title}"', "owner": "alice", "status": "open",
              "priority": "normal", "created": "2026-09-01", **fields}
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in values.items()) + "---\n\nBody.\n"


class ReportCase(RepoCase):
    """The report run in this process (`regen_today.main()`), over a throwaway repository with
    the entity ACME, its board and its tasks."""

    def setUp(self):
        super().setUp()
        self.board()

    def board(self, *rows: str) -> None:
        self.write(f"{ENTITY}/status.md", BOARD_HEAD + "".join(f"{row}\n" for row in rows) + BOARD_TAIL)

    def add(self, name: str, task_id: str, title: str = "A task", **fields) -> None:
        self.write(f"{ENTITY}/tasks/{name}.md", task_text(task_id, title, **fields))

    def run_report(self, *args: str, contract: dict | None = None) -> tuple[int, str, str]:
        """(exit code, stdout, stderr) of the report for alice on DAY, the contract configured
        first with `contract` as RepoCase.configure's keywords."""
        self.configure(with_key=False, bind=False, **(contract or {}))
        out, err = io.StringIO(), io.StringIO()
        argv = ["regen_today.py", "--root", str(self.root), "--schema", str(self.schema_path),
                "--owner", "alice", "--date", DAY, *args]
        with mock.patch.object(sys, "argv", argv), redirect_stdout(out), redirect_stderr(err):
            try:
                code = regen_today.main()
            except SystemExit as exc:  # a usage error of argparse
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def report(self, *args: str, **contract) -> str:
        code, out, err = self.run_report(*args, contract=contract)
        self.assertEqual(code, 0, err)
        return out

    def section(self, text: str, heading_key: str, **fmt) -> list[str] | None:
        """The non-empty lines under the heading the report label names; None when the report
        has no such heading."""
        heading = "## " + regen.SCHEMA["report_labels"][heading_key].format(**fmt)
        lines = text.splitlines()
        if heading not in lines:
            return None
        out = []
        for line in lines[lines.index(heading) + 1:]:
            if line.startswith("## ") or line.startswith("> "):
                break
            if line.strip():
                out.append(line)
        return out


class OptionalReportSectionsTest(ReportCase):
    """`external_*` all or none, `blocked_task_line` optional (D6)."""

    def setUp(self):
        super().setUp()
        self.add("waiting", "TST-2", "Waiting on the client", status="blocked", blocked_by="the client")

    def test_a_contract_with_the_labels_reports_as_before(self):
        text = self.report()
        self.assertEqual(self.section(text, "external_heading"), [regen.SCHEMA["report_labels"]["external_empty"]])
        blocked = self.section(text, "blocked_heading")
        self.assertEqual(len(blocked), 1, blocked)
        self.assertIn("`TST-2`", blocked[0])

    def test_without_the_three_external_labels_there_is_no_section_from_outside(self):
        self.add("changed", "TST-3", "Changed from outside")
        text = self.report(drop_report_labels=EXTERNAL_LABELS)
        self.assertNotIn("Touched from outside", text)
        self.assertNotIn("Nothing changed from outside", text)
        self.assertIsNotNone(self.section(text, "blocked_heading"))
        self.assertIsNotNone(self.section(text, "silence_heading", days=30))

    def test_only_the_external_heading_stops_with_code_2_naming_the_missing_label(self):
        code, out, err = self.run_report(contract={"drop_report_labels": ("external_empty", "external_line")})
        self.assertEqual(code, 2, err)
        self.assertEqual(out, "")
        self.assertIn("external_empty", err)

    def test_without_the_blocked_task_line_a_blocked_task_with_no_red_row_is_not_listed(self):
        text = self.report(drop_report_labels=("blocked_task_line",))
        self.assertEqual(self.section(text, "blocked_heading"),
                         [regen.SCHEMA["report_labels"]["blocked_empty"]])
        self.assertNotIn("TST-2", text)

    def test_without_the_blocked_task_line_the_red_rows_are_still_read(self):
        self.board("| 🔴 | Signed offer | ACME Corp | — |")
        text = self.report(drop_report_labels=("blocked_task_line",))
        blocked = self.section(text, "blocked_heading")
        self.assertEqual(len(blocked), 1, blocked)
        self.assertIn("Signed offer", blocked[0])
        self.assertIn("ACME Corp", blocked[0])


class BoardColumnsTest(ReportCase):
    """`status_columns` and `status_cell_max_chars` (D6): the 🔴 rows of the blocked section read
    by board_rows.blocked_row; without the key, by the report's own rule, as before."""

    COLUMNS = {"state": 1, "topic": 0, "waiting_on": 4}

    def blocked(self, **contract) -> list[str]:
        return self.section(self.report(**contract), "blocked_heading")

    def test_the_topic_and_the_party_come_from_the_cells_the_contract_names(self):
        self.board("| Signed offer | 🔴 | note | x | ACME Corp |")
        self.assertEqual(self.blocked(status_columns=self.COLUMNS),
                         ["- **ACME** · Signed offer — waiting on: ACME Corp"])

    def test_the_mark_in_the_topic_cell_only_is_no_blocker(self):
        self.board("| 🔴 Signed offer | 🟢 | note | x | ACME Corp |")
        self.assertEqual(self.blocked(status_columns=self.COLUMNS),
                         [regen.SCHEMA["report_labels"]["blocked_empty"]])

    def test_the_cells_are_cut_at_a_word_within_the_limit(self):
        self.board("| 🔴 | Czekamy na odpowiedź | Konstantynopolitańczyk | — |")
        self.assertEqual(
            self.blocked(status_columns={"state": 0, "topic": 1, "waiting_on": 2}, status_cell_max_chars=10),
            ["- **ACME** · Czekamy… — waiting on: Konstanty…"])

    def test_an_escaped_pipe_is_one_cell(self):
        self.board("| 🔴 | Offer a \\| b | ACME Corp | — |")
        self.assertEqual(self.blocked(status_columns={"state": 0, "topic": 1, "waiting_on": 2}),
                         ["- **ACME** · Offer a \\| b — waiting on: ACME Corp"])

    def test_without_the_key_a_mark_anywhere_is_a_blocker_read_from_cells_1_and_2(self):
        self.board("| 🟢 | Signed offer | 🔴 ACME Corp | — |")
        self.assertEqual(self.blocked(), ["- **ACME** · Signed offer — waiting on: 🔴 ACME Corp"])

    def test_the_rows_carry_their_board_for_the_public_read(self):
        self.board("| 🔴 | Signed offer | — | — |")
        self.configure(with_key=False)
        self.assertEqual(regen_today.board_blocks(),
                         [{"status_file": self.entity / "status.md", "entity": "ACME",
                           "topic": "Signed offer", "waiting_on": None}])
        self.assertEqual(regen_today.blocked_rows(), [("ACME", "Signed offer — waiting on: party not named")])

    def test_a_cut_without_the_columns_is_a_contract_error(self):
        code, out, err = self.run_report(contract={"status_cell_max_chars": 10})
        self.assertEqual(code, 2, err)
        self.assertEqual(out, "")
        self.assertIn("status_cell_max_chars", err)


class SkipStagedTest(ReportCase):
    """`--skip-staged` (D6): a task with a stage leaves the task sections; the boards, Quiet and
    the heartbeat's count keep everything."""

    STAGES = {"stages": ["run", "review"]}

    def setUp(self):
        super().setUp()
        self.add("due", "TST-1", "Staged and due today", stage="run", due=DAY)
        self.add("plain", "TST-2", "Plain and due today", due=DAY)

    def ids(self, text: str, heading_key: str) -> list[str]:
        """The task ids under one heading, sorted — which tasks, not the report's order."""
        return sorted(re.findall(r"`(TST-\d+)`", "\n".join(self.section(text, heading_key) or [])))

    def test_a_staged_task_due_today_leaves_the_section_only_with_the_option(self):
        self.assertEqual(self.ids(self.report(**self.STAGES), "today_heading"), ["TST-1", "TST-2"])
        self.assertEqual(self.ids(self.report("--skip-staged", **self.STAGES), "today_heading"), ["TST-2"])

    def test_staged_tasks_leave_overdue_and_in_play_too(self):
        self.add("late", "TST-3", "Staged and late", stage="review", due="2026-09-01")
        self.add("going", "TST-4", "Staged and going", stage="run", start="2026-09-10")
        self.add("late-plain", "TST-5", "Plain and late", due="2026-09-01")
        self.add("going-plain", "TST-6", "Plain and going", start="2026-09-10")
        text = self.report(**self.STAGES)
        self.assertEqual(self.ids(text, "overdue_heading"), ["TST-3", "TST-5"])
        self.assertEqual(self.ids(text, "inplay_heading"), ["TST-4", "TST-6"])
        text = self.report("--skip-staged", **self.STAGES)
        self.assertEqual(self.ids(text, "overdue_heading"), ["TST-5"])
        self.assertEqual(self.ids(text, "inplay_heading"), ["TST-6"])

    def test_a_staged_blocked_task_leaves_the_blocked_tasks_with_the_option(self):
        self.add("held", "TST-7", "Staged and held", status="blocked", blocked_by="the client", stage="run")
        self.add("held-plain", "TST-8", "Plain and held", status="blocked", blocked_by="the client")
        self.assertEqual(self.ids(self.report(**self.STAGES), "blocked_heading"), ["TST-7", "TST-8"])
        self.assertEqual(self.ids(self.report("--skip-staged", **self.STAGES), "blocked_heading"), ["TST-8"])

    def test_the_red_rows_of_the_boards_stay(self):
        self.board("| 🔴 | Signed offer | ACME Corp | — |")
        with_option = self.section(self.report("--skip-staged", **self.STAGES), "blocked_heading")
        self.assertEqual(with_option, self.section(self.report(**self.STAGES), "blocked_heading"))
        self.assertIn("- **ACME** · Signed offer — waiting on: ACME Corp", with_option)

    def test_without_the_option_nothing_leaves_and_the_heartbeat_counts_every_task(self):
        self.add("late", "TST-3", "Staged and late", stage="review", due="2026-09-01")
        self.configure(with_key=False, **self.STAGES)
        tasks = regen.collect_tasks()
        # The heartbeat's overdue signal: partition(owned(...)), with no option to pass.
        overdue = regen_today.partition(regen_today.owned(tasks, "alice"), date.fromisoformat(DAY))[0]
        self.assertEqual([t["id"] for t in overdue], ["TST-3"])


# --- the public read of the report: `--json` (D7) ------------------------------------------

# The keys of the read, pinned: a key added here is a new field (the version stays), a key
# taken away or changing its meaning raises `version` (tools/tasks/README.md).
REPORT_JSON_KEYS = {"version", "date", "owner", "threshold", "sections", "tasks", "boards", "quiet",
                    "entities", "rejected"}
SECTION_KEYS = {"overdue", "due_today", "in_play", "blocked_tasks", "external"}
BOARD_KEYS = {"status_file", "entity", "topic", "waiting_on"}
QUIET_KEYS = {"entity", "path", "days"}
ENTITY_KEYS = {"entity", "path", "last_activity", "moves"}
MOVE_KEYS = {"date", "subject"}
# The section of the text report each section of the read stands for.
SECTION_HEADINGS = {"overdue": "overdue_heading", "due_today": "today_heading",
                    "in_play": "inplay_heading", "blocked_tasks": "blocked_heading",
                    "external": "external_heading"}


class JsonReportTest(ReportCase):
    """`regen_today.py --json`: the report for readers outside the foundation, with a version."""

    def setUp(self):
        super().setUp()
        self.add("late", "TST-1", "Late", due="2026-09-01")
        self.add("due", "TST-2", "Due today", due=DAY)
        self.add("going", "TST-3", "Going", start="2026-09-10")
        self.add("held", "TST-4", "Held", status="blocked", blocked_by="the client")
        self.add("bobs", "TST-5", "Bob's", owner="bob", due=DAY)
        self.board("| 🔴 | Signed offer | ACME Corp | — |", "| 🔴 | Quiet wait | — | — |")

    def read(self, *args: str, **contract) -> dict:
        code, out, err = self.run_report("--json", *args, contract=contract)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def usage_error(self, *args: str) -> str:
        code, out, err = self.run_report(*args)
        self.assertEqual((code, out), (2, ""), err)
        return err

    def history(self, *days_and_subjects) -> None:
        for day, subject in days_and_subjects:
            self.commit(date.fromisoformat(day), subject)

    def test_the_keys_are_the_pinned_ones(self):
        from test_index_query import TASK_KEYS
        self.history(("2026-09-01", "feat(ACME): one"))
        blob = self.read("--moves", "2")
        self.assertEqual(set(blob), REPORT_JSON_KEYS)
        self.assertEqual((blob["version"], blob["date"], blob["owner"], blob["threshold"]),
                         (1, DAY, "alice", 30))
        self.assertEqual(set(blob["sections"]), SECTION_KEYS)
        for record in blob["tasks"].values():
            self.assertEqual(set(record), TASK_KEYS)
        for key, rows in (("boards", BOARD_KEYS), ("entities", ENTITY_KEYS)):
            self.assertTrue(blob[key], key)
            for row in blob[key]:
                self.assertEqual(set(row), rows, key)
        for entity in blob["entities"]:
            for move in entity["moves"]:
                self.assertEqual(set(move), MOVE_KEYS)
        self.assertEqual(blob["rejected"], [])

    def test_the_text_and_the_read_hold_the_same_ids_in_every_section(self):
        text = self.report()
        blob = self.read()
        for key, heading in SECTION_HEADINGS.items():
            with self.subTest(section=key):
                in_text = sorted(re.findall(r"`(TST-\d+)`", "\n".join(self.section(text, heading) or [])))
                self.assertEqual(sorted(blob["sections"][key]), in_text)
        self.assertEqual(blob["sections"]["overdue"], ["TST-1"])
        self.assertEqual(blob["sections"]["due_today"], ["TST-2"])
        self.assertEqual(blob["sections"]["in_play"], ["TST-3"])
        self.assertEqual(blob["sections"]["blocked_tasks"], ["TST-4"])
        listed = {i for ids in blob["sections"].values() if ids for i in ids}
        self.assertEqual(set(blob["tasks"]), listed)
        self.assertNotIn("TST-5", blob["tasks"])

    def test_the_record_of_a_task_is_the_registry_read_s(self):
        import index_query
        blob = self.read()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = index_query.main(["--root", str(self.root), "--schema", str(self.schema_path),
                                     "--json", "--date", DAY, "--status", "all"])
        self.assertEqual(code, 0)
        registry = {t["id"]: t for t in json.loads(out.getvalue())["tasks"]}
        for task_id, record in blob["tasks"].items():
            with self.subTest(task=task_id):
                self.assertEqual(record, registry[task_id])

    def test_moves_gives_at_most_n_moves_per_entity_newest_first(self):
        self.history(*((f"2026-08-0{n}", f"feat(ACME): move {n}") for n in range(1, 8)))
        entity = {e["path"]: e for e in self.read("--moves", "5")["entities"]}[ENTITY]
        self.assertEqual(entity["entity"], "ACME")
        self.assertEqual(entity["last_activity"], "2026-08-07")
        self.assertEqual([m["date"] for m in entity["moves"]],
                         ["2026-08-07", "2026-08-06", "2026-08-05", "2026-08-04", "2026-08-03"])
        self.assertEqual(entity["moves"][0]["subject"], "feat(ACME): move 7")
        self.assertEqual({e["path"]: e for e in self.read()["entities"]}[ENTITY]["moves"], [])

    def test_quiet_counts_from_the_repository_against_the_threshold(self):
        self.history(("2026-08-06", "feat(ACME): forty days before the report"))
        self.write("context/projects/NEW/status.md", "# New\n")
        blob = self.read()
        self.assertEqual(blob["quiet"], [{"entity": "ACME", "path": ENTITY, "days": 40}])
        entities = {e["path"]: e for e in blob["entities"]}
        self.assertEqual(entities["context/projects/NEW"],
                         {"entity": "NEW", "path": "context/projects/NEW", "last_activity": None, "moves": []})
        later = self.read("--silence-days", "50")
        self.assertEqual((later["threshold"], later["quiet"]), (50, []))

    def test_without_the_external_labels_and_nothing_late_external_is_null_and_overdue_empty(self):
        (self.root / ENTITY / "tasks" / "late.md").unlink()
        sections = self.read(drop_report_labels=EXTERNAL_LABELS)["sections"]
        self.assertIsNone(sections["external"])
        self.assertEqual(sections["overdue"], [])

    def test_without_the_blocked_task_line_blocked_tasks_is_null(self):
        blob = self.read(drop_report_labels=("blocked_task_line",))
        self.assertIsNone(blob["sections"]["blocked_tasks"])
        self.assertNotIn("TST-4", blob["tasks"])
        self.assertEqual(len(blob["boards"]), 2)

    def test_the_fields_of_the_dashboard_are_in_the_read(self):
        # Sections, boards with the path of their status.md, Quiet, the last moves of an
        # entity, the rejected files (D7, the readers' matrix).
        self.history(("2026-08-06", "feat(ACME): one"))
        self.add("bad", "TST-9", "Bad date", created="2026-02-30")
        blob = self.read("--moves", "3")
        self.assertEqual(blob["boards"], [
            {"status_file": f"{ENTITY}/status.md", "entity": "ACME", "topic": "Signed offer",
             "waiting_on": "ACME Corp"},
            {"status_file": f"{ENTITY}/status.md", "entity": "ACME", "topic": "Quiet wait",
             "waiting_on": None}])
        self.assertEqual(blob["quiet"][0]["entity"], "ACME")
        self.assertEqual({e["path"]: e for e in blob["entities"]}[ENTITY]["moves"],
                         [{"date": "2026-08-06", "subject": "feat(ACME): one"}])
        self.assertEqual([r["path"] for r in blob["rejected"]], [f"{ENTITY}/tasks/bad.md"])

    def test_skip_staged_leaves_the_staged_tasks_out_of_the_task_sections(self):
        self.add("staged", "TST-6", "Staged", stage="run", due=DAY)
        self.add("staged-held", "TST-7", "Staged and held", stage="run", status="blocked", blocked_by="x")
        both = self.read(stages=["run"])
        self.assertIn("TST-6", both["sections"]["due_today"])
        self.assertIn("TST-7", both["sections"]["blocked_tasks"])
        blob = self.read("--skip-staged", stages=["run"])
        self.assertEqual(blob["sections"]["due_today"], ["TST-2"])
        self.assertEqual(blob["sections"]["blocked_tasks"], ["TST-4"])
        self.assertNotIn("TST-6", blob["tasks"])
        self.assertEqual(blob["boards"], both["boards"])

    def test_json_with_write_heartbeat_or_checks_is_a_usage_error_and_writes_nothing(self):
        for extra in (["--write"], ["--checks", "checks.py"]):
            with self.subTest(extra=extra):
                err = self.usage_error("--json", *extra)
                self.assertIn(f"--json cannot be combined with {extra[0]}", err)
                self.assertFalse((self.root / "tools" / "tasks" / ".state").exists())

    def test_a_date_that_is_no_date_is_a_usage_error(self):
        self.assertIn("is not a date", self.usage_error("--json", "--date", "2026-13-40"))
        self.assertIn("is not a date", self.usage_error("--date", "2026-13-40"))

    def test_moves_without_json_or_below_zero_is_a_usage_error(self):
        self.assertIn("--moves needs --json", self.usage_error("--moves", "3"))
        self.assertIn("--moves", self.usage_error("--json", "--moves", "-1"))

    def test_a_contract_error_gives_code_2_and_nothing_on_standard_output(self):
        code, out, err = self.run_report("--json", contract={"status_cell_max_chars": 10})
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("status_cell_max_chars", err)

    def cli(self, *args: str, **contract) -> subprocess.CompletedProcess:
        """The report run as a process, so the exit code is the one a shell sees."""
        self.configure(with_key=False, bind=False, **contract)
        return subprocess.run(
            [sys.executable, str(HERE / "regen_today.py"), "--root", str(self.root),
             "--schema", str(self.schema_path), "--owner", "alice", "--date", DAY, *args],
            capture_output=True, text=True, encoding="utf-8", cwd=self.root)

    def test_a_contract_refused_in_plain_words_gives_code_2_under_json_and_1_without(self):
        # A missing report label: configure() refuses it with a SystemExit carrying the reason.
        reason = "missing report label(s) in the task contract: title"
        read = self.cli("--json", drop_report_labels=("title",))
        self.assertEqual((read.returncode, read.stdout), (2, ""), read.stderr)
        self.assertIn(reason, read.stderr)
        self.assertNotIn("Traceback", read.stderr)
        text = self.cli(drop_report_labels=("title",))
        self.assertEqual(text.returncode, 1, text.stderr)
        self.assertIn(reason, text.stderr)

    def test_the_text_report_is_unchanged_by_the_options_of_the_read(self):
        text = self.report()
        self.assertIn("`TST-4`", "\n".join(self.section(text, "blocked_heading")))
        self.assertNotIn('"version"', text)


if __name__ == "__main__":
    unittest.main()
