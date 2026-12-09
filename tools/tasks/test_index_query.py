"""Tests for index_query.py.

Run with `tools/py -m unittest tools/tasks/test_index_query.py`. The throwaway repository is
test_regen's: the template's task contract pointed at one flat scope root.
"""

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import index_query  # noqa: E402
import regen  # noqa: E402
from test_regen import ENTITY, NEUTRAL_SCHEMA, RegenFixture, task  # noqa: E402

GROUP = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8")).get("group_field", "group")


class QueryFixture(RegenFixture):
    def setUp(self):
        super().setUp()
        self.write(f"{ENTITY}/tasks/todo-undated.md", task("TST-2", '"Undated chore"', status="todo"))
        self.write(f"{ENTITY}/tasks/dated.md",
                   task("TST-3", '"Dated review"', status="open", start="2026-09-02", due="2026-09-30"))
        self.write(f"{ENTITY}/tasks/grouped.md",
                   task("TST-4", '"In the group"', status="blocked", blocked_by="bob", **{GROUP: "g-one"}))
        self.write(f"{ENTITY}/tasks/finished.md",
                   task("TST-5", '"Finished"', status="done", closed="2026-09-03"))
        self.write(f"{ENTITY}/tasks/_archive/old.md",
                   task("TST-40", '"Archived long ago"', status="done", closed="2026-08-01"))

    def query(self, *argv) -> tuple[int, list[str], str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = index_query.main(["--root", str(self.root), "--schema", str(self.schema_path), *argv])
        return code, out.getvalue().splitlines(), err.getvalue()

    def ids(self, *argv) -> list[str]:
        _, lines, _ = self.query(*argv)
        return sorted(line.split(" | ")[0] for line in lines)


class FilterTest(QueryFixture):
    def test_the_default_is_the_live_tasks(self):
        self.assertEqual(self.ids(), ["TST-1", "TST-2", "TST-3", "TST-4"])

    def test_done_lists_the_closed_tasks_awaiting_archiving_and_never_the_archive(self):
        self.assertEqual(self.ids("--status", "done"), ["TST-5"])
        self.assertEqual(self.ids("--status", "all"), ["TST-1", "TST-2", "TST-3", "TST-4", "TST-5"])

    def test_the_filters_combine(self):
        self.assertEqual(self.ids("--undated"), ["TST-1", "TST-2", "TST-4"])
        self.assertEqual(self.ids("--undated", "--status", "todo"), ["TST-2"])
        self.assertEqual(self.ids("--group", "g-one"), ["TST-4"])
        self.assertEqual(self.ids("--match", "REVIEW"), ["TST-3"])
        self.assertEqual(self.ids("--due-before", "2026-10-01"), ["TST-3"])
        self.assertEqual(self.ids("--entity", "alpha", "--owner", "alice", "--status", "blocked"), ["TST-4"])
        self.assertEqual(self.ids("--entity", "OTHER"), [])

    def test_count_and_limit(self):
        self.assertEqual(self.query("--count")[1], ["4"])
        self.assertEqual(len(self.query("--limit", "2")[1]), 2)

    def test_a_line_carries_the_state_and_the_repository_path(self):
        line = self.query("--match", "Dated review")[1][0]
        self.assertEqual(line.split(" | ")[:2], ["TST-3", "ALPHA"])
        self.assertIn("🟡", line)
        self.assertTrue(line.endswith(f"{ENTITY}/tasks/dated.md"))

    def test_an_unknown_status_is_refused(self):
        with self.assertRaises(SystemExit):
            self.query("--status", "nonsense")


class ExecutorFilterTest(QueryFixture):
    """`--executor` gives the live tasks one executor carries — the software factory reads its
    queue this way instead of browsing the tasks/ folders. Tasks without the field and archived
    tasks never come back; the line keeps the format other tools parse."""

    def setUp(self):
        super().setUp()
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        schema["executors"] = ["fabryka", "other"]
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write(f"{ENTITY}/tasks/factory-open.md", task("TST-6", '"Build it"', executor="fabryka"))
        self.write(f"{ENTITY}/tasks/factory-todo.md",
                   task("TST-7", '"Build that"', status="todo", executor="fabryka"))
        self.write(f"{ENTITY}/tasks/factory-done.md",
                   task("TST-8", '"Built"', status="done", closed="2026-09-04", executor="fabryka"))
        self.write(f"{ENTITY}/tasks/_archive/factory-old.md",
                   task("TST-41", '"Built long ago"', status="done", closed="2026-08-02", executor="fabryka"))
        self.write(f"{ENTITY}/tasks/elsewhere.md", task("TST-9", '"Elsewhere"', executor="other"))

    def test_the_live_tasks_of_the_executor_and_no_other(self):
        self.assertEqual(self.ids("--executor", "fabryka"), ["TST-6", "TST-7"])
        self.assertEqual(self.ids("--executor", "other"), ["TST-9"])

    def test_the_filter_combines_with_the_others_and_never_reaches_the_archive(self):
        self.assertEqual(self.ids("--executor", "fabryka", "--status", "todo"), ["TST-7"])
        self.assertEqual(self.ids("--executor", "fabryka", "--status", "done"), ["TST-8"])
        self.assertEqual(self.ids("--executor", "fabryka", "--status", "all"), ["TST-6", "TST-7", "TST-8"])
        self.assertEqual(self.ids("--executor", "fabryka", "--owner", "alice", "--match", "that"), ["TST-7"])
        self.assertEqual(self.ids("--executor", "fabryka", "--owner", "bob"), [])
        self.assertEqual(self.query("--executor", "fabryka", "--count")[1], ["2"])

    def test_without_the_filter_the_tasks_of_an_executor_are_ordinary_tasks(self):
        self.assertEqual(self.ids(), ["TST-1", "TST-2", "TST-3", "TST-4", "TST-6", "TST-7", "TST-9"])
        self.assertEqual(self.ids("--owner", "alice", "--status", "todo"), ["TST-2", "TST-7"])

    def test_the_line_keeps_its_format(self):
        line = self.query("--executor", "fabryka", "--match", "Build it")[1][0]
        self.assertEqual(line, self.query("--id", "TST-6")[1][0])
        self.assertEqual(len(line.split(" | ")), 9)
        self.assertNotIn("fabryka", line)
        self.assertTrue(line.endswith(f"{ENTITY}/tasks/factory-open.md"))

    def test_an_executor_the_contract_does_not_list_is_refused_with_the_allowed_ones(self):
        code, lines, err = self.query("--executor", "fabrkya")
        self.assertEqual((code, lines), (2, []))
        self.assertIn("fabrkya", err)
        self.assertIn("['fabryka', 'other']", err)


class ResolveTest(QueryFixture):
    def test_a_live_id_gives_its_line(self):
        code, lines, _ = self.query("--id", "tst-3")
        self.assertEqual((code, len(lines)), (0, 1))
        self.assertTrue(lines[0].startswith("TST-3 | ALPHA"))

    def test_an_archived_id_gives_the_archive_path_and_the_id_map_stays_live_only(self):
        code, lines, _ = self.query("--id", "TST-40")
        self.assertEqual(code, 0)
        self.assertEqual(lines, [f"TST-40 | archiwum | {ENTITY}/tasks/_archive/old.md"])
        self.configure()
        regen.regenerate(self.collect())
        self.assertNotIn("`TST-40`", self.index())

    def test_an_id_nobody_holds_is_named_and_fails(self):
        code, lines, err = self.query("--id", "TST-3", "TST-999")
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertIn("TST-999", err)


# --- the public read: `--json` (D7) --------------------------------------------------------

# The keys of the read, pinned: a key added here is a new field (the version stays), a key
# taken away or changing its meaning raises `version` (tools/tasks/README.md).
JSON_KEYS = {"version", "date", "tasks", "rejected"}
TASK_KEYS = {"id", "title", "status", "owner", "priority", "entity", "entity_path", "path",
             "status_file", "window", "header"}
REJECTED_KEYS = {"path", "problem"}
DAY = "2026-09-15"


class JsonReadTest(QueryFixture):
    """`index_query.py --json`: the registry for readers outside the foundation, with a version."""

    def read(self, *argv) -> dict:
        code, lines, err = self.query("--json", "--date", DAY, *argv)
        self.assertEqual(code, 0, err)
        return json.loads("\n".join(lines))

    def by_id(self, *argv) -> dict:
        return {t["id"]: t for t in self.read(*argv)["tasks"]}

    def test_the_keys_are_the_pinned_ones(self):
        blob = self.read()
        self.assertEqual(set(blob), JSON_KEYS)
        self.assertEqual((blob["version"], blob["date"]), (1, DAY))
        self.assertEqual(sorted(t["id"] for t in blob["tasks"]), ["TST-1", "TST-2", "TST-3", "TST-4"])
        for record in blob["tasks"]:
            with self.subTest(task=record["id"]):
                self.assertEqual(set(record), TASK_KEYS)
        self.assertEqual(blob["rejected"], [])

    def test_a_task_carries_its_state_word_its_paths_and_its_header_with_iso_dates(self):
        record = self.by_id()["TST-3"]
        self.assertEqual({k: record[k] for k in TASK_KEYS - {"header"}}, {
            "id": "TST-3", "title": "Dated review", "status": "open", "owner": "alice",
            "priority": "normal", "entity": "ALPHA", "entity_path": ENTITY,
            "path": f"{ENTITY}/tasks/dated.md", "status_file": f"{ENTITY}/status.md",
            "window": "due_today"})
        self.assertEqual(record["header"], {
            "id": "TST-3", "title": "Dated review", "owner": "alice", "status": "open",
            "priority": "normal", "created": "2026-09-01", "start": "2026-09-02", "due": "2026-09-30"})

    def test_a_file_with_a_header_problem_is_rejected_and_the_others_answer(self):
        self.write(f"{ENTITY}/tasks/bad.md", task("TST-6", '"Bad date"', created="2026-02-30"))
        blob = self.read()
        self.assertEqual(sorted(t["id"] for t in blob["tasks"]), ["TST-1", "TST-2", "TST-3", "TST-4"])
        self.assertEqual([r["path"] for r in blob["rejected"]], [f"{ENTITY}/tasks/bad.md"])
        self.assertEqual(set(blob["rejected"][0]), REJECTED_KEYS)
        self.assertIn("created", blob["rejected"][0]["problem"])

    def test_status_all_gives_the_live_and_the_unarchived_done_tasks_with_id_and_path(self):
        tasks = self.by_id("--status", "all")
        self.assertEqual(sorted(tasks), ["TST-1", "TST-2", "TST-3", "TST-4", "TST-5"])
        self.assertEqual(tasks["TST-5"]["path"], f"{ENTITY}/tasks/finished.md")
        self.assertEqual(tasks["TST-5"]["status"], "done")

    def test_the_window_is_the_report_s_and_a_done_task_has_none(self):
        self.write(f"{ENTITY}/tasks/late.md", task("TST-6", '"Late"', due="2026-09-01"))
        self.write(f"{ENTITY}/tasks/going.md", task("TST-7", '"Going"', start="2026-09-10"))
        self.write(f"{ENTITY}/tasks/closed-late.md",
                   task("TST-8", '"Closed late"', status="done", due="2026-09-01", closed="2026-09-05"))
        windows = {i: t["window"] for i, t in self.by_id("--status", "all").items()}
        self.assertEqual(windows, {"TST-1": None, "TST-2": None, "TST-3": "due_today", "TST-4": None,
                                   "TST-5": None, "TST-6": "overdue", "TST-7": "in_play", "TST-8": None})

    def test_the_date_moves_the_window(self):
        code, lines, err = self.query("--json", "--date", "2026-10-01")
        self.assertEqual(code, 0, err)
        tasks = {t["id"]: t for t in json.loads("\n".join(lines))["tasks"]}
        self.assertEqual(tasks["TST-3"]["window"], "overdue")

    def test_a_task_of_the_registry_without_an_entity_has_no_entity_and_no_board(self):
        self.write("context/tasks/loose.md", task("TST-9", '"Loose"'))
        record = self.by_id()["TST-9"]
        self.assertEqual((record["entity"], record["entity_path"], record["status_file"]), (None, None, None))
        self.assertEqual(record["path"], "context/tasks/loose.md")

    def test_a_board_that_does_not_exist_is_null(self):
        (self.root / ENTITY / "status.md").unlink()
        self.assertIsNone(self.by_id()["TST-1"]["status_file"])

    def test_the_fields_of_the_readers_matrix_are_in_the_output(self):
        # router: every header field, the entity, the path, the window; mail triage: status,
        # source, id; publishing: id -> path, done tasks too (test above).
        self.write(f"{ENTITY}/tasks/routed.md",
                   task("TST-6", '"Routed"', remind="2026-09-20", stage="review", repeat="monthly",
                        due="2026-09-30", start="2026-09-01", source="mail", blocked_by="nobody"))
        record = self.by_id()["TST-6"]
        for field, value in (("remind", "2026-09-20"), ("stage", "review"), ("repeat", "monthly"),
                             ("blocked_by", "nobody"), ("source", "mail")):
            with self.subTest(field=field):
                self.assertEqual(record["header"][field], value)
        for key in ("id", "status", "entity", "entity_path", "path", "window"):
            self.assertIn(key, record)

    def usage_error(self, *argv) -> str:
        """The message of a usage error (code 2) of these arguments."""
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            index_query.main(["--root", str(self.root), "--schema", str(self.schema_path), *argv])
        self.assertEqual(stop.exception.code, 2)
        return err.getvalue()

    def test_json_with_count_limit_or_id_is_a_usage_error(self):
        for extra in (["--count"], ["--limit", "3"], ["--limit", "0"], ["--id", "TST-1"]):
            with self.subTest(extra=extra):
                message = self.usage_error("--json", *extra)
                self.assertIn(f"--json cannot be combined with {extra[0]}", message)

    def test_date_without_json_is_a_usage_error(self):
        self.assertIn("--date needs --json", self.usage_error("--date", DAY))

    def test_an_unknown_status_or_a_date_that_is_no_date_is_a_usage_error(self):
        self.assertIn("unknown --status", self.usage_error("--json", "--status", "nonsense"))
        self.assertIn("unknown --status", self.usage_error("--status", "nonsense"))
        self.assertIn("is not a date", self.usage_error("--json", "--date", "2026-13-40"))

    def test_a_broken_contract_gives_code_2_and_nothing_on_standard_output(self):
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        schema["due_without_start"] = "soon"
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        code, lines, err = self.query("--json")
        self.assertEqual((code, lines), (2, []))
        self.assertIn("due_without_start", err)

    def test_the_text_answer_is_unchanged(self):
        self.assertEqual(self.ids(), ["TST-1", "TST-2", "TST-3", "TST-4"])
        self.assertEqual(self.query("--count")[1], ["4"])


class CollectRejectedTest(QueryFixture):
    """`regen.collect_tasks(rejected=...)`: the files the header rules refuse, with the problem."""

    def test_the_refused_files_land_in_the_list_and_the_tasks_are_the_same(self):
        self.write(f"{ENTITY}/tasks/bad.md", task("TST-6", '"Bad date"', created="2026-02-30"))
        self.write(f"{ENTITY}/tasks/headless.md", "No header at all.\n")
        self.configure()
        plain = [t["id"] for t in self.collect()]
        rejected: list = []
        with redirect_stderr(io.StringIO()):
            kept = [t["id"] for t in regen.collect_tasks(rejected=rejected)]
        self.assertEqual(kept, plain)
        self.assertNotIn("TST-6", kept)
        paths = sorted(regen.rel(path) for path, _ in rejected)
        self.assertEqual(paths, [f"{ENTITY}/tasks/bad.md", f"{ENTITY}/tasks/headless.md"])
        self.assertTrue(all(isinstance(problem, str) and problem for _, problem in rejected))

    def test_a_file_with_two_problems_gives_two_pairs(self):
        self.write(f"{ENTITY}/tasks/two.md",
                   task("TST-6", '"Two problems"', created="2026-02-30", priority="whenever"))
        self.configure()
        rejected: list = []
        with redirect_stderr(io.StringIO()):
            regen.collect_tasks(rejected=rejected)
        self.assertEqual([regen.rel(path) for path, _ in rejected], [f"{ENTITY}/tasks/two.md"] * 2)
        problems = " ".join(problem for _, problem in rejected)
        self.assertIn("created", problems)
        self.assertIn("whenever", problems)


if __name__ == "__main__":
    unittest.main()
