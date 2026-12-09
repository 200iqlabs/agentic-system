"""Tests for the optional sections of the registry index.

Run with `tools/py -m unittest tools/tasks/test_regen_sections.py`. The throwaway repository is
test_regen's: the template's task contract pointed at one flat scope root.
"""

import sys
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import regen  # noqa: E402
from test_regen import ENTITY, NEUTRAL_SCHEMA, RegenFixture, task  # noqa: E402

GROUP = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8")).get("group_field", "group")


class OptionalSectionsTest(RegenFixture):
    """The group views and the list awaiting archiving are in the index only where the contract asks."""

    def render(self, drop: tuple[str, ...]) -> str:
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        for key in drop:
            schema["labels"].pop(key, None)
        self.schema_path.write_text(yaml.safe_dump(schema, allow_unicode=True), encoding="utf-8")
        self.write(f"{ENTITY}/tasks/grouped.md", task("TST-4", '"In the group"', **{GROUP: "g-one"}))
        self.write(f"{ENTITY}/tasks/finished.md", task("TST-5", '"Finished"', status="done", closed="2026-09-03"))
        self.configure()
        regen.regenerate(self.collect())
        return self.index()

    def test_a_contract_with_the_labels_keeps_both_sections(self):
        text = self.render(())
        self.assertIn(f"## {regen.LABELS['groups_heading']}", text)
        self.assertIn("### g-one", text)
        self.assertIn(f"## {regen.LABELS['archive_heading']}", text)
        self.assertIn("`TST-5`", text)

    def test_a_contract_without_them_has_neither_and_the_footer_still_counts(self):
        text = self.render(("groups_heading", "group_line_due", "archive_heading", "archive_line_closed"))
        self.assertNotIn("### g-one", text)
        self.assertNotIn("`TST-5`", text)
        self.assertEqual(text.count("\n## "), 2, "the live table and the ID map remain, nothing else")
        self.assertIn(f"## {regen.LABELS['id_map_heading']}", text)
        self.assertIn("`TST-4`", text)
        self.assertIn(regen.LABELS["index_footer"].format(live=2, done=1, date=regen.run_date()), text)

    def test_a_section_with_only_some_of_its_labels_is_a_broken_contract(self):
        with self.assertRaises(SystemExit) as caught:
            self.render(("group_line_due",))
        self.assertIn("groups", str(caught.exception))


class UndatedTodoTest(RegenFixture):
    """The ⚪ tasks with no dates are out of the table of live tasks where the contract asks (D803)."""

    LINE = "> Undated ⚪ tasks left out of this table: {count}."

    def render(self, label: str | None = LINE) -> str:
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        if label is not None:
            schema["labels"]["index_undated_line"] = label
        self.schema_path.write_text(yaml.safe_dump(schema, allow_unicode=True), encoding="utf-8")
        self.write(f"{ENTITY}/tasks/undated.md", task("TST-4", '"Nobody took it up"', status="todo"))
        self.write(f"{ENTITY}/tasks/undated-too.md", task("TST-5", '"Nor this"', status="todo"))
        self.write(f"{ENTITY}/tasks/in-play.md", task("TST-6", '"In play"', status="open"))
        self.write(f"{ENTITY}/tasks/planned.md", task("TST-7", '"Has a deadline"', status="todo", due="2026-11-30"))
        self.write(f"{ENTITY}/tasks/started.md", task("TST-8", '"Has a start"', status="todo", start="2026-10-01"))
        self.configure()
        regen.regenerate(self.collect())
        return self.index()

    def table(self, text: str) -> str:
        return text.split(f"## {regen.LABELS['id_map_heading']}")[0]

    def test_the_table_leaves_out_the_todo_tasks_with_no_dates_and_says_how_many(self):
        text = self.render()
        table = self.table(text)
        for left_out in ("`TST-4`", "`TST-5`"):
            self.assertNotIn(left_out, table)
        for kept in ("`TST-6`", "`TST-7`", "`TST-8`"):
            self.assertIn(kept, table)
        self.assertIn("> Undated ⚪ tasks left out of this table: 2.", table)

    def test_the_id_map_and_the_footer_keep_every_live_task(self):
        text = self.render()
        id_map = text.split(f"## {regen.LABELS['id_map_heading']}")[1]
        for task_id in ("TST-4", "TST-5", "TST-6", "TST-7", "TST-8"):
            self.assertIn(f"`{task_id}`", id_map)
        live = len([l for l in id_map.splitlines() if l.startswith("| `TST-")])
        self.assertIn(regen.LABELS["index_footer"].format(live=live, done=0, date=regen.run_date()), text)

    def test_a_contract_without_the_label_has_every_live_task_in_the_table(self):
        text = self.render(label=None)
        table = self.table(text)
        for task_id in ("TST-4", "TST-5", "TST-6", "TST-7", "TST-8"):
            self.assertIn(f"`{task_id}`", table)
        self.assertNotIn("Undated", table)

    def test_no_line_when_nothing_is_left_out(self):
        self.write(f"{ENTITY}/tasks/only.md", task("TST-9", '"Only task"', due="2026-11-30"))
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        schema["labels"]["index_undated_line"] = self.LINE
        self.schema_path.write_text(yaml.safe_dump(schema, allow_unicode=True), encoding="utf-8")
        self.configure()
        for existing in (Path(self.root / ENTITY / "tasks").glob("*.md")):
            if existing.name != "only.md":
                existing.unlink()
        regen.regenerate(self.collect())
        self.assertNotIn("Undated", self.index())

    def test_a_line_that_does_not_say_how_many_is_a_broken_contract(self):
        with self.assertRaises(SystemExit) as caught:
            self.render(label="> Some are left out.")
        self.assertIn("index_undated_line", str(caught.exception))


EXTERNAL_LABELS = ("external_heading", "external_empty", "external_line")


class OptionalReportLabelsTest(RegenFixture):
    """The report's optional sections (D6): the three `external_*` labels all or none, and
    `blocked_task_line` optional. The generator checks them, before it writes anything."""

    def without(self, *labels: str) -> str:
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        for key in labels:
            del schema["report_labels"][key]
        self.schema_path.write_text(yaml.safe_dump(schema, allow_unicode=True), encoding="utf-8")
        return (self.root / ENTITY / "status.md").read_text(encoding="utf-8")

    def runs_without(self, *labels: str) -> None:
        self.without(*labels)
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn("`TST-1`", self.index())

    def test_a_contract_without_the_three_external_labels_runs(self):
        self.runs_without(*EXTERNAL_LABELS)

    def test_a_contract_without_the_blocked_task_line_runs(self):
        self.runs_without("blocked_task_line")

    def test_a_contract_in_the_shape_of_an_instance_without_all_four_runs(self):
        self.runs_without(*EXTERNAL_LABELS, "blocked_task_line")

    def test_part_of_the_external_labels_stops_naming_the_missing_one(self):
        board = self.without("external_empty", "external_line")
        code, _, err = self.run_main()
        self.assertEqual(code, 2, err)
        self.assertIn("external_empty", err)
        self.assertIn("external_line", err)
        self.assertEqual((self.root / ENTITY / "status.md").read_text(encoding="utf-8"), board)
        self.assertNotIn("`TST-1`", self.index())

    def test_one_missing_external_label_is_named_alone(self):
        self.without("external_line")
        code, _, err = self.run_main()
        self.assertEqual(code, 2, err)
        self.assertIn("external_line", err)
        self.assertNotIn("external_empty", err.split("missing", 1)[-1])


if __name__ == "__main__":
    unittest.main()
