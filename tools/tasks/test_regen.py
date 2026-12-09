"""Tests for how regen.py reads a task header — run with `tools/py -m unittest tools/tasks/test_regen.py`.

Each test builds a throwaway repository: the neutral task contract pointed at one flat
scope root, an entity with a board and a tasks/ directory, and the registry index. What is
checked is the promise the pre-commit hook relies on: one broken header costs one task,
never the whole run — and a header ends at a line of its own, not at the first `---` in
the file.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TEMPLATE_TOOLS = HERE.parent
# The neutral contract and configurations the tests were written for: the neutral copy in tools/_neutral/
# keeps them, and the files beside the tools are this repository's own, which they read by default.
NEUTRAL_TOOLS = HERE.parents[1] / "tools" / "_neutral" / "tools"
NEUTRAL_SCHEMA = NEUTRAL_TOOLS / "tasks" / "schema.yaml"
sys.path.insert(0, str(HERE))
import regen  # noqa: E402
import regen_today  # noqa: E402
import serve  # noqa: E402
import task_header  # noqa: E402

import yaml  # noqa: E402

ENTITY = "context/projects/ALPHA"

STATUS = ("# Status\n\n| Stan | Pozycja | Piłka | Notatka |\n|---|---|---|---|\n\n"
          "## Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")


def task(task_id="TST-1", title='"Write the plan"', **fields) -> str:
    # `open` by default: a board gives a full row only to a task in progress or blocked, and
    # most tests here find a task on its board by the link in that row. What a board does
    # with a `todo` task is BoardSectionTest's.
    values = {"id": task_id, "title": title, "owner": "alice", "status": "open",
              "priority": "normal", "created": "2026-09-01", **fields}
    header = "".join(f"{k}: {v}\n" for k, v in values.items())
    return f"---\n{header}---\n\nBody.\n"


class RegenFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema["entity_roots"] = ["context/projects"]
        schema["departments"] = {"roots": []}
        schema.pop("template_example_entity", None)
        schema["id_prefix"] = "TST"
        self.schema_path = self.write("tools/tasks/schema.yaml",
                                      yaml.safe_dump(schema, allow_unicode=True))
        self.write("context/tasks/_index.md", "# Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        self.write(f"{ENTITY}/status.md", STATUS)
        self.write(f"{ENTITY}/tasks/good.md", task("TST-1", '"Good task"'))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def configure(self):
        regen.errors.clear()
        regen.REPORT_FOR = None
        regen.configure(self.root, self.schema_path)

    def collect(self) -> list[dict]:
        """collect_tasks() with its complaints kept off the test run's own output —
        they are in regen.errors for the test to read."""
        with redirect_stderr(io.StringIO()):
            return regen.collect_tasks()

    def run_main(self, *extra) -> tuple[int, str, str]:
        """The generator as the hook runs it — main(), exceptions left to propagate."""
        regen.errors.clear()
        out, err = io.StringIO(), io.StringIO()
        argv = sys.argv
        sys.argv = ["regen.py", "--root", str(self.root), "--schema", str(self.schema_path), *extra]
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = regen.main()
        finally:
            sys.argv = argv
        return code, out.getvalue(), err.getvalue()

    def index(self) -> str:
        return (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")


class ImpossibleDateTest(RegenFixture):
    def test_unquoted_impossible_date_drops_one_task_and_the_run_goes_on(self):
        self.write(f"{ENTITY}/tasks/bad.md", task("TST-2", '"Bad date"', created="2026-02-30"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn("`TST-1`", self.index())
        self.assertNotIn("`TST-2`", self.index())
        self.assertIn("(tasks/good.md)", (self.root / ENTITY / "status.md").read_text(encoding="utf-8"))
        self.assertIn(f"{ENTITY}/tasks/bad.md", err)
        self.assertIn("`created: 2026-02-30`", err)

    def test_unquoted_impossible_date_fails_a_strict_run_without_a_traceback(self):
        self.write(f"{ENTITY}/tasks/bad.md", task("TST-2", '"Bad date"', start="2026-04-31"))
        code, out, err = self.run_main("--check", "--strict")
        self.assertEqual(code, 1, out + err)
        self.assertIn("`start: 2026-04-31`", err)
        self.assertIn("1 live tasks", out)

    def test_quoted_impossible_date_is_a_validation_error(self):
        self.write(f"{ENTITY}/tasks/bad.md", task("TST-2", '"Bad date"', due='"2026-02-31"'))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertNotIn("`TST-2`", self.index())
        self.assertIn(f"{ENTITY}/tasks/bad.md", err)
        self.assertIn("`due: 2026-02-31`", err)

    def test_real_leap_day_passes_and_every_date_field_is_checked(self):
        self.write(f"{ENTITY}/tasks/leap.md", task("TST-2", '"Leap day"', start="2028-02-29"))
        self.write(f"{ENTITY}/tasks/closed.md",
                   task("TST-3", '"Closed on a day that is not"', status="done", closed="2026-13-01"))
        self.configure()
        ids = {t["id"] for t in self.collect()}
        self.assertEqual(ids, {"TST-1", "TST-2"})
        self.assertEqual(len(regen.errors), 1, regen.errors)
        self.assertIn("`closed: 2026-13-01`", regen.errors[0])

    def test_dates_still_render_as_written(self):
        self.write(f"{ENTITY}/tasks/window.md",
                   task("TST-2", '"Window"', start="2026-09-02", due='"2026-09-30"'))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn("| 2026-09-02 | 2026-09-30 |", self.index())


class HeaderDelimiterTest(RegenFixture):
    def test_title_with_three_dashes_is_read_whole(self):
        self.write(f"{ENTITY}/tasks/dashes.md", task("TST-2", '"Plan A --- plan B"'))
        self.configure()
        titles = {t["id"]: t["title"] for t in self.collect()}
        self.assertEqual(titles.get("TST-2"), "Plan A --- plan B", regen.errors)
        self.assertEqual(regen.errors, [])

    def test_dashes_at_the_start_of_a_header_line_do_not_close_it(self):
        text = ("---\nid: TST-2\ntitle: >-\n  Two plans\n  --- one of them wins\n"
                "owner: alice\nstatus: todo\npriority: normal\ncreated: 2026-09-01\n---\n\nBody.\n")
        self.write(f"{ENTITY}/tasks/folded.md", text)
        self.configure()
        titles = {t["id"]: t["title"] for t in self.collect()}
        self.assertEqual(titles.get("TST-2"), "Two plans --- one of them wins", regen.errors)

    def test_id_behind_a_title_with_dashes_counts_for_the_next_id(self):
        self.write(f"{ENTITY}/tasks/_archive/old.md",
                   '---\ntitle: "Old --- plan"\nid: TST-40\nowner: alice\nstatus: done\n'
                   "priority: normal\ncreated: 2026-01-01\nclosed: 2026-02-01\n---\n\nBody.\n")
        self.configure()
        self.assertEqual(regen.next_id(), "TST-41")

    def test_unterminated_header_is_one_error_not_a_crash(self):
        self.write(f"{ENTITY}/tasks/open-ended.md", "---\nid: TST-2\ntitle: \"No end\"\n")
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn(f"{ENTITY}/tasks/open-ended.md", err)
        self.assertIn("`TST-1`", self.index())

    def test_file_that_is_not_utf8_is_one_error_not_a_crash(self):
        path = self.root / ENTITY / "tasks" / "latin.md"
        path.write_bytes(task("TST-2", '"Za\u017c\u00f3\u0142\u0107"').encode("cp1250"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn(f"{ENTITY}/tasks/latin.md: cannot be read (UnicodeDecodeError)", err)
        self.assertIn("`TST-1`", self.index())
        self.configure()
        self.assertEqual(regen.next_id(), "TST-2")

    def test_view_strips_the_same_header_the_generator_reads(self):
        text = task("TST-2", '"Plan A --- plan B"')
        self.assertEqual(serve.strip_frontmatter(text), "Body.\n")


class BoardSectionTest(RegenFixture):
    """What an entity's board shows. The board is read in full on every entry into the
    entity, so only a task in progress or blocked gets a full row; every other live task is
    counted, in one line whose text the contract gives. Chosen by state, never by date."""

    def setUp(self):
        super().setUp()
        self.write(f"{ENTITY}/tasks/good.md", task("TST-1", '"Good task"', status="todo"))

    def section(self) -> str:
        text = (self.root / ENTITY / "status.md").read_text(encoding="utf-8")
        start = text.index(regen.AUTO_START) + len(regen.AUTO_START)
        return text[start:text.index(regen.AUTO_END)].strip("\n")

    def label(self, key: str) -> str:
        return yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))["labels"][key]

    def test_in_progress_and_blocked_get_a_row_and_todo_only_a_count(self):
        self.write(f"{ENTITY}/tasks/doing.md", task("TST-2", '"Doing"'))
        self.write(f"{ENTITY}/tasks/waiting.md",
                   task("TST-3", '"Waiting"', status="blocked", blocked_by="the client"))
        self.write(f"{ENTITY}/tasks/later.md", task("TST-4", '"Later"', status="todo"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        lines = self.section().split("\n")
        self.assertEqual(lines[:2], [self.label("status_table_header"), self.label("status_table_divider")])
        rows = [line for line in lines if line.startswith("| `")]
        self.assertEqual(len(rows), 2, lines)
        self.assertIn("(tasks/doing.md)", self.section())
        self.assertIn("(tasks/waiting.md)", self.section())
        for todo in ("good.md", "later.md", "`TST-1`", "`TST-4`"):
            self.assertNotIn(todo, self.section())
        self.assertEqual(lines[-2:], ["", self.label("status_rest_line").format(count=2)])
        # The board counts; the registry index still lists every live task.
        for tid in ("TST-1", "TST-2", "TST-3", "TST-4"):
            self.assertIn(f"`{tid}`", self.index())

    def test_the_state_decides_not_the_date(self):
        self.write(f"{ENTITY}/tasks/late.md",
                   task("TST-2", '"Late"', status="todo", start="2020-01-01", due="2020-01-31"))
        self.write(f"{ENTITY}/tasks/undated.md", task("TST-3", '"Undated"'))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertNotIn("late.md", self.section())
        self.assertIn("[Undated](tasks/undated.md) | Alice | — | — |", self.section())
        self.assertEqual(self.section().split("\n")[-1], self.label("status_rest_line").format(count=2))

    def test_a_board_of_todo_tasks_alone_is_the_count_alone(self):
        self.write(f"{ENTITY}/tasks/later.md", task("TST-2", '"Later"', status="todo"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.section(), self.label("status_rest_line").format(count=2))

    def test_a_board_with_no_live_task_keeps_the_empty_state(self):
        self.write(f"{ENTITY}/tasks/good.md",
                   task("TST-1", '"Good task"', status="done", closed="2026-09-02"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.section(), self.label("status_empty"))

    def test_the_section_is_the_same_on_any_day(self):
        self.write(f"{ENTITY}/tasks/late.md",
                   task("TST-2", '"Late"', status="todo", start="2026-09-01", due="2026-09-30"))
        self.write(f"{ENTITY}/tasks/doing.md", task("TST-3", '"Doing"', start="2026-09-01"))
        self.configure()
        tasks = self.collect()
        try:
            regen._run_date = "2026-09-15"
            inside = regen.render_status_section(tasks)
            regen._run_date = "2099-12-31"
            after = regen.render_status_section(tasks)
        finally:
            regen._run_date = None
        self.assertEqual(inside, after)

    def contract_without(self, text: str | None) -> str:
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        if text is None:
            del schema["labels"]["status_rest_line"]
        else:
            schema["labels"]["status_rest_line"] = text
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        return (self.root / ENTITY / "status.md").read_text(encoding="utf-8")

    def test_a_contract_without_the_line_stops_before_anything_is_written(self):
        board = self.contract_without(None)
        code, _, err = self.run_main()
        self.assertEqual(code, 2, err)
        self.assertIn("status_rest_line", err)
        self.assertEqual((self.root / ENTITY / "status.md").read_text(encoding="utf-8"), board)
        self.assertNotIn("`TST-1`", self.index())

    def test_a_line_without_the_count_stops_before_anything_is_written(self):
        board = self.contract_without("> Some tasks have no row here.")
        code, _, err = self.run_main()
        self.assertEqual(code, 2, err)
        self.assertIn("status_rest_line", err)
        self.assertIn("{count}", err)
        self.assertEqual((self.root / ENTITY / "status.md").read_text(encoding="utf-8"), board)

    # --- `board_row_statuses` (D5): which live states get a row, from the contract ----------

    def contract_rows(self, statuses, rest_line=True) -> str:
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        schema["board_row_statuses"] = statuses
        if not rest_line:
            del schema["labels"]["status_rest_line"]
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        return (self.root / ENTITY / "status.md").read_text(encoding="utf-8")

    def test_a_row_for_every_live_state_gives_every_task_a_row_and_needs_no_count_line(self):
        self.contract_rows(["todo", "open", "blocked"], rest_line=False)
        self.write(f"{ENTITY}/tasks/doing.md", task("TST-2", '"Doing"'))
        self.write(f"{ENTITY}/tasks/waiting.md",
                   task("TST-3", '"Waiting"', status="blocked", blocked_by="the client"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        lines = self.section().split("\n")
        rows = [line for line in lines if line.startswith("| `")]
        self.assertEqual(sorted(row.split("`")[1] for row in rows), ["TST-1", "TST-2", "TST-3"])
        self.assertIn("(tasks/good.md)", self.section())
        self.assertEqual(lines[-1], rows[-1], "no count line under the table")

    def test_a_live_state_without_a_row_still_needs_the_count_line(self):
        board = self.contract_rows(["todo", "open"], rest_line=False)
        code, _, err = self.run_main()
        self.assertEqual(code, 2, err)
        self.assertIn("status_rest_line", err)
        self.assertEqual((self.root / ENTITY / "status.md").read_text(encoding="utf-8"), board)

    def test_a_state_that_is_not_live_stops_naming_the_key(self):
        board = self.contract_rows(["open", "done"])
        code, out, err = self.run_main()
        self.assertEqual(code, 2, out + err)
        self.assertIn("board_row_statuses", err)
        self.assertEqual((self.root / ENTITY / "status.md").read_text(encoding="utf-8"), board)
        self.assertNotIn("`TST-1`", self.index())

    def test_the_contract_value_is_bound_and_without_it_the_default(self):
        self.contract_rows(["blocked", "todo"])
        self.configure()
        self.assertEqual(regen.BOARD_ROW_STATUSES, ("blocked", "todo"))
        self.contract_rows(None)
        self.configure()
        self.assertEqual(regen.BOARD_ROW_STATUSES, regen.DEFAULT_BOARD_ROW_STATUSES)
        self.assertEqual(regen.DEFAULT_BOARD_ROW_STATUSES, ("open", "blocked"))


class ExecutorTest(RegenFixture):
    """`executor` names the system the owner gave the work to — the software factory, say. Its
    values live in the contract's `executors` and nowhere else; the owner stays the person who
    answers for the result, so the report and the board keep the task as that person's."""

    HEADER = {"id": "TST-2", "title": "Given away", "owner": "alice", "status": "open",
              "priority": "normal", "created": "2026-09-01"}
    MARK = "· executor: {executor}"

    def setUp(self):
        super().setUp()
        self.neutral = self.schema_path.read_text(encoding="utf-8")
        self.contract = yaml.safe_load(self.neutral)
        self.contract["executors"] = ["fabryka"]
        self.contract["labels"]["index_executor_mark"] = self.MARK
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(self.contract, allow_unicode=True))

    # -- the rule, as every tool asks it ---------------------------------------------------

    def test_a_listed_executor_is_a_valid_header(self):
        self.assertEqual(task_header.problems(dict(self.HEADER, executor="fabryka"), self.contract), [])

    def test_an_unlisted_executor_is_named_with_the_allowed_values(self):
        found = task_header.problems(dict(self.HEADER, executor="robot"), self.contract)
        self.assertEqual(found, [(task_header.HEADER, "`executor: robot` is not one of ['fabryka']")])

    def test_an_empty_list_and_a_missing_list_allow_no_executor(self):
        for contract in (dict(self.contract, executors=[]),
                         {k: v for k, v in self.contract.items() if k != "executors"}):
            messages = [m for _k, m in task_header.problems(dict(self.HEADER, executor="fabryka"), contract)]
            self.assertEqual(len(messages), 1, messages)
            self.assertTrue(messages[0].startswith("`executor: fabryka` is not one of []"), messages)

    def test_a_cleared_field_is_no_executor(self):
        for cleared in ("", None):
            self.assertEqual(task_header.problems(dict(self.HEADER, executor=cleared), self.contract), [])

    def test_without_the_field_a_header_is_judged_as_before(self):
        bare = {k: v for k, v in self.contract.items() if k != "executors"}
        for header in (self.HEADER, dict(self.HEADER, status="nope"), dict(self.HEADER, owner="mallory")):
            self.assertEqual(task_header.problems(header, self.contract), task_header.problems(header, bare))

    # -- the generator ---------------------------------------------------------------------

    def test_a_task_given_to_a_listed_executor_is_indexed_and_stays_the_owners(self):
        self.write(f"{ENTITY}/tasks/given.md", task("TST-2", '"Given away"', executor="fabryka"))
        code, _, err = self.run_main("--strict")
        self.assertEqual(code, 0, err)
        self.assertNotIn("executor", err)
        row = next(line for line in self.index().splitlines() if line.startswith("| `TST-2`"))
        cells = [c.strip() for c in row.split("|")[1:-1]]
        self.assertEqual(len(cells), 8, row)
        self.assertEqual(cells[2], f"[Given away](../projects/ALPHA/tasks/given.md) {self.MARK.format(executor='fabryka')}")
        self.assertEqual(cells[3], "Alice")
        board = (self.root / ENTITY / "status.md").read_text(encoding="utf-8")
        self.assertIn("| [Given away](tasks/given.md) | Alice |", board)
        self.assertNotIn("fabryka", board)
        self.configure()
        tasks = self.collect()
        self.assertEqual({t["id"]: t["owner"] for t in tasks}["TST-2"], "alice")
        self.assertIn("TST-2", {t["id"] for t in regen_today.owned(tasks, "alice")})

    def test_an_unlisted_executor_is_refused_with_the_path_and_the_allowed_values(self):
        self.write(f"{ENTITY}/tasks/robot.md", task("TST-2", '"Given to a robot"', executor="robot"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn(f"{ENTITY}/tasks/robot.md: `executor: robot` is not one of ['fabryka']", err)
        self.assertIn("`TST-1`", self.index())
        self.assertNotIn("`TST-2`", self.index())
        code, out, err = self.run_main("--check", "--strict")
        self.assertEqual(code, 1, out + err)

    def test_a_task_without_the_field_renders_byte_identical(self):
        self.write(f"{ENTITY}/tasks/other.md", task("TST-3", '"Other"', status="blocked", blocked_by="the client",
                                                    start="2026-09-02", due="2026-09-30"))
        self.configure()
        with_field = regen.render_index(self.collect()), regen.render_status_section(self.collect())
        self.write("tools/tasks/schema.yaml", self.neutral)
        self.configure()
        before = regen.render_index(self.collect()), regen.render_status_section(self.collect())
        self.assertEqual(with_field, before)

    def test_a_contract_without_the_mark_shows_no_executor(self):
        del self.contract["labels"]["index_executor_mark"]
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(self.contract, allow_unicode=True))
        self.write(f"{ENTITY}/tasks/given.md", task("TST-2", '"Given away"', executor="fabryka"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn("| [Given away](../projects/ALPHA/tasks/given.md) | Alice |", self.index())
        self.assertNotIn("fabryka", self.index())

    def test_a_mark_with_a_placeholder_nobody_fills_stops_the_run(self):
        self.contract["labels"]["index_executor_mark"] = "· {owner}"
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(self.contract, allow_unicode=True))
        with self.assertRaises(SystemExit) as stopped:
            self.run_main()
        self.assertIn("index_executor_mark", str(stopped.exception.code))


class ReportForTest(RegenFixture):
    """--report-for prints the problems of the named files and nobody else's, while still
    checking — and counting — everything."""

    def test_only_the_named_files_are_reported_and_all_are_counted(self):
        self.write(f"{ENTITY}/tasks/mine.md", task("TST-2", '"Mine"', due='"2026-02-31"'))
        self.write(f"{ENTITY}/tasks/theirs.md", task("TST-3", '"Theirs"', status="waiting"))
        code, out, err = self.run_main("--check", "--strict", "--report-for", f"{ENTITY}/tasks/mine.md")
        self.assertEqual(code, 1, err)
        self.assertIn(f"{ENTITY}/tasks/mine.md: `due: 2026-02-31`", err)
        self.assertNotIn("theirs.md", err)
        self.assertIn("2 errors", out)

    def test_a_file_in_a_directory_the_contract_refuses_is_told_why(self):
        self.write(f"{ENTITY}/data/tasks/stray.md", task("TST-2", '"Stray"'))
        code, _, err = self.run_main("--check", "--report-for", f"{ENTITY}/data/tasks/stray.md")
        self.assertEqual(code, 0, err)
        self.assertIn(f"{ENTITY}/data/tasks: tasks/ directory somewhere the contract does not allow", err)

    def test_the_paths_can_come_from_a_file_or_standard_input(self):
        """The pre-commit hook hands the paths over on standard input: a commit of tens of thousands
        of paths outgrew the command line on 11.10 (LABS-754)."""
        self.write(f"{ENTITY}/tasks/mine.md", task("TST-2", '"Mine"', due='"2026-02-31"'))
        self.write(f"{ENTITY}/tasks/theirs.md", task("TST-3", '"Theirs"', status="waiting"))
        listing = self.root / "paths.txt"
        listing.write_bytes(f"{ENTITY}/tasks/mine.md\r\n\r\n".encode("utf-8"))
        code, _, err = self.run_main("--check", "--report-for-file", str(listing))
        self.assertIn(f"{ENTITY}/tasks/mine.md: `due: 2026-02-31`", err)
        self.assertNotIn("theirs.md", err)
        stdin = sys.stdin
        sys.stdin = io.TextIOWrapper(io.BytesIO(f"{ENTITY}/tasks/theirs.md\n".encode("utf-8")), encoding="utf-8")
        try:
            code, _, err = self.run_main("--check", "--report-for-file", "-")
        finally:
            sys.stdin = stdin
        self.assertIn("theirs.md", err)
        self.assertNotIn("mine.md", err)

    def test_a_clean_file_prints_nothing(self):
        self.write(f"{ENTITY}/tasks/theirs.md", task("TST-3", '"Theirs"', status="waiting"))
        code, _, err = self.run_main("--report-for", f"{ENTITY}/tasks/good.md")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")


class PorcelainTest(RegenFixture):
    def test_every_path_ends_with_a_bare_newline_on_every_platform(self):
        # Read as bytes, from a real process: in-process, stdout is a StringIO that never
        # translates. On Windows a text-mode \r\n left every path but the last one with a
        # \r that `git add` refuses, so the hook staged only the last rewritten file.
        proc = subprocess.run(
            [sys.executable, str(HERE / "regen.py"), "--porcelain",
             "--root", str(self.root), "--schema", str(self.schema_path)],
            capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, f"context/tasks/_index.md\n{ENTITY}/status.md\n".encode())


class StageTest(RegenFixture):
    """--stage on its own: regenerated from the git index, and written into it."""

    def git(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True,
                              encoding="utf-8", env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})

    def setUp(self):
        super().setUp()
        self.git("init", "-q")

    def test_the_index_is_regenerated_from_the_index_and_the_paths_end_with_a_bare_newline(self):
        self.git("add", "-A")
        # Written after `git add`, so the index does not have it: it must not be counted.
        self.write(f"{ENTITY}/tasks/unstaged.md", task("TST-2", '"Not in the index"'))
        proc = subprocess.run(
            [sys.executable, str(HERE / "regen.py"), "--stage",
             "--root", str(self.root), "--schema", str(self.schema_path)],
            capture_output=True, env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, f"context/tasks/_index.md\n{ENTITY}/status.md\n".encode())
        staged = self.git("show", ":context/tasks/_index.md").stdout
        self.assertIn("`TST-1`", staged)
        self.assertNotIn("`TST-2`", staged)
        self.assertIn("(tasks/good.md)", self.git("show", f":{ENTITY}/status.md").stdout)
        # The working tree is regenerated for the eye, with the unstaged task in it.
        self.assertIn("`TST-2`", (self.root / "context/tasks/_index.md").read_text(encoding="utf-8"))

    def test_a_file_git_refuses_to_stage_is_named_with_gits_words(self):
        self.configure()
        empty = self.root / "empty-snapshot"
        empty.mkdir()
        err = io.StringIO()
        with redirect_stderr(err):
            staged = regen.stage_files(empty, ["context/tasks/_index.md"], {})
        self.assertEqual(staged, [])
        self.assertIn("context/tasks/_index.md regenerated but could not be staged", err.getvalue())
        self.assertRegex(err.getvalue(), r"git: \S")

    def test_a_later_day_alone_does_not_rewrite_the_index(self):
        self.configure()
        self.assertIn("context/tasks/_index.md", regen.regenerate(regen.collect_tasks()))
        try:
            regen._run_date = "2099-12-31"
            self.configure()
            self.assertEqual(regen.regenerate(regen.collect_tasks()), [])
        finally:
            regen._run_date = None
        # A change in the tasks still moves the date along with it.
        self.write(f"{ENTITY}/tasks/second.md", task("TST-2", '"Second"'))
        try:
            regen._run_date = "2099-12-31"
            self.configure()
            self.assertIn("context/tasks/_index.md", regen.regenerate(regen.collect_tasks()))
        finally:
            regen._run_date = None
        self.assertIn("2099-12-31", (self.root / "context/tasks/_index.md").read_text(encoding="utf-8"))


class KeptSnapshotTest(RegenFixture):
    """--stage reads the index from a copy kept in the git directory between runs (cut 8 of
    example-department-8775): what each run finds there is exactly what the index holds, as a
    snapshot written afresh would have it, whatever happened to the index in between."""

    def git(self, *args, text=True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=text,
                              encoding="utf-8" if text else None,
                              env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})

    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.home = self.root / ".git" / regen.SNAPSHOT_KEPT

    def stage(self) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            [sys.executable, str(HERE / "regen.py"), "--stage",
             "--root", str(self.root), "--schema", str(self.schema_path)],
            capture_output=True, env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def record(self) -> dict:
        return json.loads((self.home / "files.json").read_text(encoding="utf-8"))["files"]

    def assert_copy_is_the_index(self):
        """Every file of the copy is in the record, every record entry is the index's entry
        for that path, every file holds that entry's object — and no folder is left empty."""
        record = self.record()
        tree = self.home / "tree"
        on_disk = {p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_file()}
        self.assertEqual(on_disk, set(record))
        entries = {}
        for line in self.git("ls-files", "--stage").stdout.splitlines():
            meta, path = line.split("\t", 1)
            mode, sha, _ = meta.split()
            entries[path] = [mode, sha]
        for path, entry in record.items():
            self.assertEqual(entries.get(path), entry, path)
            self.assertEqual((tree / path).read_bytes(),
                             self.git("cat-file", "blob", entry[1], text=False).stdout, path)
        for folder in tree.rglob("*"):
            if folder.is_dir():
                self.assertTrue(any(folder.iterdir()), f"{folder} left empty")

    def test_the_copy_is_kept_and_the_rewritten_files_leave_it(self):
        self.git("add", "-A")
        proc = self.stage()
        self.assertEqual(proc.stdout, f"context/tasks/_index.md\n{ENTITY}/status.md\n".encode())
        self.assert_copy_is_the_index()
        # What the run rewrote was staged; the next run writes it again from the index.
        self.assertNotIn("context/tasks/_index.md", self.record())
        self.assertIn(f"{ENTITY}/tasks/good.md", self.record())
        self.assertFalse((self.home / "lock").exists())

    def test_a_change_in_the_index_between_runs_reaches_the_copy(self):
        self.git("add", "-A")
        self.stage()
        # The only task leaves, another entity arrives with one of its own, and a task
        # changes in place: each kind of change the copy has to follow.
        self.git("rm", "-q", "--cached", f"{ENTITY}/tasks/good.md")
        (self.root / ENTITY / "tasks" / "good.md").unlink()
        self.write("context/projects/BETA/status.md", STATUS)
        self.write("context/projects/BETA/tasks/b.md", task("TST-5", '"Beta work"'))
        self.git("add", "-A")
        proc = self.stage()
        self.assertIn(b"context/projects/BETA/status.md", proc.stdout)
        staged = self.git("show", ":context/tasks/_index.md").stdout
        self.assertIn("`TST-5`", staged)
        self.assertNotIn("`TST-1`", staged)
        self.assert_copy_is_the_index()
        self.assertFalse((self.home / "tree" / ENTITY / "tasks").exists())

        self.write("context/projects/BETA/tasks/b.md", task("TST-5", '"Beta work, renamed"'))
        self.git("add", "-A")
        self.stage()
        self.assertIn("Beta work, renamed", self.git("show", ":context/projects/BETA/status.md").stdout)
        self.assert_copy_is_the_index()

    def test_a_copy_without_a_record_is_written_afresh(self):
        self.git("add", "-A")
        self.stage()
        stray = self.home / "tree" / ENTITY / "tasks" / "stray.md"
        stray.write_text(task("TST-9", '"Never in the index"'), encoding="utf-8")
        (self.home / "files.json").write_text("{", encoding="utf-8")
        self.stage()
        self.assertNotIn("`TST-9`", self.git("show", ":context/tasks/_index.md").stdout)
        self.assertFalse(stray.exists())
        self.assert_copy_is_the_index()

    def test_a_copy_another_run_holds_is_left_alone_and_a_temporary_one_used(self):
        (self.home / "lock").mkdir(parents=True)
        self.git("add", "-A")
        proc = self.stage()
        self.assertEqual(proc.stdout, f"context/tasks/_index.md\n{ENTITY}/status.md\n".encode())
        self.assertIn("`TST-1`", self.git("show", ":context/tasks/_index.md").stdout)
        self.assertFalse((self.home / "files.json").exists())
        self.assertTrue((self.home / "lock").exists())

    def test_a_copy_that_cannot_be_brought_up_gives_way_to_a_temporary_one(self):
        # On Windows a file the virus scanner still holds cannot be removed: the run must not
        # lose its snapshot over it, and nothing of the half-updated copy is trusted later.
        self.git("add", "-A")
        self.stage()
        self.write(f"{ENTITY}/tasks/good.md", task("TST-1", '"Good task, changed"'))
        self.git("add", "-A")
        self.configure()
        entries = regen.index_entries()

        def refuse(*_args, **_kwargs):
            raise PermissionError("held by the virus scanner")

        with mock.patch.object(regen, "_remove_file", refuse), mock.patch.object(regen, "_empty", refuse):
            snapshot = regen.open_snapshot(regen.read_by_generator(entries), entries, prefix="regen-test-")
        try:
            self.assertNotEqual(snapshot.root, self.home / "tree")
            self.assertIn("Good task, changed",
                          (snapshot.root / ENTITY / "tasks" / "good.md").read_text(encoding="utf-8"))
        finally:
            snapshot.close()
        self.assertFalse(snapshot.root.exists())
        self.assertFalse((self.home / "lock").exists())
        self.assertFalse((self.home / "files.json").exists())
        self.stage()
        self.assert_copy_is_the_index()

    def test_a_lock_left_by_a_run_that_died_is_taken_over(self):
        lock = self.home / "lock"
        lock.mkdir(parents=True)
        old = regen.time.time() - regen.SNAPSHOT_LOCK_STALE - 60
        os.utime(lock, (old, old))
        self.git("add", "-A")
        self.stage()
        self.assert_copy_is_the_index()
        self.assertFalse(lock.exists())


class VerifyTest(RegenFixture):
    """--verify after the fact: a commit whose generated files were not regenerated — a
    station without the hook, --no-verify, a rebase — is told apart from one that was."""

    def git(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})

    def verify(self, *extra) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(HERE / "regen.py"), "--verify",
             "--root", str(self.root), "--schema", str(self.schema_path), *extra],
            capture_output=True, env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})

    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.configure()
        regen.regenerate(self.collect())
        self.git("add", "-A")
        self.git("commit", "-qm", "regenerated", "--no-verify")

    def test_a_regenerated_commit_is_in_step(self):
        proc = self.verify()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, b"")

    def test_a_task_committed_without_regeneration_names_the_index_and_the_board(self):
        self.write(f"{ENTITY}/tasks/second.md", task("TST-2", '"Second"'))
        self.git("add", "-A")
        self.git("commit", "-qm", "task without the hook", "--no-verify")
        proc = self.verify()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(proc.stdout, f"context/tasks/_index.md\n{ENTITY}/status.md\n".encode())
        # The older commit is still in step, and nothing was written anywhere.
        self.assertEqual(self.verify("--ref", "HEAD~1").returncode, 0)
        self.assertEqual(self.git("status", "--porcelain").stdout, "")

    def test_work_in_progress_does_not_count(self):
        # Somebody else's task, not committed: the commit is what is checked.
        self.write(f"{ENTITY}/tasks/theirs.md", task("TST-3", '"Theirs"'))
        self.assertEqual(self.verify().returncode, 0)

    def test_a_later_day_alone_is_no_difference(self):
        try:
            regen._run_date = "2099-12-31"
            self.configure()
            stale = regen.verify("HEAD", self.schema_path)
        finally:
            regen._run_date = None
        self.assertEqual(stale, [])

    def test_a_commit_that_cannot_be_read_is_not_taken_for_one_in_step(self):
        proc = self.verify("--ref", "no-such-commit")
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"could not check no-such-commit", proc.stderr)


# Headers with one problem each, as a person or an agent would get them wrong. Written into
# the registry directory, which both the generator and the linter read in every run.
BROKEN = {
    "no-owner": task("TST-11").replace("owner: alice\n", ""),
    "stranger": task("TST-12", owner="mallory"),
    "odd-status": task("TST-13", status="waiting"),
    "blocked": task("TST-14", status="blocked"),
    "done-undated": task("TST-15", status="done"),
    "sprint": task("TST-16", sprint="S12"),
    "dotted-date": task("TST-17", due="15.09.2026"),
    "impossible": task("TST-18", created="2026-02-30"),
    "impossible-quoted": task("TST-19", start='"2026-04-31"'),
    "inverted": task("TST-20", start="2026-09-10", due="2026-09-01"),
    "foreign-id": task("OTHER-3"),
    "unterminated": "---\nid: TST-21\ntitle: \"No end\"\n",
    "no-header": "Just a note.\n",
    "broken-yaml": task("TST-22", title='"Open quote'),
    # The neutral contract lists no executor, so every value of the field is one it does not know.
    "foreign-executor": task("TST-23", executor="robot"),
}


class SameVerdictTest(RegenFixture):
    """The generator and the linter read a task header through one module, so they refuse
    the same headers for the same reasons, in the same words."""

    def setUp(self):
        super().setUp()
        lint_cfg = yaml.safe_load((NEUTRAL_TOOLS / "context-lint" / "config.yaml")
                                  .read_text(encoding="utf-8"))
        lint_cfg["scan_roots"] = []
        self.write("tools/context-lint/config.yaml", yaml.safe_dump(lint_cfg, allow_unicode=True))
        for name, text in BROKEN.items():
            self.write(f"context/tasks/{name}.md", text)

    def test_linter_flags_exactly_what_the_generator_refuses(self):
        self.configure()
        indexed = {t["path"].stem for t in self.collect()}
        by_generator: dict[str, set[str]] = {}
        for line in regen.errors:
            path, message = line.split(": ", 1)
            by_generator.setdefault(Path(path).stem, set()).add(message)

        out = subprocess.run(
            [sys.executable, str(TEMPLATE_TOOLS / "context-lint" / "lint.py"), "--json",
             "--root", str(self.root), "--config", str(self.root / "tools/context-lint/config.yaml")],
            capture_output=True, text=True, encoding="utf-8")
        by_linter: dict[str, set[str]] = {}
        for f in json.loads(out.stdout)["findings"]:
            if f["check"] in ("task-header", "task-window") and f["path"].startswith("context/tasks/"):
                by_linter.setdefault(Path(f["path"]).stem, set()).add(f["message"])

        self.assertEqual(indexed & set(BROKEN), set(), "a broken header entered the index")
        self.assertEqual(set(by_generator), set(BROKEN))
        self.assertEqual(by_linter, by_generator)


@unittest.skipIf(all(shutil.which(n) is None for n in ("python3", "python", "py")),
                 "the hook starts Python through tools/py, which finds no interpreter here")
class HookTest(unittest.TestCase):
    """The foundation's pre-commit hook on a real commit, in a repository laid out like one
    made from the template: the tools at the root, the neutral contract beside them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        for name in ("regen.py", "layout.py", "task_header.py"):
            self.copy(TEMPLATE_TOOLS / "tasks" / name, f"tools/tasks/{name}")
        self.copy(NEUTRAL_SCHEMA, "tools/tasks/schema.yaml")
        for hook in ("pre-commit", "post-commit"):
            self.copy(TEMPLATE_TOOLS / "hooks" / hook, f"tools/hooks/{hook}")
        # The hook starts Python through tools/py, with the bundled packages beside it;
        # without them it reports "no usable Python" and steps aside.
        self.copy(TEMPLATE_TOOLS / "py", "tools/py")
        shutil.copytree(TEMPLATE_TOOLS / "_vendor", self.root / "tools" / "_vendor",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.write("context/tasks/_index.md", "# Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        # Somebody else's broken task, already in the repository before this commit.
        self.write("context/tasks/theirs.md", task("REPO-1", '"Theirs"', status="waiting"))
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "init", "--no-verify")
        for name in ("pre-commit", "post-commit"):
            hook = self.root / ".git" / "hooks" / name
            source = self.root / "tools" / "hooks" / name
            source.chmod(0o755)
            # Installed as a symlink, or a copy where Windows without developer mode refuses
            # one. Symlink-only, these tests never ran on the one platform where Python ends
            # its lines differently.
            try:
                hook.symlink_to(source)
            except OSError:
                shutil.copy2(source, hook)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def copy(self, source: Path, rel: str):
        (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, self.root / rel)

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})

    def test_commit_shows_its_own_broken_task_and_goes_through(self):
        self.write("context/tasks/mine.md", task("REPO-2", '"Mine"', created="2026-02-30"))
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.git("add", "context/tasks/mine.md", "context/tasks/fine.md")
        proc = self.git("commit", "-m", "two tasks")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("context/tasks/mine.md: `created: 2026-02-30` is not a date in the calendar",
                      proc.stderr)
        self.assertNotIn("theirs.md", proc.stderr)
        self.assertNotIn("fine.md", proc.stderr)
        index = (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")
        self.assertIn("`REPO-3`", index)
        self.assertNotIn("`REPO-2`", index)
        # The rewritten index went into the same commit.
        shown = self.git("show", "--name-only", "--format=", "HEAD").stdout.split()
        self.assertIn("context/tasks/_index.md", shown)

    def flat_layout(self, *entities: str) -> None:
        """A flat root holding these entities, each with a board, committed as it stands."""
        schema = yaml.safe_load((self.root / "tools/tasks/schema.yaml").read_text(encoding="utf-8"))
        schema["entity_roots"] = ["context/projects"]
        schema["departments"] = {"roots": []}
        schema.pop("template_example_entity", None)
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        for entity in entities:
            self.write(f"context/projects/{entity}/status.md", STATUS)
        self.git("add", "-A")
        self.git("commit", "-qm", "layout", "--no-verify")

    def commit(self, *paths: str) -> subprocess.CompletedProcess:
        self.git("add", *paths)
        proc = self.git("commit", "-m", "work")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def shown(self) -> list[str]:
        return self.git("-c", "core.quotePath=false", "show", "--name-only", "--format=", "HEAD").stdout.split()

    def test_moving_a_task_between_entities_regenerates_the_registry(self):
        # Two entities, so a task has somewhere to move to.
        self.flat_layout("ALPHA", "BETA")
        self.write("context/projects/ALPHA/tasks/plan.md", task("REPO-3", '"Plan"'))
        self.git("add", "-A")
        first = self.git("commit", "-m", "a task in ALPHA")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn("(tasks/plan.md)", self.board("ALPHA"))

        (self.root / "context/projects/BETA/tasks").mkdir()
        moved = self.git("mv", "context/projects/ALPHA/tasks/plan.md", "context/projects/BETA/tasks/plan.md")
        self.assertEqual(moved.returncode, 0, moved.stderr)
        proc = self.git("commit", "-m", "the task moves to BETA")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        index = (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")
        self.assertIn("`context/projects/BETA/tasks/plan.md`", index)
        self.assertNotIn("ALPHA/tasks/plan.md", index)
        self.assertIn("(tasks/plan.md)", self.board("BETA"))
        self.assertNotIn("plan.md", self.board("ALPHA"))
        # All three rewritten files ride with the commit, not only the last one printed.
        shown = self.git("show", "--name-only", "--format=", "HEAD").stdout.split()
        for path in ("context/tasks/_index.md", "context/projects/ALPHA/status.md",
                     "context/projects/BETA/status.md"):
            self.assertIn(path, shown)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout, "")

    def board(self, entity: str) -> str:
        return (self.root / f"context/projects/{entity}/status.md").read_text(encoding="utf-8")

    def test_a_clean_commit_prints_no_problem(self):
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.git("add", "context/tasks/fine.md")
        proc = self.git("commit", "-m", "one task")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("[!]", proc.stderr)

    # --- the working tree is shared: what another session has there stays out -------------

    INDEX = "context/tasks/_index.md"

    def test_somebody_elses_untracked_task_stays_out_of_the_committed_index(self):
        self.write("context/tasks/foreign.md", task("REPO-7", '"Foreign"'))
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.commit("context/tasks/fine.md")
        committed = self.git("show", f"HEAD:{self.INDEX}").stdout
        self.assertIn("`REPO-3`", committed)
        # Committed, the row would point at a file no other clone has.
        self.assertNotIn("`REPO-7`", committed)
        # The working tree still shows the whole picture, work in progress included.
        self.assertIn("`REPO-7`", (self.root / self.INDEX).read_text(encoding="utf-8"))
        self.assertEqual(self.status("context/tasks/foreign.md"), "?? context/tasks/foreign.md\n")

    def test_somebody_elses_new_entity_board_stays_out_of_the_commit(self):
        self.flat_layout("ALPHA")
        self.write("context/projects/GAMMA/status.md", STATUS)
        self.write("context/projects/GAMMA/tasks/theirs.md", task("REPO-8", '"Theirs in GAMMA"'))
        self.write("context/projects/ALPHA/tasks/plan.md", task("REPO-3", '"Plan"'))
        self.commit("context/projects/ALPHA/tasks/plan.md")
        shown = self.shown()
        self.assertIn("context/projects/ALPHA/status.md", shown)
        self.assertNotIn("context/projects/GAMMA/status.md", shown)
        self.assertEqual(self.status("context/projects/GAMMA"), "?? context/projects/GAMMA/\n")

    def test_somebody_elses_unstaged_line_in_a_board_stays_out_of_the_commit(self):
        self.flat_layout("ALPHA")
        board = self.root / "context/projects/ALPHA/status.md"
        board.write_text(STATUS.replace("|---|---|---|---|\n",
                                        "|---|---|---|---|\n| 🔴 | Printer proofs | Printer Ltd | |\n"),
                         encoding="utf-8")
        self.write("context/projects/ALPHA/tasks/plan.md", task("REPO-3", '"Plan"'))
        self.commit("context/projects/ALPHA/tasks/plan.md")
        committed = self.git("show", "HEAD:context/projects/ALPHA/status.md").stdout
        # The board in the commit is brought up to date — the old hook left it out, stale —
        # and it does not carry the line nobody staged.
        self.assertIn("(tasks/plan.md)", committed)
        self.assertNotIn("Printer proofs", committed)
        on_disk = board.read_text(encoding="utf-8")
        self.assertIn("(tasks/plan.md)", on_disk)
        self.assertIn("Printer proofs", on_disk)
        self.assertEqual(self.status("context/projects/ALPHA/status.md"),
                         " M context/projects/ALPHA/status.md\n")

    def test_an_index_left_unstaged_by_the_old_hook_rides_with_the_next_commit(self):
        # A task committed, its index regenerated on disk only: what the old hook left behind
        # on Windows, where it staged the last rewritten file alone. It then refused that
        # index on every later commit, as somebody else's work in progress.
        self.write("context/tasks/early.md", task("REPO-2", '"Early"'))
        self.git("add", "context/tasks/early.md")
        self.git("commit", "-qm", "early", "--no-verify")
        self.regenerate_working_tree()
        self.assertEqual(self.status(self.INDEX), f" M {self.INDEX}\n")
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.commit("context/tasks/fine.md")
        committed = self.git("show", f"HEAD:{self.INDEX}").stdout
        self.assertIn("`REPO-2`", committed)
        self.assertIn("`REPO-3`", committed)
        self.assertEqual(self.status(self.INDEX), "")

    def test_a_task_in_an_entity_named_with_a_polish_letter_regenerates_its_board(self):
        # git quotes such a path by default, and a quoted path never matched the pattern.
        self.flat_layout("ŁÓDŹ")
        self.write("context/projects/ŁÓDŹ/tasks/plan.md", task("REPO-3", '"Plan"'))
        self.commit("context/projects/ŁÓDŹ/tasks/plan.md")
        self.assertIn("(tasks/plan.md)", self.git("show", "HEAD:context/projects/ŁÓDŹ/status.md").stdout)
        self.assertIn("`REPO-3`", self.git("show", f"HEAD:{self.INDEX}").stdout)

    def regenerate_working_tree(self) -> None:
        """What a session running the generator by hand leaves on disk — nothing staged."""
        subprocess.run([sys.executable, str(HERE / "regen.py"), "--root", str(self.root),
                        "--schema", str(self.root / "tools/tasks/schema.yaml")],
                       capture_output=True, check=True)

    def test_a_board_committed_alone_does_not_carry_somebody_elses_task(self):
        # The board on disk shows another session's task in progress; the commit that follows
        # carries only the board, with a row written by hand at session close.
        self.flat_layout("ALPHA")
        self.write("context/projects/ALPHA/tasks/theirs.md", task("REPO-7", '"Theirs"'))
        self.write("context/projects/ALPHA/tasks/plan.md", task("REPO-3", '"Plan"'))
        self.commit("context/projects/ALPHA/tasks/plan.md")
        board = self.root / "context/projects/ALPHA/status.md"
        self.assertIn("(tasks/theirs.md)", board.read_text(encoding="utf-8"))
        board.write_text(board.read_text(encoding="utf-8").replace(
            "|---|---|---|---|\n", "|---|---|---|---|\n| 🟢 | Session closed | — | |\n", 1),
            encoding="utf-8")
        self.commit("context/projects/ALPHA/status.md")
        committed = self.git("show", "HEAD:context/projects/ALPHA/status.md").stdout
        self.assertIn("Session closed", committed)
        self.assertIn("(tasks/plan.md)", committed)
        self.assertNotIn("theirs.md", committed)

    def age_the_committed_index(self) -> None:
        """HEAD's registry index as a run on another day left it: the footer's date."""
        index = self.root / self.INDEX
        lines = index.read_text(encoding="utf-8").split("\n")
        footer = max(i for i, line in enumerate(lines) if regen.ISO_DATE.search(line))
        lines[footer] = regen.ISO_DATE.sub("2000-01-01", lines[footer])
        index.write_text("\n".join(lines), encoding="utf-8")
        self.git("add", self.INDEX)
        self.git("commit", "-qm", "an index from another day", "--no-verify")

    def test_a_board_committed_alone_on_another_day_leaves_the_index_alone(self):
        self.flat_layout("ALPHA")
        self.write("context/projects/ALPHA/tasks/plan.md", task("REPO-3", '"Plan"'))
        self.commit("context/projects/ALPHA/tasks/plan.md")
        self.age_the_committed_index()
        board = self.root / "context/projects/ALPHA/status.md"
        board.write_text(board.read_text(encoding="utf-8").replace(
            "|---|---|---|---|\n", "|---|---|---|---|\n| 🟢 | Session closed | — | |\n", 1),
            encoding="utf-8")
        self.commit("context/projects/ALPHA/status.md")
        self.assertEqual(self.shown(), ["context/projects/ALPHA/status.md"])

    def assert_commit_records_nothing(self) -> None:
        self.git("add", self.INDEX)
        proc = self.git("commit", "-m", "the registry index")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("so this commit records nothing", proc.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}").stdout,
                         self.git("rev-parse", "HEAD~1^{tree}").stdout)

    def test_a_commit_left_with_nothing_but_somebody_elses_work_is_named(self):
        self.write("context/tasks/foreign.md", task("REPO-7", '"Foreign"'))
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.commit("context/tasks/fine.md")
        # The index on disk differs from HEAD by the foreign row alone.
        self.assert_commit_records_nothing()

    def test_the_same_holds_when_the_committed_index_is_from_another_day(self):
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.commit("context/tasks/fine.md")
        self.age_the_committed_index()
        self.write("context/tasks/foreign.md", task("REPO-7", '"Foreign"'))
        self.regenerate_working_tree()
        self.assert_commit_records_nothing()

    def test_a_reword_goes_through(self):
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.commit("context/tasks/fine.md")
        self.write("context/tasks/foreign.md", task("REPO-7", '"Foreign"'))
        self.regenerate_working_tree()
        self.git("add", self.INDEX)
        proc = self.git("commit", "--amend", "-m", "reworded")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.git("log", "-1", "--format=%s").stdout.strip(), "reworded")
        self.assertNotIn("`REPO-7`", self.git("show", f"HEAD:{self.INDEX}").stdout)

    def test_an_index_marked_assume_unchanged_is_still_staged_and_keeps_its_bit(self):
        self.git("update-index", "--assume-unchanged", self.INDEX)
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.commit("context/tasks/fine.md")
        self.assertIn("`REPO-3`", self.git("show", f"HEAD:{self.INDEX}").stdout)
        self.assertTrue(self.git("ls-files", "-v", self.INDEX).stdout.startswith("h "))

    def test_ignore_stat_does_not_keep_the_second_task_out(self):
        # core.ignoreStat marks every file git adds as assume-unchanged.
        self.git("config", "core.ignoreStat", "true")
        self.write("context/tasks/first.md", task("REPO-3", '"First"'))
        self.commit("context/tasks/first.md")
        self.write("context/tasks/second.md", task("REPO-4", '"Second"'))
        self.commit("context/tasks/second.md")
        self.assertIn("`REPO-4`", self.git("show", f"HEAD:{self.INDEX}").stdout)

    def test_an_index_with_the_skip_worktree_bit_is_staged_and_keeps_it(self):
        self.git("update-index", "--skip-worktree", self.INDEX)
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.commit("context/tasks/fine.md")
        self.assertIn("`REPO-3`", self.git("show", f"HEAD:{self.INDEX}").stdout)
        self.assertTrue(self.git("ls-files", "-v", self.INDEX).stdout.startswith("S "))

    def test_a_board_with_crlf_in_the_index_is_staged_as_git_add_would_stage_it(self):
        # git keeps CRLF in a file whose indexed version already has it; an object put
        # together by hand normalised it to LF on every station with core.autocrlf=true.
        self.flat_layout("ALPHA")
        board = "context/projects/ALPHA/status.md"
        (self.root / board).write_bytes(STATUS.replace("\n", "\r\n").encode("utf-8"))
        self.git("-c", "core.autocrlf=false", "add", board)
        self.git("commit", "-qm", "a board with CRLF", "--no-verify")
        self.write("context/projects/ALPHA/tasks/plan.md", task("REPO-3", '"Plan"'))
        self.git("add", "context/projects/ALPHA/tasks/plan.md")
        proc = self.git("-c", "core.autocrlf=true", "commit", "-m", "a task")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # What `git add` stores for the regenerated board on disk, into a scratch index.
        scratch = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull,
                   "GIT_INDEX_FILE": str(self.root / ".git" / "scratch-index")}
        subprocess.run(["git", "read-tree", "HEAD^"], cwd=self.root, env=scratch, check=True)
        subprocess.run(["git", "-c", "core.autocrlf=true", "-c", "core.safecrlf=false", "add", board],
                       cwd=self.root, env=scratch, check=True)
        by_git_add = subprocess.run(["git", "rev-parse", f":{board}"], cwd=self.root, env=scratch,
                                    check=True, capture_output=True, text=True, encoding="utf-8").stdout
        self.assertEqual(self.git("rev-parse", f"HEAD:{board}").stdout, by_git_add)
        self.assertIn("(tasks/plan.md)", self.git("show", f"HEAD:{board}").stdout)

    def test_an_entry_with_the_skip_worktree_bit_does_not_stop_the_regeneration(self):
        self.write("context/tasks/early.md", task("REPO-2", '"Early"'))
        self.git("add", "context/tasks/early.md")
        self.git("commit", "-qm", "early", "--no-verify")
        self.git("update-index", "--skip-worktree", "context/tasks/early.md")
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.commit("context/tasks/fine.md")
        committed = self.git("show", f"HEAD:{self.INDEX}").stdout
        self.assertIn("`REPO-2`", committed)
        self.assertIn("`REPO-3`", committed)

    def test_a_board_left_out_of_the_commit_is_named(self):
        self.flat_layout("ALPHA")
        self.write("context/projects/DELTA/status.md", STATUS)
        self.write("context/projects/DELTA/tasks/mine.md", task("REPO-3", '"Mine"'))
        proc = self.commit("context/projects/DELTA/tasks/mine.md")
        self.assertIn("context/projects/DELTA/status.md: not in this commit", proc.stderr)
        self.assertNotIn("context/projects/DELTA/status.md", self.shown())

    def test_a_department_marker_left_out_of_the_commit_is_named(self):
        # One valid task in the repository, so the generator does not take the commit for
        # one run against the wrong contract (theirs.md, the only other task, is broken).
        self.write("context/tasks/early.md", task("REPO-2", '"Early"'))
        self.git("add", "context/tasks/early.md")
        self.git("commit", "-qm", "early", "--no-verify")
        self.write("departments/SALES/box.yaml", "{}\n")
        self.write("departments/SALES/tasks/mine.md", task("REPO-3", '"Mine"'))
        proc = self.commit("departments/SALES/tasks/mine.md")
        self.assertIn("departments/SALES/box.yaml: not in this commit", proc.stderr)

    def test_a_department_marker_change_left_out_of_the_commit_is_named(self):
        # The marker is tracked; the collection the task lives in is declared only on disk.
        self.write("context/tasks/early.md", task("REPO-2", '"Early"'))
        self.write("departments/SALES/box.yaml", "{}\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "a department", "--no-verify")
        self.write("departments/SALES/box.yaml", "collections:\n  customers:\n    shape: folder\n")
        self.write("departments/SALES/customers/ACME/tasks/mine.md", task("REPO-3", '"Mine"'))
        proc = self.commit("departments/SALES/customers/ACME/tasks/mine.md")
        self.assertIn("departments/SALES/box.yaml: its unstaged change is not in this commit",
                      proc.stderr)

    def test_a_readme_in_a_tasks_directory_is_not_taken_for_a_task(self):
        self.write("context/tasks/early.md", task("REPO-2", '"Early"'))  # see the test above
        self.flat_layout("ALPHA")
        self.write("context/projects/DELTA/status.md", STATUS)
        self.write("context/projects/DELTA/tasks/README.md", "# What lives here\n")
        proc = self.commit("context/projects/DELTA/tasks/README.md")
        self.assertNotIn("DELTA/status.md: not in this commit", proc.stderr)

    # --- a commit that names its paths: the hook runs on a temporary index ------------------

    def commit_fine_task_by_path(self) -> subprocess.CompletedProcess:
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.git("add", "context/tasks/fine.md")
        proc = self.git("commit", "-m", "one task", "--", "context/tasks/fine.md")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def status(self, *paths) -> str:
        return self.git("status", "--porcelain", "--", *paths).stdout

    def record(self) -> Path:
        return self.root / self.git("rev-parse", "--git-path", "pre-commit-trees").stdout.strip()

    def test_a_commit_naming_its_paths_leaves_the_regenerated_index_in_the_index(self):
        self.commit_fine_task_by_path()
        self.assertIn("`REPO-3`", self.git("show", f"HEAD:{self.INDEX}").stdout)
        # Without the post-commit hook the index kept the version from before the commit
        # (`MM`), and the next commit without paths would have reverted the index file.
        self.assertEqual(self.status(self.INDEX), "")
        self.assertFalse(self.record().exists())

    def test_an_index_file_gone_from_the_index_but_committed_is_brought_up_to_the_commit(self):
        # An earlier commit left the registry index out of the real index while HEAD holds it
        # and the disk has it (`D ` and `??`), so the next commit without paths would delete it.
        self.git("rm", "-q", "--cached", "--", self.INDEX)
        proc = self.commit_fine_task_by_path()
        self.assertIn("`REPO-3`", self.git("show", f"HEAD:{self.INDEX}").stdout)
        self.assertEqual(self.status(self.INDEX), "")
        self.assertNotIn("third version", proc.stderr)

    def test_somebody_elses_staged_file_stays_staged_and_out_of_the_commit(self):
        self.write("notes.md", "another session's work\n")
        self.git("add", "notes.md")
        self.commit_fine_task_by_path()
        shown = self.git("show", "--name-only", "--format=", "HEAD").stdout.split()
        self.assertNotIn("notes.md", shown)
        self.assertEqual(self.status("notes.md"), "A  notes.md\n")

    def test_a_third_version_staged_on_purpose_is_left_alone_and_named(self):
        # Somebody staged their own version of the index and put the file on disk back as it
        # was, so the hook finds it clean and regenerates it.
        committed = (self.root / self.INDEX).read_bytes()
        self.write(self.INDEX, "# Tasks, staged by hand\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        self.git("add", self.INDEX)
        staged = self.git("rev-parse", f":{self.INDEX}").stdout.strip()
        (self.root / self.INDEX).write_bytes(committed)
        proc = self.commit_fine_task_by_path()
        self.assertIn("`REPO-3`", self.git("show", f"HEAD:{self.INDEX}").stdout)
        self.assertEqual(self.git("rev-parse", f":{self.INDEX}").stdout.strip(), staged)
        self.assertIn(self.INDEX, proc.stderr)

    def test_a_record_left_by_another_commit_is_dropped_unread(self):
        # The index holds a version of notes.md somebody staged on purpose. A record left by a
        # commit aborted after its pre-commit hook ran claims notes.md went from that version
        # to another one; read against this commit, it would reset notes.md to HEAD.
        self.write("notes.md", "v1\n")
        self.git("add", "notes.md")
        self.git("commit", "-qm", "notes", "--no-verify")
        self.write("notes.md", "staged on purpose\n")
        self.git("add", "notes.md")
        staged = self.git("rev-parse", ":notes.md").stdout.strip()
        other = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.root,
                               input=b"something else\n", capture_output=True, check=True
                               ).stdout.decode("ascii").strip()
        env = {**os.environ, "GIT_INDEX_FILE": str(self.root / ".git" / "scratch-index")}
        trees = []
        for blob in (staged, other):
            subprocess.run(["git", "read-tree", "HEAD"], cwd=self.root, env=env, check=True)
            subprocess.run(["git", "update-index", "--cacheinfo", f"100644,{blob},notes.md"],
                           cwd=self.root, env=env, check=True)
            trees.append(subprocess.run(["git", "write-tree"], cwd=self.root, env=env, check=True,
                                        capture_output=True, text=True, encoding="utf-8").stdout.strip())
        self.record().write_text(" ".join(trees) + "\n", encoding="utf-8", newline="\n")
        self.write("context/tasks/fine.md", task("REPO-3", '"Fine"'))
        self.git("add", "context/tasks/fine.md")
        proc = self.git("commit", "-m", "one task", "--no-verify", "--", "context/tasks/fine.md")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(self.record().exists())
        self.assertEqual(self.git("rev-parse", ":notes.md").stdout.strip(), staged)


# A field validator of the contract (`field_validators`), as an instance would write one:
# `remind` holds an ISO date. The module lives in the repository, so the commit holds its
# own version of it.
REMIND_MODULE = "tools/acme/remind.py"
REMIND_CODE = ("import re\n\n\ndef remind_errors(value, settings):\n"
               "    if not re.fullmatch(r'\\d{4}-\\d{2}-\\d{2}', str(value)):\n"
               "        return [f'`{value}` is not an ISO date']\n    return []\n")
BROKEN_REMIND_CODE = "raise RuntimeError('half-edited')\n"


class ValidatorFixture(RegenFixture):
    def git(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})

    def regen_cli(self, *args) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(HERE / "regen.py"), *args,
             "--root", str(self.root), "--schema", str(self.schema_path)],
            capture_output=True, text=True, encoding="utf-8",
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})

    def with_validator(self):
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        schema["field_validators"] = {"remind": {"module": REMIND_MODULE, "function": "remind_errors",
                                                 "settings": "reminders"}}
        schema["reminders"] = {"lead_days": 3}
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))

    def setUp(self):
        super().setUp()
        self.git("init", "-q")


class ValidatorStageTest(ValidatorFixture):
    """--stage judges the commit with the validator the commit holds, and the working tree
    with the working tree's — a broken one there costs the working tree, never the commit."""

    def test_a_validator_broken_only_in_the_working_tree_leaves_the_commit_regenerated(self):
        self.with_validator()
        self.write(REMIND_MODULE, REMIND_CODE)
        self.write(f"{ENTITY}/tasks/reminded.md", task("TST-2", '"Reminded"', remind="2026-12-01"))
        self.git("add", "-A")
        # Somebody's half-done edit of the module, and a task nobody staged.
        self.write(REMIND_MODULE, BROKEN_REMIND_CODE)
        self.write(f"{ENTITY}/tasks/unstaged.md", task("TST-3", '"Not in the index"'))
        before = self.index()
        proc = self.regen_cli("--stage")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, f"context/tasks/_index.md\n{ENTITY}/status.md\n")
        staged = self.git("show", ":context/tasks/_index.md").stdout
        self.assertIn("`TST-1`", staged)
        self.assertIn("`TST-2`", staged)
        self.assertEqual(self.index(), before, "the working tree was regenerated")
        lines = proc.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, proc.stderr)
        self.assertIn("the working tree is left unregenerated", lines[0])
        self.assertIn(REMIND_MODULE, lines[0])

    def test_a_validator_broken_in_the_commit_stages_nothing(self):
        self.with_validator()
        self.write(REMIND_MODULE, BROKEN_REMIND_CODE)
        self.git("add", "-A")
        proc = self.regen_cli("--stage")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn(REMIND_MODULE, proc.stderr)
        self.assertNotIn("`TST-1`", self.git("show", ":context/tasks/_index.md").stdout)


class ValidatorVerifyTest(ValidatorFixture):
    def test_a_commit_without_the_module_cannot_be_checked_and_the_path_is_named(self):
        self.configure()
        regen.regenerate(self.collect())
        self.git("add", "-A")
        self.git("commit", "-qm", "regenerated", "--no-verify")
        # The contract names a validator the commit does not hold.
        self.with_validator()
        self.write(REMIND_MODULE, REMIND_CODE)
        proc = self.regen_cli("--verify")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn(REMIND_MODULE, proc.stderr)
        self.assertIn("could not check HEAD", proc.stderr)


class ValidatorServeTest(ValidatorFixture):
    """The view (serve.py) over a contract whose field validator will not load: every request
    scans the registry, so the scan gives the view no tasks and one problem naming why, instead
    of failing the request."""

    def test_a_validator_that_will_not_load_is_one_problem_of_the_view(self):
        self.with_validator()  # the module is never written
        with mock.patch.object(serve, "ROOT", str(self.root)), \
                mock.patch.object(serve, "SCHEMA", str(self.schema_path)):
            tasks, problems = serve.load_live_tasks()
        self.assertEqual(tasks, [])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("the task contract cannot be used", problems[0])
        self.assertIn(REMIND_MODULE, problems[0])
        self.assertIn("the module cannot be read", problems[0])


class NextIdSourcesTest(RegenFixture):
    """`--next-id` counts what id_alloc.taken_ids() finds beside the working tree (D1): other
    branches, the tip of the origin's main branch, the HEADs of other worktrees."""

    def setUp(self):
        super().setUp()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
                        GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@example.com")
        self.git(self.root, "init", "-q", "-b", "main")
        self.git(self.root, "config", "core.autocrlf", "false")
        self.git(self.root, "add", "-A")
        self.git(self.root, "commit", "-qm", "start")

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                              env=self.env, check=True).stdout

    def next_id(self, regen_file=None, schema_path=None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(regen_file or HERE / "regen.py"), "--next-id", "--root", str(self.root),
             "--schema", str(schema_path or self.schema_path)],
            capture_output=True, text=True, encoding="utf-8", env=self.env)

    def on_branch(self, branch, rel, text):
        self.git(self.root, "checkout", "-q", "-b", branch)
        self.write(rel, text)
        self.git(self.root, "add", "-A")
        self.git(self.root, "commit", "-qm", f"on {branch}")
        self.git(self.root, "checkout", "-q", "main")

    def origin_ahead(self, rel, text):
        """A bare origin with this repository's main, then a second clone pushes `rel`, and this
        repository fetches — the task is on the tip of the origin's main branch alone."""
        origin = self.root.parent / f"{self.root.name}-origin.git"
        self.git(self.root.parent, "init", "-q", "--bare", "-b", "main", str(origin))
        self.addCleanup(shutil.rmtree, origin, ignore_errors=True)
        self.git(self.root, "remote", "add", "origin", str(origin))
        self.git(self.root, "push", "-q", "origin", "main")
        other = self.root.parent / f"{self.root.name}-other"
        self.git(self.root.parent, "clone", "-q", str(origin), str(other))
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        (other / rel).parent.mkdir(parents=True, exist_ok=True)
        (other / rel).write_text(text, encoding="utf-8")
        self.git(other, "add", "-A")
        self.git(other, "commit", "-qm", "from the other station")
        self.git(other, "push", "-q", "origin", "main")
        self.git(self.root, "fetch", "-q", "origin")

    def test_a_number_on_another_local_branch_is_skipped(self):
        self.write(f"{ENTITY}/tasks/ninth.md", task("TST-9", '"Ninth"'))
        self.git(self.root, "add", "-A")
        self.git(self.root, "commit", "-qm", "ninth")
        self.on_branch("side", f"{ENTITY}/tasks/side.md", task("TST-12", '"On a side branch"'))
        proc = self.next_id()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "TST-13")

    def test_branches_off_still_reads_the_tip_of_the_origin(self):
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        schema["id_allocation"] = {"branches": False}
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.git(self.root, "add", "-A")
        self.git(self.root, "commit", "-qm", "branches off")
        self.on_branch("side", f"{ENTITY}/tasks/side.md", task("TST-30", '"On a side branch"'))
        self.origin_ahead("context/projects/BETA/tasks/far.md", task("TST-20", '"Far"'))
        proc = self.next_id()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "TST-21")

    def test_a_copy_of_the_generator_without_id_alloc_counts_the_working_tree_and_says_so(self):
        self.on_branch("side", f"{ENTITY}/tasks/side.md", task("TST-12", '"On a side branch"'))
        copy = Path(tempfile.mkdtemp(prefix="regen-copy-"))
        self.addCleanup(shutil.rmtree, copy, ignore_errors=True)
        for name in ("regen.py", "layout.py", "task_header.py"):
            shutil.copy2(HERE / name, copy / name)
        proc = self.next_id(regen_file=copy / "regen.py")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "TST-2")
        self.assertIn("id_alloc.py", proc.stderr)
        self.assertIn("working tree only", proc.stderr)

    def test_an_untracked_task_outside_the_layout_is_seen_by_the_reservation_and_by_the_generator_once_committed(self):
        """The reservation reads the working tree by the path rule, the generator by the entity
        layout (design.md → risks): an untracked file in a tasks/ folder no entity owns is the
        reservation's alone until it is committed, and HEAD carries it."""
        self.write("elsewhere/tasks/forty.md", task("TST-40", '"Outside the layout"'))
        reserve = subprocess.run(
            [sys.executable, str(TEMPLATE_TOOLS / "task-reserve" / "reserve.py"), "next", "--no-fetch",
             "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", env=self.env, cwd=str(self.root))
        self.assertEqual((reserve.returncode, reserve.stdout.strip()), (0, "TST-41"), reserve.stderr)
        proc = self.next_id()
        self.assertEqual((proc.returncode, proc.stdout.strip()), (0, "TST-2"), proc.stderr)
        self.git(self.root, "add", "-A")
        self.git(self.root, "commit", "-qm", "a task outside the layout")
        proc = self.next_id()
        self.assertEqual((proc.returncode, proc.stdout.strip()), (0, "TST-41"), proc.stderr)

    def test_without_an_origin_the_number_comes_with_a_warning_on_standard_error_once(self):
        self.configure()
        regen._said.clear()
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(regen.next_id(), "TST-2")
            self.configure()
            self.assertEqual(regen.next_id(), "TST-2")
        self.assertEqual(err.getvalue().count("no remote `origin`"), 1, err.getvalue())


if __name__ == "__main__":
    unittest.main()
