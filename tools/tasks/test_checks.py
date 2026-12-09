"""Tests for the six registry checks — run with
`tools/py -m unittest tools/tasks/test_checks.py`.

Each test builds a throwaway repository with one project entity, commits it, and then
changes what the case needs: a task file left uncommitted, an open decision, a duty register
whose entry names a task, a recurring series in the archive, a task whose start passed, a 🔴
row of a status board waiting on one of our own people. What
is checked is what a person is
shown — which findings come out, whose they are, and that the heartbeat's form and the
daily report count from the same computation.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[1] / "tools" / "tasks"
# The neutral task contract the tests were written for: the neutral copy in tools/_neutral/ keeps it,
# and the contract beside this file is this repository's own, which the tools read by default.
NEUTRAL_SCHEMA = HERE.parents[1] / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
TODAY = date(2026, 10, 2)

# The settings' words, fixed here so that the tests do not read this repository's wording.
LABELS = {'check_outside': 'uncommitted outside change',
          'check_decision': 'decision without a task',
          'check_duty': 'duty without a live task',
          'check_recurring': 'recurring task without a successor',
          'check_unpicked': 'task nobody picked up',
          'check_waiting': 'red row waiting on one of us',
          'detail_outside': 'uncommitted for {days} d',
          'detail_decision': 'open since {date}, no live task links to it',
          'detail_decision_undated': 'open, no live task links to it',
          'detail_duty_none': 'the entry names no task',
          'detail_duty_unknown': 'task {task} exists neither in the registry nor in the archive',
          'detail_duty_dead_archived': 'the series of {task} has no live occurrence — the last, {last}, '
                                       'is archived with no successor',
          'detail_duty_dead_closed': 'the series of {task} has no live occurrence — the last, {last}, '
                                     'is closed without `repeat`',
          'detail_duty_broken': 'the duty register does not read — {reason}',
          'detail_recurring_owed': 'the series stopped here — its successor was never created',
          'detail_recurring_error': 'the series stopped here — {reason}',
          'detail_unpicked': 'start {start} passed {days} d ago, still `todo`',
          'detail_waiting': 'the 🔴 row waits on {who} — a task of theirs, not a blocker from outside',
          'detail_waiting_task': 'the task waits on {who}, owned by {owner} — pass it to them or name their task',
          'detail_header_broken': 'the header does not read — {reason}',
          'line': '- {check} · `{subject}` {title} — {owner}, {detail} ({path})',
          'report_line': '- {check} · `{subject}` [{title}]({href}) — {owner}, {detail}',
          'summary': 'Registry findings: {n} — {counts}',
          'summary_part': '{check} {n}',
          'none': 'No registry findings.',
          'report_heading': 'Registry findings',
          'report_empty': '_No findings for this person._',
          'report_others': "_Other people's findings: {n} ({who}) — `--owner all` lists them._"}

# Runs the real checks script with the throwaway repository's settings — what the daily
# report is pointed at with --checks.
WRAPPER = '''
import subprocess, sys
sys.exit(subprocess.call([sys.executable, {script!r}, *sys.argv[1:], "--config", {config!r}]))
'''


def git(root: Path, *args: str) -> None:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")
    if done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {done.stderr}")


def task(id_, title, owner="alice", status="todo", **fields) -> str:
    lines = ["---", f"id: {id_}", f'title: "{title}"', f"owner: {owner}", f"status: {status}",
             "priority: normal", f"created: {fields.pop('created', '2026-09-01')}"]
    for key, value in fields.items():
        lines.append(f"{key}: {value}")
    return "\n".join(lines) + "\n---\n\nBody.\n"


class ChecksFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema["entity_roots"] = ["context/projects"]
        schema["departments"] = {"roots": []}
        schema.pop("template_example_entity", None)
        schema["id_prefix"] = "TST"
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.config = {"lint_config": "tools/lint.yaml", "decision_registers": [], "labels": dict(LABELS)}
        self.save_config()
        self.write("context/tasks/_index.md", "# Tasks\n")
        self.write("context/projects/ALPHA/status.md", "# Status\n")
        self.write("context/projects/ALPHA/tasks/base.md", task("TST-1", "Base", status="open",
                                                                 start="2026-09-01"))
        git(self.root, "init", "-q")
        git(self.root, "config", "user.email", "test@example.com")
        git(self.root, "config", "user.name", "Test")
        self.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def age(self, rel: str, days: int) -> None:
        stamp = time.time() - days * 86400
        os.utime(self.root / rel, (stamp, stamp))

    def commit(self) -> None:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "state", "--allow-empty")

    def save_config(self) -> None:
        self.write("tools/tasks/checks.yaml", yaml.safe_dump(self.config, allow_unicode=True))

    def run_checks(self, *extra: str, today: date = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(HERE / "checks.py"), *extra, "--root", str(self.root),
             "--schema", "tools/tasks/schema.yaml", "--config", "tools/tasks/checks.yaml",
             "--today", (today or date.today()).isoformat()],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def findings(self, *extra: str, today: date = None) -> list[dict]:
        done = self.run_checks("list", "--json", *extra, today=today)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def of(self, check: str, *extra: str, today: date = None) -> list[dict]:
        return [f for f in self.findings(*extra, today=today) if f["check"] == check]


class OutsideChangeTest(ChecksFixture):
    def test_an_uncommitted_change_older_than_the_threshold_is_a_finding_of_the_tasks_owner(self):
        self.write("context/projects/ALPHA/tasks/base.md",
                   task("TST-1", "Base", owner="bob", status="done", closed="2026-09-30"))
        self.age("context/projects/ALPHA/tasks/base.md", 3)
        found = self.of("outside")
        self.assertEqual([(f["subject"], f["owner"]) for f in found], [("TST-1", "bob")])
        self.assertIn("3 d", found[0]["detail"])

    def test_a_change_younger_than_the_threshold_is_work_in_progress(self):
        self.write("context/projects/ALPHA/tasks/base.md", task("TST-1", "Base", status="done",
                                                                 closed="2026-10-01"))
        self.assertEqual(self.of("outside"), [])

    def test_a_new_untracked_task_counts_and_an_untracked_other_file_does_not(self):
        self.write("context/projects/ALPHA/tasks/new-one.md", task("TST-2", "New one"))
        self.write("context/projects/ALPHA/data/note.md", "# Note\n")
        self.age("context/projects/ALPHA/tasks/new-one.md", 5)
        self.age("context/projects/ALPHA/data/note.md", 5)
        self.assertEqual([f["subject"] for f in self.of("outside")], ["TST-2"])

    def test_the_threshold_is_read_from_the_linter_configuration(self):
        self.write("context/projects/ALPHA/tasks/base.md", task("TST-1", "Base", status="done",
                                                                 closed="2026-09-30"))
        self.age("context/projects/ALPHA/tasks/base.md", 3)
        self.write("tools/lint.yaml", yaml.safe_dump({"thresholds": {"task_checks_outside_days": 5}}))
        self.assertEqual(self.of("outside"), [])


class DecisionTest(ChecksFixture):
    def decision(self, name: str, status: str = "proposed", body: str = "", **fields) -> str:
        head = ["---", f'title: "Decision {name}"', f"status: {status}", "date: 2026-09-20"]
        head += [f"{k}: {v}" for k, v in fields.items()]
        rel = f"context/projects/ALPHA/decisions/{name}.md"
        self.write(rel, "\n".join(head) + "\n---\n\n" + body + "\n")
        return rel

    def test_an_open_decision_no_live_task_names_is_a_finding(self):
        self.decision("export-nightly")
        found = self.of("decision")
        self.assertEqual([(f["subject"], f["owner"]) for f in found], [("export-nightly", "alice")])
        self.assertIn("2026-09-20", found[0]["detail"])

    def test_a_live_task_linking_to_the_file_carries_the_decision(self):
        self.decision("export-nightly")
        self.write("context/projects/ALPHA/tasks/decide.md",
                   task("TST-2", "Decide").replace(
                       "Body.", "Settle [the export](../decisions/export-nightly.md)."))
        self.assertEqual(self.of("decision"), [])

    def test_a_mention_in_prose_carries_nothing(self):
        self.decision("export-nightly", body="Settled in TST-1.")
        self.write("context/projects/ALPHA/tasks/note.md",
                   task("TST-2", "Note").replace("Body.", "Found: export-nightly.md is still open."))
        self.assertEqual([f["subject"] for f in self.of("decision")], ["export-nightly"])

    def test_a_decision_linking_a_live_task_is_carried_and_a_closed_one_is_not(self):
        self.decision("export-nightly", body="Settled in [TST-1](../tasks/base.md).")
        self.assertEqual(self.of("decision"), [])
        self.write("context/projects/ALPHA/tasks/base.md",
                   task("TST-1", "Base", status="done", closed="2026-09-30"))
        self.assertEqual([f["subject"] for f in self.of("decision")], ["export-nightly"])

    def test_an_accepted_decision_is_not_open(self):
        self.decision("flat-csv", status="accepted")
        self.assertEqual(self.of("decision"), [])

    def test_the_decisions_owner_field_names_the_owner(self):
        self.decision("export-nightly", owner="bob")
        self.assertEqual([f["owner"] for f in self.of("decision")], ["bob"])

    def test_a_numbered_decision_is_named_by_its_id_and_carried_by_a_link_with_it(self):
        # A register moved to one file per decision keeps the links tasks already have: their
        # text is the id, their target the register, which is now a view (task LABS-551).
        self.decision("export-nightly", id="D7")
        self.assertEqual([f["subject"] for f in self.of("decision")], ["D7"])
        self.write("context/projects/ALPHA/tasks/decide.md",
                   task("TST-2", "Decide").replace("Body.", "Settle [D7](../data/register.md)."))
        self.assertEqual(self.of("decision"), [])

    def test_an_open_row_of_a_declared_register(self):
        self.write("context/projects/ALPHA/data/register.md", "\n".join([
            "| # | Date | Decision | Who |",
            "|---|---|---|---|",
            "| D1 | 2026-09-18 | **Export** runs nightly | Alice (a) · Bob to decide |",
            "| D2 | 2026-09-18 | Flat CSV | Alice |",
            "| D3 | 2026-09-19 | Old one, superseded by D4 | Bob to decide |",
            "| D5 | 2026-09-19 | Named elsewhere | Alice to decide |",
        ]) + "\n")
        self.write("context/projects/ALPHA/tasks/d5.md",
                   task("TST-2", "Settle D5").replace("Body.", "Carries [D5](../data/register.md)."))
        self.write("context/projects/ALPHA/tasks/d1.md",
                   task("TST-3", "Mentions D1").replace("Body.", "Only mentions D1 in prose."))
        self.config["decision_registers"] = [{
            "path": "context/projects/ALPHA/data/register.md", "id_column": 1, "id_pattern": r"D\d+",
            "date_column": 2, "title_column": 3, "open_column": 4, "open_pattern": "to decide",
            "closed_pattern": "superseded by", "owner_pattern": r"(\w+) to decide"}]
        self.save_config()
        found = self.of("decision")
        self.assertEqual([(f["subject"], f["owner"], f["title"]) for f in found],
                         [("D1", "bob", "Export runs nightly")])

    def unborne(self, name: str = "export-nightly", id_: str = "D600", **fields) -> str:
        self.config["decision_unborne_from"] = 519
        self.save_config()
        return self.decision(name, status="accepted", id=id_, body="## Decision\n\nExport runs nightly.", **fields)

    def test_an_accepted_decision_nothing_carries_is_a_finding_with_the_ways_out(self):
        self.unborne()
        found = self.of("decision")
        self.assertEqual([(f["subject"], f["owner"]) for f in found], [("D600", "alice")])
        self.assertIn("carry D600 --none", found[0]["detail"])

    def test_an_accepted_decision_older_than_the_threshold_is_not_read(self):
        self.unborne(id_="D5")
        self.assertEqual(self.of("decision"), [])

    def test_a_drawn_decision_is_read_whatever_its_number(self):
        # The threshold is a number of the D series; a drawn id has no place in it and came after the question.
        self.unborne(id_="org-D1001")
        self.assertEqual([f["subject"] for f in self.of("decision")], ["org-D1001"])

    def test_the_implementation_field_naming_a_task_live_or_archived_or_an_os_task_carries_it(self):
        self.unborne(implementation='"TST-2, OS-3"')
        self.write("context/projects/ALPHA/tasks/_archive/done.md",
                   task("TST-2", "Done", status="done", closed="2026-10-01"))
        self.write("work-notes/_archive/carry.md", "---\nid: OS-3\ntitle: \"Carry it\"\n---\n\nx\n")
        self.config["os_task_dirs"] = ["work-notes", "work-notes/_archive"]
        self.save_config()
        self.assertEqual(self.of("decision"), [])

    def test_the_implementation_field_naming_a_task_nobody_has_is_a_finding(self):
        self.unborne(implementation='"TST-9"')
        found = self.of("decision")
        self.assertEqual([f["subject"] for f in found], ["D600"])
        self.assertIn("TST-9", found[0]["detail"])
        self.assertIn("popraw numer", found[0]["detail"])

    def test_a_decision_marked_as_needing_no_implementation_is_left_alone(self):
        self.unborne(implementation='"zasada stała"')
        self.assertEqual(self.of("decision"), [])

    def test_a_register_that_is_not_there_is_said_not_swallowed(self):
        self.config["decision_registers"] = [{
            "path": "missing.md", "id_column": 1, "id_pattern": r"D\d+", "open_column": 2,
            "open_pattern": "x"}]
        self.save_config()
        done = self.run_checks("signal")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("missing.md", json.loads(done.stdout)["details"]["problems"][0])


class DutyTest(ChecksFixture):
    """A duty register names, for each duty, the recurring task that carries it — by the id of
    any occurrence of the series, since every successor gets a fresh id."""

    REGISTER = "context/projects/ALPHA/data/duties.yaml"

    def setUp(self):
        super().setUp()
        # The settings' own field names, English here: the script holds no word of the
        # language a register is written in.
        self.config["duties"] = {"file": "data/duties.yaml", "list_key": "duties", "id_field": "id",
                                 "title_field": "duty", "task_field": "task"}
        self.save_config()

    def duties(self, *entries: dict) -> None:
        self.write(self.REGISTER, yaml.safe_dump({"duties": list(entries)}, allow_unicode=True))

    def archived(self, name: str, text: str) -> None:
        self.write(f"context/projects/ALPHA/tasks/_archive/{name}.md", text)

    def test_a_duty_whose_task_is_live_passes(self):
        self.duties({"id": "vat", "duty": "VAT return", "task": "TST-1"})
        self.assertEqual(self.of("duty"), [])

    def test_a_duty_named_by_an_older_occurrence_passes_while_the_series_lives(self):
        self.archived("monthly-vat", task("TST-2", "Monthly VAT", status="done", repeat="monthly",
                                          due="2026-09-25", closed="2026-09-24", created="2026-08-30"))
        self.write("context/projects/ALPHA/tasks/monthly-vat-2026-10.md",
                   task("TST-3", "Monthly VAT", repeat="monthly", due="2026-10-25", created="2026-09-24"))
        self.duties({"id": "vat", "duty": "VAT return", "task": "TST-2"})
        self.assertEqual(self.of("duty", today=TODAY), [])

    def test_a_duty_whose_series_stopped_in_the_archive_is_a_finding_of_its_last_owner(self):
        self.archived("monthly-vat", task("TST-2", "Monthly VAT", owner="bob", status="done",
                                          repeat="monthly", due="2026-09-25", closed="2026-09-24"))
        self.duties({"id": "vat", "duty": "VAT return", "task": "TST-2"})
        found = self.of("duty", today=TODAY)
        self.assertEqual([(f["subject"], f["title"], f["owner"], f["path"]) for f in found],
                         [("vat", "VAT return", "bob", self.REGISTER)])
        self.assertIn("is archived with no successor", found[0]["detail"])
        # The same stopped series is the recurring check's finding too, under the task's id.
        self.assertEqual([f["subject"] for f in self.of("recurring", today=TODAY)], ["TST-2"])

    def test_a_closed_occurrence_waiting_for_the_close_pass_still_carries_the_duty(self):
        self.write("context/projects/ALPHA/tasks/monthly-vat.md",
                   task("TST-2", "Monthly VAT", status="done", repeat="monthly", due="2026-09-25",
                        closed="2026-09-24"))
        self.duties({"id": "vat", "duty": "VAT return", "task": "TST-2"})
        self.assertEqual(self.of("duty", today=TODAY), [])

    def test_a_closed_task_without_repeat_leaves_the_duty_without_a_task(self):
        self.write("context/projects/ALPHA/tasks/vat-once.md",
                   task("TST-2", "VAT once", status="done", closed="2026-09-24"))
        self.duties({"id": "vat", "duty": "VAT return", "task": "TST-2"})
        found = self.of("duty", today=TODAY)
        self.assertEqual(len(found), 1)
        self.assertIn("is closed without `repeat`", found[0]["detail"])

    def test_an_entry_with_no_task_or_a_task_that_is_gone_is_a_finding(self):
        self.duties({"id": "access", "duty": "Access review"},
                    {"id": "cit", "duty": "CIT return", "task": "TST-99"})
        found = self.of("duty")
        self.assertEqual([(f["subject"], f["owner"]) for f in found],
                         [("access", "alice"), ("cit", "alice")])
        self.assertEqual(found[0]["detail"], "the entry names no task")
        self.assertIn("TST-99", found[1]["detail"])

    def test_a_register_that_does_not_read_is_a_finding(self):
        self.write(self.REGISTER, "duties: [unclosed\n")
        found = self.of("duty")
        self.assertEqual([f["subject"] for f in found], ["duties.yaml"])
        self.assertIn("does not read", found[0]["detail"])

    def test_without_a_register_or_its_setting_there_is_nothing_to_find(self):
        self.assertEqual(self.of("duty"), [])
        self.duties({"id": "vat", "duty": "VAT return"})
        self.config["duties"] = {}
        self.save_config()
        self.assertEqual(self.of("duty"), [])

    def test_the_check_option_narrows_the_signal(self):
        old = (date.today() - timedelta(days=10)).isoformat()
        self.write("context/projects/ALPHA/tasks/old.md", task("TST-2", "Old", start=old))
        self.duties({"id": "vat", "duty": "VAT return", "task": "TST-99"})
        both = json.loads(self.run_checks("signal", "--owner", "alice").stdout)
        only = json.loads(self.run_checks("signal", "--owner", "alice", "--check", "duty").stdout)
        self.assertEqual((both["value"], both["details"]["duty"], both["details"]["unpicked"]), (2, 1, 1))
        self.assertEqual([i["kind"] for i in only["items"]], ["duty without a live task"])


class RecurringTest(ChecksFixture):
    def archived(self, name: str, text: str) -> None:
        self.write(f"context/projects/ALPHA/tasks/_archive/{name}.md", text)

    def test_an_archived_occurrence_with_no_successor_stops_the_series(self):
        self.archived("monthly-report", task("TST-2", "Monthly report", status="done", repeat="monthly",
                                             due="2026-09-30", closed="2026-09-29"))
        found = self.of("recurring", today=TODAY)
        self.assertEqual([(f["subject"], f["owner"]) for f in found], [("TST-2", "alice")])

    def test_a_live_successor_continues_the_series(self):
        self.archived("monthly-report", task("TST-2", "Monthly report", status="done", repeat="monthly",
                                             due="2026-09-30", closed="2026-09-29"))
        self.write("context/projects/ALPHA/tasks/monthly-report-2026-10.md",
                   task("TST-3", "Monthly report", repeat="monthly", due="2026-10-30",
                        created="2026-09-29"))
        self.assertEqual(self.of("recurring", today=TODAY), [])

    def test_a_series_ended_by_clearing_repeat_is_not_a_finding(self):
        self.archived("monthly-report", task("TST-2", "Monthly report", status="done", repeat="monthly",
                                             due="2026-08-31", closed="2026-08-30", created="2026-08-01"))
        self.archived("monthly-report-2026-09", task("TST-3", "Monthly report", status="done",
                                                     due="2026-09-30", closed="2026-09-29",
                                                     created="2026-08-30"))
        self.assertEqual(self.of("recurring", today=TODAY), [])

    def test_a_closed_occurrence_not_yet_archived_waits_for_the_close_pass(self):
        self.write("context/projects/ALPHA/tasks/monthly-report.md",
                   task("TST-2", "Monthly report", status="done", repeat="monthly",
                        due="2026-09-30", closed="2026-09-29"))
        self.assertEqual(self.of("recurring", today=TODAY), [])

    def test_a_misspelt_cadence_in_the_archive_is_a_finding_with_the_reason(self):
        self.archived("monthly-report", task("TST-2", "Monthly report", status="done", repeat="montly",
                                             due="2026-09-30", closed="2026-09-29"))
        found = self.of("recurring", today=TODAY)
        self.assertEqual(len(found), 1)
        self.assertIn("montly", found[0]["detail"])


class UnpickedTest(ChecksFixture):
    def test_a_todo_task_whose_start_passed_past_the_threshold(self):
        old = (date.today() - timedelta(days=10)).isoformat()
        recent = (date.today() - timedelta(days=3)).isoformat()
        self.write("context/projects/ALPHA/tasks/old.md", task("TST-2", "Old", owner="bob", start=old))
        self.write("context/projects/ALPHA/tasks/recent.md", task("TST-3", "Recent", start=recent))
        self.write("context/projects/ALPHA/tasks/open.md", task("TST-4", "Open", status="open", start=old))
        self.write("context/projects/ALPHA/tasks/pool.md", task("TST-5", "Pool"))
        self.write("context/projects/ALPHA/tasks/blocked.md",
                   task("TST-6", "Blocked", status="blocked", start=old, blocked_by="Carol"))
        found = self.of("unpicked")
        self.assertEqual([(f["subject"], f["owner"]) for f in found], [("TST-2", "bob")])
        self.assertIn("10 d", found[0]["detail"])

    def test_the_start_threshold_is_read_from_the_linter_configuration(self):
        old = (date.today() - timedelta(days=10)).isoformat()
        self.write("context/projects/ALPHA/tasks/old.md", task("TST-2", "Old", start=old))
        self.write("tools/lint.yaml", yaml.safe_dump({"thresholds": {"task_checks_start_days": 14}}))
        self.assertEqual(self.of("unpicked"), [])


BOARD = """# Status

## Blocked

| State | Item | Waiting on | Note |
|:---:|---|---|---|
{rows}

## Tasks

<!-- AUTO:START -->
| State | Task | Who | Note |
|:---:|---|---|---|
| 🔴 | Generated | Bob | read by the generator, not by hand |
<!-- AUTO:END -->
"""


class WaitingTest(ChecksFixture):
    def board(self, *rows: str) -> None:
        self.write("context/projects/ALPHA/status.md", BOARD.format(rows="\n".join(rows)))

    def people(self, endings=("a", "owi")) -> None:
        self.write("people.yaml", yaml.safe_dump({"people": [
            {"id": "alice", "first_name": "Marek"},
            {"id": "bob", "first_name": "Tomek", "last_name": "unsettled"},
            {"id": "support", "first_name": "Wsparcie"}]}, allow_unicode=True))
        self.config["waiting"] = {"people": "people.yaml", "list_key": "people", "id_field": "id",
                                  "name_fields": ["first_name", "last_name"], "unset": "unsettled",
                                  "endings": list(endings)}
        self.save_config()

    def test_a_red_row_waiting_on_one_of_us_is_a_finding_of_that_person(self):
        self.board("| 🔴 | **Verdict** on the gallery | Bob | generated, not judged |")
        found = self.of("waiting")
        self.assertEqual([(f["subject"], f["title"], f["owner"], f["path"]) for f in found],
                         [("ALPHA", "Verdict on the gallery", "bob", "context/projects/ALPHA/status.md")])
        self.assertIn("waits on Bob", found[0]["detail"])

    def test_a_person_named_outside_the_waiting_cell_is_no_finding(self):
        self.board("| 🔴 | Bob sent the draft | Client X (since 12.08) | Alice asked twice |",
                   "| 🔴 | Contract | the client (after Bob's mail) | — |",
                   "| 🟢 | Done | Bob | closed |",
                   "| 🔴 | No waiting cell |")
        self.assertEqual(self.of("waiting"), [])

    def test_the_generated_section_is_not_read(self):
        self.board()
        self.assertEqual(self.of("waiting"), [])

    def test_a_row_waiting_on_two_of_us_belongs_to_the_shared_owner(self):
        self.board("| 🔴 | Decide the route | Alice and Bob | four ways priced |")
        found = self.of("waiting")
        self.assertEqual([f["owner"] for f in found], ["shared"])
        self.assertIn("Alice, Bob", found[0]["detail"])

    def test_an_inflected_name_from_the_people_registry_names_the_person(self):
        self.people()
        self.board("| 🔴 | Metadata promise | rozstrzygnięcie Marka | — |",
                   "| 🔴 | Regression | Adam (dane) · Tomek (termin meeta) | — |",
                   "| 🔴 | Support case | Wsparcie | a registry entry the contract does not own |",
                   "| 🔴 | Another client | Jan Kowalski | not one of us |")
        self.assertEqual([(f["title"], f["owner"]) for f in self.of("waiting")],
                         [("Metadata promise", "alice"), ("Regression", "bob")])

    def test_without_endings_only_the_names_own_form_counts(self):
        self.people(endings=())
        self.board("| 🔴 | Metadata promise | rozstrzygnięcie Marka | — |",
                   "| 🔴 | Selection | Tomek | — |")
        self.assertEqual([f["owner"] for f in self.of("waiting")], ["bob"])

    def test_the_check_counts_in_the_signal(self):
        self.board("| 🔴 | Verdict | Alice | — |")
        payload = json.loads(self.run_checks("signal", "--owner", "alice", "--check", "waiting").stdout)
        self.assertEqual((payload["value"], payload["details"]["waiting"]), (1, 1))
        self.assertEqual(payload["items"][0]["kind"], "red row waiting on one of us")


class WaitingColumnsTest(ChecksFixture):
    """A contract's `status_columns` (D6): the 🔴 row read by board_rows.blocked_row — the mark in
    the state cell only, the topic and the party from the cells it names; our people recognised in
    the whole party cell, before `status_cell_max_chars` cuts it for the report."""

    board = WaitingTest.board

    def contract(self, **keys) -> None:
        path = self.root / "tools/tasks/schema.yaml"
        schema = yaml.safe_load(path.read_text(encoding="utf-8"))
        schema.update(keys)
        path.write_text(yaml.safe_dump(schema, allow_unicode=True), encoding="utf-8")

    def test_the_topic_and_the_party_come_from_the_cells_the_contract_names(self):
        self.contract(status_columns={"state": 1, "topic": 0, "waiting_on": 4})
        self.board("| **Verdict** on the gallery | 🔴 | note | x | Bob |")
        self.assertEqual([(f["title"], f["owner"]) for f in self.of("waiting")],
                         [("Verdict on the gallery", "bob")])

    def test_the_mark_in_the_topic_cell_only_is_no_blocker(self):
        self.contract(status_columns={"state": 1, "topic": 0, "waiting_on": 4})
        self.board("| 🔴 Verdict | 🟢 | Bob | x | Bob |")
        self.assertEqual(self.of("waiting"), [])

    def test_a_person_after_the_limit_is_still_recognised(self):
        self.contract(status_columns={"state": 0, "topic": 1, "waiting_on": 2}, status_cell_max_chars=10)
        self.board("| 🔴 | Verdict | the client, then Bob | — |")
        self.assertEqual([f["owner"] for f in self.of("waiting")], ["bob"])

    def test_an_escaped_pipe_does_not_shift_the_party_cell(self):
        self.contract(status_columns={"state": 1, "topic": 0, "waiting_on": 2})
        self.board("| Gallery a \\| b | 🔴 | Bob | — |")
        self.assertEqual([(f["title"], f["owner"]) for f in self.of("waiting")], [("Gallery a \\| b", "bob")])

    def test_without_the_key_a_mark_outside_the_first_cell_is_no_blocker(self):
        self.board("| 🟢 | Verdict | 🔴 Bob | — |")
        self.assertEqual(self.of("waiting"), [])


class WaitingTaskTest(ChecksFixture):
    """A blocked task whose `blocked_by` names one of our people who does not own it.
    alice is Marek and bob is Tomek in the people registry, as in the board cases."""

    people = WaitingTest.people

    def setUp(self):
        super().setUp()
        self.people()

    def blocked(self, waiting_on: str, owner="bob", status="blocked", id_="TST-2", name="w.md") -> None:
        self.write(f"context/projects/ALPHA/tasks/{name}",
                   task(id_, "Onboarding", owner=owner, status=status, start="2026-10-29",
                        blocked_by=json.dumps(waiting_on, ensure_ascii=False)))

    def tasks_found(self) -> list[tuple[str, str]]:
        return [(f["subject"], f["owner"]) for f in self.of("waiting")]

    def test_the_incident_is_a_finding_of_the_person_waited_on(self):
        self.blocked("Marek (od 31.10) — pomiar czasu wejścia; potem pierwszy onboarding na czystej stacji (Ola)")
        found = self.of("waiting")
        self.assertEqual([(f["subject"], f["title"], f["owner"], f["path"]) for f in found],
                         [("TST-2", "Onboarding", "alice", "context/projects/ALPHA/tasks/w.md")])
        self.assertEqual(found[0]["detail"], "the task waits on Alice, owned by Bob — pass it to them or name their task")

    def test_naming_the_owner_is_no_finding(self):
        self.blocked("Tomek — pomiar czasu wejścia", owner="bob")
        self.assertEqual(self.tasks_found(), [])

    def test_the_id_of_a_live_task_of_that_person_carries_it(self):
        self.write("context/projects/ALPHA/tasks/p.md", task("TST-5", "Measure", owner="alice", status="todo"))
        self.blocked("Marek — pomiar; przekazany mu w zadaniu TST-5, start 03.11")
        self.assertEqual(self.tasks_found(), [])

    def test_the_id_of_somebody_elses_or_a_closed_task_carries_nothing(self):
        self.write("context/projects/ALPHA/tasks/p.md", task("TST-5", "Measure", owner="alice", status="done",
                                                             closed="2026-10-01"))
        self.write("context/projects/ALPHA/tasks/q.md", task("TST-6", "Review", owner="bob", status="open"))
        self.blocked("Marek — pomiar; zob. TST-6 i TST-5")
        self.assertEqual(self.tasks_found(), [("TST-2", "alice")])

    def test_a_person_named_after_the_dash_is_not_the_party(self):
        self.blocked("Jan — odpowiedź na wiadomość wysłaną przez Tomka", owner="alice")
        self.assertEqual(self.tasks_found(), [])

    def test_a_second_party_after_a_semicolon_counts(self):
        self.blocked("Pomoc biura rachunkowego — zgłoszenie; Tomek — odpowiedź na pytanie o bilans", owner="alice")
        self.assertEqual(self.tasks_found(), [("TST-2", "bob")])

    def test_a_shared_task_naming_one_who_shares_it_is_no_finding(self):
        self.blocked("Marek — pomiar", owner="shared")
        self.assertEqual(self.tasks_found(), [], "without shared_owner_members everybody shares the task")
        schema = yaml.safe_load((self.root / "tools/tasks/schema.yaml").read_text(encoding="utf-8"))
        schema["shared_owner_members"] = ["alice"]
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.assertEqual(self.tasks_found(), [])
        self.blocked("Tomek — pomiar", owner="shared")
        self.assertEqual(self.tasks_found(), [("TST-2", "bob")])

    def test_a_mention_in_parentheses_only_is_no_finding(self):
        self.blocked("Klient X (po mailu Tomka) — odpowiedź na ofertę", owner="alice")
        self.assertEqual(self.tasks_found(), [])

    def test_only_a_blocked_task_is_read(self):
        self.blocked("Tomek — odpowiedź", owner="alice")
        self.assertEqual(self.tasks_found(), [("TST-2", "bob")])
        self.blocked("Tomek — odpowiedź", owner="alice", status="open")
        self.assertEqual(self.tasks_found(), [])


class SignalAndReportTest(ChecksFixture):
    def setUp(self):
        super().setUp()
        old = (date.today() - timedelta(days=10)).isoformat()
        self.write("context/projects/ALPHA/tasks/a.md", task("TST-2", "Alice's", owner="alice", start=old))
        self.write("context/projects/ALPHA/tasks/b.md", task("TST-3", "Bob's", owner="bob", start=old))
        self.write("context/projects/ALPHA/tasks/s.md", task("TST-4", "Shared", owner="shared", start=old))
        self.commit()

    def test_the_signal_counts_one_persons_findings_with_the_shared_ones(self):
        done = self.run_checks("signal", "--owner", "alice")
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertEqual(payload["value"], 2)
        self.assertEqual(sorted(i["subject"] for i in payload["items"]), ["TST-2", "TST-4"])
        self.assertEqual(payload["details"]["total"], 3)
        self.assertEqual(payload["details"]["by_owner"], {"alice": 1, "bob": 1, "shared": 1})
        # The heartbeat fills its detail and item lines by name — flat fields only.
        self.assertEqual((payload["details"]["unpicked"], payload["details"]["person_label"]), (2, "Alice"))
        self.assertEqual(payload["items"][0]["kind"], "task nobody picked up")

    def test_the_text_form_starts_with_a_summary(self):
        done = self.run_checks("list")
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.splitlines()
        self.assertTrue(lines[0].startswith("Registry findings: 3"), lines[0])
        self.assertEqual(len(lines), 4)

    def report(self, *extra: str) -> str:
        done = subprocess.run(
            [sys.executable, str(CORE / "regen_today.py"), "--root", str(self.root),
             "--schema", str(self.root / "tools/tasks/schema.yaml"), "--owner", "alice", *extra],
            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def wrapper(self) -> str:
        self.write("tools/checks_wrapper.py", WRAPPER.format(
            script=str(HERE / "checks.py"), config=str(self.root / "tools/tasks/checks.yaml")))
        return "tools/checks_wrapper.py"

    def test_the_section_form_links_from_the_folder_of_the_report_file(self):
        done = self.run_checks("section", "--owner", "alice")
        self.assertEqual(done.returncode, 0, done.stderr)
        section = json.loads(done.stdout)
        self.assertEqual(section["heading"], "Registry findings")
        self.assertIn("](../../../context/projects/ALPHA/tasks/a.md)", section["lines"][0])

    def test_the_daily_report_lists_this_persons_findings_and_counts_the_rest(self):
        text = self.report("--checks", self.wrapper())
        headings = [line for line in text.splitlines() if line.startswith("## ")]
        self.assertEqual(headings[-2:], ["## Registry findings", "## Quiet (>30 days)"])
        section = text.split("## Registry findings", 1)[1].split("## Quiet", 1)[0]
        self.assertIn("`TST-2`", section)
        self.assertIn("`TST-4`", section)
        self.assertNotIn("`TST-3`", section)
        self.assertIn("Other people's findings: 1 (Bob 1)", section)

    def test_the_daily_report_without_the_option_is_as_it_was(self):
        self.assertNotIn("Registry findings", self.report())

    def test_a_checks_script_that_fails_costs_one_line(self):
        self.write("tools/broken.py", "import sys\nprint('it broke', file=sys.stderr)\nsys.exit(1)\n")
        text = self.report("--checks", "tools/broken.py")
        section = text.split("## Registry findings", 1)[1].split("## Quiet", 1)[0]
        self.assertIn("it broke", section)
        self.assertIn("## Quiet", text)


class BrokenValidatorTest(ChecksFixture):
    """A field validator the contract names whose module is not there: the contract is read, and
    the first header judged (`regen.collect_tasks` in `run`) raises task_header.ContractError."""

    MODULE = "tools/acme/remind.py"  # never written

    def setUp(self):
        super().setUp()
        path = self.root / "tools/tasks/schema.yaml"
        schema = yaml.safe_load(path.read_text(encoding="utf-8"))
        schema["field_validators"] = {"remind": {"module": self.MODULE, "function": "remind_errors",
                                                 "settings": "reminders"}}
        schema["reminders"] = {"lead_days": 3}
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))

    def test_the_checks_stop_with_one_line_and_code_1(self):
        for command in (("list", "--json"), ("signal",)):
            with self.subTest(command=command):
                done = self.run_checks(*command)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                lines = done.stderr.strip().splitlines()
                self.assertEqual(len(lines), 1, done.stderr)
                self.assertTrue(lines[0].startswith("checks: cannot load the task contract or the settings — "),
                                lines[0])
                self.assertIn(self.MODULE, lines[0])
                self.assertEqual(done.stdout, "")


if __name__ == "__main__":
    unittest.main()
