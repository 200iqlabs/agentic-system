"""Tests for successor.py — run with `tools/py -m unittest tools/tasks/test_successor.py`.

Each test builds a throwaway repository: the neutral task contract pointed at one flat
scope root, an entity with a tasks/ directory, and whatever the case needs besides. The
tool is called in-process through main(), except once through the command line, so the
exit code a hook would see is checked too.
"""

import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The neutral task contract the tests were written for: the neutral copy in tools/_neutral/ keeps it,
# and the contract beside this file is this repository's own, which the tools read by default.
NEUTRAL_SCHEMA = HERE.parents[1] / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
sys.path.insert(0, str(HERE))
import successor  # noqa: E402

import yaml  # noqa: E402

TASKS = "context/projects/ALPHA/tasks"
TODAY = "2026-09-29"

# Field → raw text after `key: `, in header order. Written as text, not dumped, so each
# test controls quoting and comments exactly the way a person would have typed them.
FIELDS = {
    "id": "TST-1",
    "title": '"Monthly review"',
    "owner": "alice",
    "status": "done",
    "priority": "normal",
    "created": "2026-08-01",
    "start": "2026-08-20",
    "due": "2026-09-15",
    "blocked_by": "",
    "group": "reviews",
    "source": "https://example.com/board#review",
    "repeat": "monthly",
    "closed": "2026-09-14",
}


def header_of(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    return yaml.safe_load(text.split("---\n", 2)[1])


class SuccessorFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema["entity_roots"] = ["context/projects"]
        schema["departments"] = {"roots": []}
        schema.pop("template_example_entity", None)
        schema["id_prefix"] = "TST"
        self.schema = schema
        self.schema_path = self.write("tools/tasks/schema.yaml",
                                      yaml.safe_dump(schema, allow_unicode=True))
        self.tasks = self.root / TASKS

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def task(self, name, body="\nBody.\n", drop=(), where=TASKS, **fields) -> Path:
        values = dict(FIELDS, **fields)
        for key in drop:
            values.pop(key)
        header = "".join(f"{k}:{' ' + v if v else ''}\n" for k, v in values.items())
        return self.write(f"{where}/{name}.md", f"---\n{header}---\n{body}")

    def run_tool(self, path, *extra, today=TODAY, schema=None):
        out, err = io.StringIO(), io.StringIO()
        argv = [str(path), "--root", str(self.root),
                "--schema", str(schema or self.schema_path), "--today", today, *extra]
        with redirect_stdout(out), redirect_stderr(err):
            code = successor.main(argv)
        return code, out.getvalue(), err.getvalue()

    def files(self, directory=None):
        return sorted(p.name for p in (directory or self.tasks).glob("*.md"))

    def created(self, path, **kw) -> Path:
        code, out, err = self.run_tool(path, **kw)
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("CREATED "), out + err)
        rel, new_id = out.split()[1:3]
        return self.root / rel


class DueDateTest(SuccessorFixture):
    def test_on_time_monthly_closing(self):
        path = self.task("review")
        before = self.files()
        new = self.created(path)
        self.assertEqual(new.name, "review-2026-10.md")
        self.assertEqual(str(header_of(new)["due"]), "2026-10-15")
        self.assertEqual(len(self.files()), len(before) + 1)

    def test_late_closing_skipping_two_cycles_creates_one_successor(self):
        # Due 15 June, closed 20 August: July and August are already past at closing.
        path = self.task("review", start="2026-06-01", due="2026-06-15", closed="2026-08-20")
        before = self.files()
        new = self.created(path)
        self.assertEqual(str(header_of(new)["due"]), "2026-09-15")
        self.assertEqual(new.name, "review-2026-09.md")
        self.assertEqual(self.files(), sorted(before + ["review-2026-09.md"]))

    def test_closing_on_the_due_date(self):
        on_due = self.task("on-due", title='"On due"', due="2026-09-15", closed="2026-09-15")
        self.assertEqual(str(header_of(self.created(on_due))["due"]), "2026-10-15")
        # Closed exactly on a later cycle's date: that cycle is not past, so it is the one.
        on_later = self.task("on-later", id="TST-11", title='"On later"', start="2026-06-01",
                             due="2026-06-15", closed="2026-08-15")
        self.assertEqual(str(header_of(self.created(on_later))["due"]), "2026-08-15")

    def test_month_end_is_clamped(self):
        common = self.task("close-2027", title='"Close 2027"', due="2027-01-31",
                           closed="2027-01-31")
        leap = self.task("close-2028", id="TST-11", title='"Close 2028"', due="2028-01-31",
                         closed="2028-01-30")
        self.assertEqual(str(header_of(self.created(common))["due"]), "2027-02-28")
        self.assertEqual(str(header_of(self.created(leap))["due"]), "2028-02-29")
        # Months are added to the original due, not chained through the clamped one.
        late = self.task("close-late", id="TST-12", title='"Close late"', due="2027-01-31",
                         closed="2027-03-05")
        self.assertEqual(str(header_of(self.created(late))["due"]), "2027-03-31")

    def test_quarterly(self):
        path = self.task("audit-2026-q3", title='"Audit"', repeat="quarterly",
                         due="2026-09-30", closed="2026-10-02")
        new = self.created(path)
        self.assertEqual(str(header_of(new)["due"]), "2026-12-30")
        self.assertEqual(new.name, "audit-2026-q4.md")

    def test_yearly_from_february_29(self):
        path = self.task("renewal-2028", title='"Renewal"', repeat="yearly",
                         due="2028-02-29", closed="2028-02-20")
        new = self.created(path, today="2028-02-20")
        self.assertEqual(str(header_of(new)["due"]), "2029-02-28")
        self.assertEqual(new.name, "renewal-2029.md")

    def test_no_due_means_no_due_and_a_name_from_the_creation_date(self):
        path = self.task("check-in", title='"Check-in"', drop=("due",))
        new = self.created(path)
        self.assertNotIn("due", header_of(new))
        self.assertEqual(new.name, "check-in-2026-09.md")

    def test_no_due_never_takes_the_predecessors_own_name(self):
        # Created this month by an earlier run, closed this month: the successor moves on to
        # the next cycle instead of colliding with its predecessor's file name.
        path = self.task("check-in-2026-09", title='"Check-in"', drop=("due",))
        new = self.created(path)
        self.assertEqual(new.name, "check-in-2026-10.md")
        self.assertTrue(path.exists())


class RefusalTest(SuccessorFixture):
    def test_status_not_done_is_an_error_from_the_command_line(self):
        path = self.task("review", status="open", closed="")
        before = self.files()
        proc = subprocess.run(
            [sys.executable, str(HERE / "successor.py"), str(path), "--root", str(self.root),
             "--schema", str(self.schema_path), "--today", TODAY],
            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stderr.startswith("ERROR "), proc.stderr)
        self.assertIn("status: open", proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(self.files(), before)

    def test_closed_empty_is_an_error(self):
        path = self.task("review", closed="")
        code, out, err = self.run_tool(path)
        self.assertEqual(code, 1)
        self.assertIn("`status: done` without a date in `closed`", err)
        self.assertEqual(self.files(), ["review.md"])

    def test_misspelt_repeat_is_an_error(self):
        path = self.task("review", repeat="montly")
        code, out, err = self.run_tool(path)
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("ERROR "))
        self.assertIn("montly", err)
        self.assertEqual(self.files(), ["review.md"])

    def test_dates_that_are_not_iso_are_errors(self):
        path = self.task("review", due="15.09.2026", closed="14.09.2026")
        code, out, err = self.run_tool(path)
        self.assertEqual(code, 1)
        self.assertIn("`due: 15.09.2026`", err)
        self.assertIn("`closed: 14.09.2026`", err)
        # A date that does not exist is named, field and all — not a crash, and not a header
        # that "does not parse": dates are read as text and judged by task_header.
        impossible = self.task("impossible", id="TST-11", closed="2026-02-30")
        code, out, err = self.run_tool(impossible)
        self.assertEqual(code, 1)
        self.assertIn("`closed: 2026-02-30` is not a date in the calendar", err)

    def test_task_the_generator_refuses_gets_no_successor(self):
        # The successor would carry the same fault into the next cycle: the header rules are
        # task_header's, the generator's own, and they are applied here in full.
        path = self.task("review", owner="mallory", start="2026-10-01")
        code, _, err = self.run_tool(path)
        self.assertEqual(code, 1)
        self.assertIn("`owner: mallory` is not one of", err)
        self.assertIn("`start: 2026-10-01` is later than `due: 2026-09-15`", err)
        self.assertEqual(self.files(), ["review.md"])

    def test_no_header_is_an_error(self):
        path = self.write(f"{TASKS}/loose.md", "Just a note.\n")
        code, out, err = self.run_tool(path)
        self.assertEqual(code, 1)
        self.assertIn("no YAML header", err)

    def test_task_outside_the_contract_is_refused(self):
        # An id from another prefix means the wrong contract; a task the root's scan does not
        # know means the wrong root — either way the new id would come from another sequence.
        foreign = self.task("foreign", id="OTHER-3")
        code, _, err = self.run_tool(foreign)
        self.assertEqual(code, 1)
        self.assertIn("wrong --schema", err)
        stray = self.task("stray", where="context/projects/ALPHA/data/tasks")
        code, _, err = self.run_tool(stray)
        self.assertEqual(code, 1)
        self.assertIn("wrong --root", err)
        self.assertEqual(self.files(self.root / "context/projects/ALPHA/data/tasks"),
                         ["stray.md"])


class SkipTest(SuccessorFixture):
    def test_no_repeat_is_skipped(self):
        absent = self.task("once", title='"Once"', drop=("repeat",))
        empty = self.task("twice", id="TST-11", title='"Twice"', repeat="")
        for path in (absent, empty):
            code, out, err = self.run_tool(path)
            self.assertEqual((code, err), (0, ""))
            self.assertTrue(out.startswith("SKIP "), out)
        self.assertEqual(self.files(), ["once.md", "twice.md"])

    def test_live_occurrence_of_the_series_blocks_a_successor(self):
        path = self.task("review")
        self.task("review-by-hand", id="TST-2", status="todo", closed="")
        code, out, err = self.run_tool(path)
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("SKIP "), out)
        self.assertIn("review-by-hand.md", out)
        self.assertEqual(self.files(), ["review-by-hand.md", "review.md"])

    def test_second_run_on_the_same_input_is_skipped(self):
        path = self.task("review")
        new = self.created(path)
        code, out, _ = self.run_tool(path)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("SKIP "), out)
        self.assertIn("already exists", out)
        self.assertEqual(self.files(), ["review-2026-10.md", "review.md"])
        # Still skipped once the successor itself was closed and archived.
        archived = self.tasks / "_archive" / new.name
        archived.parent.mkdir()
        text = new.read_text(encoding="utf-8").replace("status: todo", "status: done")
        archived.write_text(text.replace("closed:\n", "closed: 2026-10-14\n"), encoding="utf-8")
        new.unlink()
        code, out, _ = self.run_tool(path)
        self.assertTrue(out.startswith("SKIP "), out)
        self.assertEqual(self.files(), ["review.md"])


class ContentTest(SuccessorFixture):
    def test_checkboxes_are_unticked(self):
        body = ("\n## Done when\n\n- [x] numbers pulled\n  - [X] nested one\n* [x] star\n"
                "1. [x] ordered\n- [ ] still open\nProse mentioning [x] stays.\n"
                "```\n- [x] example inside a fence\n```\n")
        new = self.created(self.task("review", body=body))
        text = new.read_text(encoding="utf-8")
        after = text.split("---\n", 2)[2]
        self.assertEqual(after, body
                         .replace("- [x] numbers", "- [ ] numbers")
                         .replace("- [X] nested", "- [ ] nested")
                         .replace("* [x] star", "* [ ] star")
                         .replace("1. [x] ordered", "1. [ ] ordered"))

    def test_header_resets_and_copies(self):
        path = self.task("review", blocked_by='"Bob # still waiting"',
                         closed="2026-09-14   # closed on time")
        old_lines = path.read_text(encoding="utf-8").splitlines()
        new = self.created(path)
        head = header_of(new)
        self.assertEqual(head["id"], "TST-2")
        self.assertEqual(head["status"], "todo")
        self.assertEqual(str(head["created"]), TODAY)
        for key in ("start", "closed", "blocked_by"):
            self.assertIn(key, head)
            self.assertIsNone(head[key], key)
        for key in ("title", "owner", "priority", "group", "source", "repeat"):
            self.assertEqual(head[key], header_of(path)[key], key)
        self.assertEqual(list(head), list(FIELDS))
        new_lines = new.read_text(encoding="utf-8").splitlines()
        self.assertIn('title: "Monthly review"', new_lines)
        closed_line = next(l for l in new_lines if l.startswith("closed:"))
        old_closed = next(l for l in old_lines if l.startswith("closed:"))
        self.assertEqual(closed_line.index("#"), old_closed.index("#"))
        self.assertTrue(closed_line.endswith("# closed on time"))
        self.assertIn("blocked_by:", new_lines)
        self.assertEqual(header_of(path)["status"], "done")  # predecessor untouched

    def test_group_field_under_another_name_and_extra_fields_are_copied(self):
        schema = dict(self.schema, group_field="epic",
                      optional_fields=[f for f in self.schema["optional_fields"] if f != "group"]
                      + ["epic", "effort"])
        schema_path = self.write("tools/tasks/schema-epic.yaml",
                                 yaml.safe_dump(schema, allow_unicode=True))
        values = {("epic" if k == "group" else k): v for k, v in FIELDS.items()}
        values["epic"] = "compliance-q3"
        values["effort"] = "6"
        header = "".join(f"{k}:{' ' + v if v else ''}\n" for k, v in values.items())
        path = self.write(f"{TASKS}/review.md", f"---\n{header}---\n\nBody.\n")
        new = self.created(path, schema=schema_path)
        head = header_of(new)
        self.assertEqual(head["epic"], "compliance-q3")
        self.assertEqual(head["effort"], 6)
        self.assertEqual(list(head), list(values))

    def test_id_allocation_counts_the_archive(self):
        self.task("old-work", id="TST-40", where="context/projects/BETA/tasks/_archive",
                  title='"Old work"', drop=("repeat",))
        self.task("live-work", id="TST-7", where="context/projects/BETA/tasks",
                  title='"Live work"', status="todo", closed="", drop=("repeat",))
        new = self.created(self.task("review"))
        self.assertEqual(header_of(new)["id"], "TST-41")

    def test_archived_input_puts_the_successor_in_the_live_directory(self):
        path = self.task("review", where=f"{TASKS}/_archive")
        new = self.created(path)
        self.assertEqual(new, self.tasks / "review-2026-10.md")
        self.assertEqual(self.files(self.tasks / "_archive"), ["review.md"])

    def test_dry_run_writes_nothing(self):
        path = self.task("review")
        code, out, err = self.run_tool(path, "--dry-run")
        self.assertEqual(code, 0, err)
        first, *rest = out.splitlines()
        self.assertEqual(first, f"WOULD-CREATE {TASKS}/review-2026-10.md TST-2")
        self.assertIn("status: todo", rest)
        self.assertIn("due: 2026-10-15", rest)
        self.assertIn('title: "Monthly review"', rest)
        self.assertEqual(self.files(), ["review.md"])


class FileNameTest(unittest.TestCase):
    def stem(self, stem, repeat, due, today=date(2026, 9, 29)):
        return successor.successor_stem(stem, repeat, due, today)

    def test_monthly_suffix_is_replaced_or_added(self):
        self.assertEqual(self.stem("review-2026-09", "monthly", date(2026, 11, 1)),
                         "review-2026-11")
        self.assertEqual(self.stem("review", "monthly", date(2026, 11, 1)), "review-2026-11")
        # Not a month: left as part of the name.
        self.assertEqual(self.stem("review-2026-13", "monthly", date(2026, 11, 1)),
                         "review-2026-13-2026-11")

    def test_quarterly_suffix_is_replaced_or_added(self):
        self.assertEqual(self.stem("audit-2026-q3", "quarterly", date(2026, 12, 30)),
                         "audit-2026-q4")
        self.assertEqual(self.stem("audit", "quarterly", date(2027, 1, 5)), "audit-2027-q1")
        self.assertEqual(self.stem("audit-2026-q5", "quarterly", date(2026, 12, 30)),
                         "audit-2026-q5-2026-q4")

    def test_yearly_suffix_is_replaced_or_added(self):
        self.assertEqual(self.stem("renewal-2028", "yearly", date(2029, 2, 28)), "renewal-2029")
        self.assertEqual(self.stem("renewal", "yearly", date(2029, 2, 28)), "renewal-2029")
        # A number that is not a plausible year stays in the name.
        self.assertEqual(self.stem("iso-9001", "yearly", date(2027, 3, 1)), "iso-9001-2027")

    def test_no_due_takes_the_creation_cycle(self):
        self.assertEqual(self.stem("check-in", "quarterly", None), "check-in-2026-q3")
        self.assertEqual(self.stem("check-in-2026-q3", "quarterly", None), "check-in-2026-q4")



class CadenceTest(SuccessorFixture):
    """The cadences come from the contract's `repeats` (task_header.REPEAT_MONTHS holds their
    months); without the key the successor knows the three it always knew."""

    def with_repeats(self, repeats):
        self.schema["repeats"] = repeats
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(self.schema, allow_unicode=True))

    def test_there_is_one_table_of_cadences(self):
        self.assertFalse(hasattr(successor, "CADENCE_MONTHS"), "successor.py keeps a second table again")
        self.assertEqual(successor.task_header.REPEAT_MONTHS,
                         {"monthly": 1, "quarterly": 3, "yearly": 12, "biennial": 24, "triennial": 36})

    def test_biennial_successor_is_two_years_on_with_a_year_suffix(self):
        self.with_repeats(["monthly", "yearly", "biennial"])
        path = self.task("review-2026", repeat="biennial", start="2026-03-01", due="2026-03-31",
                         closed="2026-03-30")
        new = self.created(path)
        self.assertEqual(new.name, "review-2028.md")
        self.assertEqual(str(header_of(new)["due"]), "2028-03-31")
        self.assertEqual(header_of(new)["repeat"], "biennial")

    def test_triennial_successor_is_three_years_on(self):
        self.with_repeats(["triennial"])
        path = self.task("audit", repeat="triennial", start="2026-01-01", due="2026-01-15",
                         closed="2026-01-10")
        new = self.created(path)
        self.assertEqual(new.name, "audit-2029.md")
        self.assertEqual(str(header_of(new)["due"]), "2029-01-15")

    def test_a_cadence_the_contract_does_not_list_gets_no_successor(self):
        self.with_repeats(["monthly"])
        path = self.task("review", repeat="yearly")
        code, out, err = self.run_tool(path)
        self.assertEqual(code, 1, out + err)
        self.assertIn("`repeat: yearly` is not one of ['monthly']", err)
        self.assertEqual(self.files(), ["review.md"])

    def test_without_the_key_biennial_is_no_header_problem_and_gets_no_successor(self):
        path = self.task("review-2026", repeat="biennial", start="2026-03-01", due="2026-03-31",
                         closed="2026-03-30")
        data = successor.task_header.read_file(path)
        successor.regen.configure(self.root, self.schema_path)
        self.assertEqual(successor.task_header.problems(data, successor.regen.SCHEMA), [])
        code, out, err = self.run_tool(path)
        self.assertEqual(code, 1, out + err)
        self.assertIn("`repeat: biennial` is not one of ['monthly', 'quarterly', 'yearly']", err)
        self.assertEqual(self.files(), ["review-2026.md"])

    def test_biennial_and_triennial_names_keep_a_year_suffix(self):
        stem = successor.successor_stem
        self.assertEqual(stem("review-2026", "biennial", date(2028, 3, 31), date(2026, 3, 30)), "review-2028")
        self.assertEqual(stem("review", "triennial", date(2029, 1, 15), date(2026, 1, 10)), "review-2029")
        # A due-less successor created in its predecessor's own year moves on by its cadence.
        self.assertEqual(stem("review-2026", "biennial", None, date(2026, 5, 1)), "review-2028")
        self.assertEqual(stem("review-2026", "triennial", None, date(2026, 5, 1)), "review-2029")
        self.assertEqual(successor.split_suffix("review-2026", "triennial"), ("review", date(2026, 1, 1)))
        self.assertEqual(successor.cycle_start("biennial", date(2027, 8, 9)), date(2027, 1, 1))
        self.assertEqual(successor.cycle_suffix("triennial", date(2027, 8, 9)), "-2027")



class SuccessorKeyTest(SuccessorFixture):
    """The contract's `successor` key: the name without a cycle suffix and further fields reset
    (change skille-fundamentu-dla-instancji, D1)."""

    def with_successor(self, value):
        self.schema["optional_fields"] = list(self.schema["optional_fields"]) + ["stage"]
        self.schema["successor"] = value
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(self.schema, allow_unicode=True))

    def archived(self, name, **fields) -> Path:
        return self.task(name, where=f"{TASKS}/_archive", **fields)

    def test_without_the_key_the_stage_is_copied_and_the_name_has_its_cycle(self):
        self.schema["optional_fields"] = list(self.schema["optional_fields"]) + ["stage"]
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(self.schema, allow_unicode=True))
        new = self.created(self.task("review", stage="ready"))
        self.assertEqual(new.name, "review-2026-10.md")
        self.assertEqual(header_of(new)["stage"], "ready")

    def test_reset_empties_the_named_field(self):
        self.with_successor({"reset": ["stage"]})
        new = self.created(self.task("review", stage="ready"))
        self.assertEqual(new.name, "review-2026-10.md", "reset alone keeps the cycle in the name")
        head = header_of(new)
        self.assertIn("stage", head)
        self.assertIsNone(head["stage"])
        self.assertEqual(head["group"], "reviews")

    def test_plain_takes_the_predecessors_name_from_the_archive(self):
        self.with_successor({"name": "plain", "reset": ["stage"]})
        source = self.archived("review", stage="ready")
        new = self.created(source)
        self.assertEqual(new, self.tasks / "review.md")
        self.assertEqual(header_of(new)["id"], "TST-2")
        self.assertIsNone(header_of(new)["stage"])

    def test_plain_strips_the_id_the_archive_added(self):
        self.with_successor({"name": "plain"})
        new = self.created(self.archived("review-tst-1"))
        self.assertEqual(new.name, "review.md")

    def test_plain_refuses_a_live_source(self):
        self.with_successor({"name": "plain"})
        code, out, err = self.run_tool(self.task("review"))
        self.assertEqual(code, 1)
        self.assertIn("archive the closed task first", err)
        self.assertEqual(self.files(), ["review.md"])

    def test_plain_second_run_is_skipped_while_the_successor_lives(self):
        self.with_successor({"name": "plain"})
        source = self.archived("review")
        self.created(source)
        code, out, _ = self.run_tool(source)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("SKIP "), out)

    def test_plain_second_run_is_skipped_once_the_successor_is_archived_too(self):
        self.with_successor({"name": "plain"})
        source = self.archived("review")
        # The successor, made on 2026-09-29 and closed since, archived under its id.
        self.archived("review-tst-2", id="TST-2", created="2026-09-29", closed="2026-10-14")
        code, out, _ = self.run_tool(source)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("SKIP "), out)
        self.assertIn("the series went on already", out)
        self.assertEqual(self.files(), [])

    def test_plain_an_older_occurrence_in_the_archive_does_not_block(self):
        self.with_successor({"name": "plain"})
        self.archived("review-tst-0", id="TST-0", created="2026-07-01", closed="2026-08-14")
        new = self.created(self.archived("review"))
        self.assertEqual(new.name, "review.md")

if __name__ == "__main__":
    unittest.main()
