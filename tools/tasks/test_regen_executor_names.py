"""The names in the contract's `executors` land inside the title's cell of an index row, through
`labels.index_executor_mark` — so they may hold neither `|` (a column of their own) nor `](` (the
end of the title's link, as the task-status mod reads it), exactly like the mark itself."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import regen  # noqa: E402
from test_regen import ENTITY, RegenFixture, task  # noqa: E402

import yaml  # noqa: E402


class ExecutorNameTest(RegenFixture):
    MARK = "· executor: {executor}"

    def contract_with(self, executors: list[str]) -> None:
        contract = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        contract["executors"] = executors
        contract["labels"]["index_executor_mark"] = self.MARK
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(contract, allow_unicode=True))

    def test_a_name_that_would_break_the_row_stops_the_run(self):
        for name in ("fab|ryka", "fab](ryka"):
            with self.subTest(name=name):
                self.contract_with(["fabryka", name])
                with self.assertRaises(SystemExit) as stopped:
                    self.run_main()
                message = str(stopped.exception.code)
                self.assertIn(f"executors: `{name}`", message)
                self.assertIn("index_executor_mark", message)

    def test_plain_names_are_rendered_in_the_title_cell(self):
        self.contract_with(["fabryka", "fabryka-2"])
        self.write(f"{ENTITY}/tasks/given.md", task("TST-2", '"Given away"', executor="fabryka-2"))
        code, _, err = self.run_main()
        self.assertEqual(code, 0, err)
        row = next(line for line in self.index().splitlines() if line.startswith("| `TST-2`"))
        cells = [c.strip() for c in row.split("|")[1:-1]]
        self.assertEqual(len(cells), 8, row)
        self.assertTrue(cells[2].endswith(self.MARK.format(executor="fabryka-2")), row)
        self.assertEqual(regen.SCHEMA["executors"], ["fabryka", "fabryka-2"])


if __name__ == "__main__":
    unittest.main()
