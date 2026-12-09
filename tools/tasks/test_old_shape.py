"""Tests for the refusal of a task header in the old shape — run with `tools/py -m unittest tools/tasks/test_old_shape.py`.

Until 23.10.2026 (the fourth round of English names) a task header had the Polish fields `grupa` and `tworca`;
they are now `group` and `creator` (a third field, `budzet_h`, was removed from the contract, not renamed). The contract (`old_shape` in `tools/tasks/schema.yaml`)
holds the map and the migration command, and `task_header.problems()` reads it: a header with an old name is a problem
of that task — named with the command — and the task stays out of the index, never read as if it were new and never
passed over. A contract without the key refuses nothing, as the template's neutral contract does.
"""

import sys
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import regen  # noqa: E402
import task_header  # noqa: E402
from test_regen import ENTITY, NEUTRAL_SCHEMA, RegenFixture, task  # noqa: E402

REPO = HERE.parents[1]
LIVE_SCHEMA = HERE / "schema.yaml"
SCRIPT = "departments/EXAMPLE_DEPARTMENT/data/2026-10-23-czwarta-runda-nazw/migracje/migruj_naglowki_zadan.py"
OLD_SHAPE = {
    "header_fields": {"grupa": "group", "tworca": "creator"},
    "migration": f"tools/py {SCRIPT} . --write --paths {{path}}",
}


def contract(**extra) -> dict:
    data = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
    data.update(extra)
    return data


class ProblemsTest(unittest.TestCase):
    HEADER = {"id": "REPO-1", "title": "T", "owner": "alice", "status": "open", "priority": "normal",
              "created": "2026-09-01"}

    def test_an_old_field_is_a_problem_with_its_new_name_and_the_command(self):
        data = dict(self.HEADER, grupa="x")
        found = task_header.problems(data, contract(old_shape=OLD_SHAPE, id_prefix="REPO"), "a/tasks/t.md")
        self.assertEqual([m for _k, m in found], [
            "old shape — header field `grupa` (now `group`); migrate it: "
            f"tools/py {SCRIPT} . --write --paths a/tasks/t.md"])
        self.assertEqual(found[0][0], task_header.HEADER)

    def test_every_old_field_of_a_header_is_named_in_one_message(self):
        data = dict(self.HEADER, grupa="x", tworca="r")
        message = task_header.old_shape(data, contract(old_shape=OLD_SHAPE), "p.md")
        self.assertIn("`grupa` (now `group`), `tworca` (now `creator`)", message)
        self.assertNotIn("budzet_h", message)
        self.assertEqual(message.count("migrate it:"), 1)

    def test_without_a_path_the_command_carries_a_placeholder(self):
        data = dict(self.HEADER, tworca="r")
        found = task_header.problems(data, contract(old_shape=OLD_SHAPE, id_prefix="REPO"))
        self.assertTrue(found[0][1].endswith("--paths <file>"), found)

    def test_the_new_names_are_not_refused(self):
        data = dict(self.HEADER, group="x", creator="r")
        self.assertEqual(task_header.problems(data, contract(old_shape=OLD_SHAPE, id_prefix="REPO")), [])

    def test_a_contract_without_the_key_refuses_nothing(self):
        data = dict(self.HEADER, grupa="x")
        self.assertIsNone(task_header.old_shape(data, contract()))
        self.assertEqual(task_header.problems(data, contract(id_prefix="REPO")), [])

    def test_other_problems_of_the_header_are_still_reported_beside_the_old_shape(self):
        data = dict(self.HEADER, grupa="x", status="nope")
        messages = [m for _k, m in task_header.problems(data, contract(old_shape=OLD_SHAPE, id_prefix="REPO"))]
        self.assertTrue(messages[0].startswith("old shape"), messages)
        self.assertTrue(any("`status: nope`" in m for m in messages), messages)


class LiveContractTest(unittest.TestCase):
    @unittest.skip("(b) sprawdza mapę starego kształtu i nasz skrypt migracji w kontrakcie naszego repozytorium; kontrakt startowy ich nie ma")
    def test_the_live_contract_maps_the_two_fields_and_its_command_is_the_script(self):
        schema = yaml.safe_load(LIVE_SCHEMA.read_text(encoding="utf-8"))
        shape = schema["old_shape"]
        self.assertEqual(shape["header_fields"], OLD_SHAPE["header_fields"])
        self.assertEqual(shape["migration"], OLD_SHAPE["migration"])
        self.assertTrue((REPO / SCRIPT).is_file(), SCRIPT)

    def test_the_live_contract_declares_the_new_names_and_none_of_the_old(self):
        schema = yaml.safe_load(LIVE_SCHEMA.read_text(encoding="utf-8"))
        self.assertEqual(schema["group_field"], "group")
        declared = set(schema["required_fields"]) | set(schema["optional_fields"])
        self.assertLessEqual({"group", "creator"}, declared)
        self.assertFalse(declared & set(OLD_SHAPE["header_fields"]), declared)
        self.assertFalse(declared & {"budzet_h", "budget_hours"}, declared)       # removed, not renamed


class GeneratorTest(RegenFixture):
    def setUp(self):
        super().setUp()
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        schema["old_shape"] = OLD_SHAPE
        self.schema_path.write_text(yaml.safe_dump(schema, allow_unicode=True), encoding="utf-8")

    def test_a_task_in_the_old_shape_is_named_with_the_command_and_stays_out_of_the_index(self):
        self.write(f"{ENTITY}/tasks/old.md", task("TST-2", '"Old shape"', grupa="epic-a", tworca="a-rhythm"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertIn(f"{ENTITY}/tasks/old.md: old shape — header field `grupa` (now `group`), `tworca` (now "
                      f"`creator`); migrate it: tools/py {SCRIPT} . --write --paths {ENTITY}/tasks/old.md", err)
        self.assertIn("`TST-1`", self.index())
        self.assertNotIn("`TST-2`", self.index())

    def test_a_task_in_the_new_shape_enters_the_index_with_its_group(self):
        self.write(f"{ENTITY}/tasks/new.md", task("TST-2", '"New shape"', group="epic-a", creator="a-rhythm"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertNotIn("old shape", err)
        self.assertIn("`TST-2`", self.index())
        self.configure()
        tasks = {t["id"]: t for t in self.collect()}
        self.assertEqual(tasks["TST-2"].get(regen.GROUP_FIELD), "epic-a")


if __name__ == "__main__":
    unittest.main()
