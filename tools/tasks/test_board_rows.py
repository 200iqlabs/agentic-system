"""Tests for the one reading of a board's 🔴 row (tools/tasks/board_rows.py) — run with
`tools/py -m unittest tools/tasks/test_board_rows.py`.

`cells` and `plain` moved here from checks.py unchanged; `cut` and `blocked_row` are the rule a
contract with `status_columns` (D6) gives the daily report, the registry checks and the public
read of the report alike.
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import board_rows  # noqa: E402

COLUMNS = {"state": 1, "topic": 0, "waiting_on": 4}


class CellsTest(unittest.TestCase):
    def test_the_cells_between_the_outer_pipes(self):
        self.assertEqual(board_rows.cells("| 🔴 | Offer | ACME Corp | — |"), ["🔴", "Offer", "ACME Corp", "—"])

    def test_an_escaped_pipe_stays_inside_its_cell(self):
        self.assertEqual(board_rows.cells("| a | b \\| c | d |"), ["a", "b \\| c", "d"])

    def test_a_row_ending_in_an_escaped_pipe_keeps_it(self):
        self.assertEqual(board_rows.cells("| a | b \\|"), ["a", "b \\|"])

    def test_checks_reads_the_same_functions(self):
        sys.path.insert(0, str(HERE))
        import checks  # noqa: E402 — the registry checks import them from here
        self.assertIs(checks.cells, board_rows.cells)
        self.assertIs(checks.plain, board_rows.plain)


class PlainTest(unittest.TestCase):
    def test_marks_are_dropped(self):
        self.assertEqual(board_rows.plain("**Verdict** on the `gallery`"), "Verdict on the gallery")

    def test_a_long_cell_is_cut_at_a_word_with_an_ellipsis_after_the_limit(self):
        text = "word " * 30
        cut = board_rows.plain(text)
        self.assertTrue(cut.endswith("…"))
        self.assertLessEqual(len(cut), 91)
        self.assertEqual(board_rows.plain("one two three", limit=7), "one…")


class CutTest(unittest.TestCase):
    def test_at_a_word_with_the_ellipsis_inside_the_limit(self):
        self.assertEqual(board_rows.cut("Czekamy na odpowiedź", 10), "Czekamy…")

    def test_a_word_longer_than_the_limit_is_cut_in_the_middle(self):
        self.assertEqual(board_rows.cut("Konstantynopolitańczyk", 5), "Kons…")

    def test_zero_is_no_limit(self):
        self.assertEqual(board_rows.cut("Czekamy na odpowiedź", 0), "Czekamy na odpowiedź")

    def test_a_text_within_the_limit_is_kept(self):
        self.assertEqual(board_rows.cut("Czekamy", 7), "Czekamy")
        self.assertEqual(board_rows.cut("Czekamy na", 10), "Czekamy na")

    def test_never_longer_than_the_limit(self):
        text = "Czekamy na odpowiedź klienta w sprawie umowy"
        for limit in range(1, len(text) + 2):
            with self.subTest(limit=limit):
                self.assertLessEqual(len(board_rows.cut(text, limit)), limit)


class BlockedRowTest(unittest.TestCase):
    def test_the_topic_and_the_party_come_from_the_named_cells(self):
        self.assertEqual(board_rows.blocked_row("| Signed offer | 🔴 | x | y | ACME Corp |", COLUMNS),
                         ("Signed offer", "ACME Corp"))

    def test_the_mark_outside_the_state_cell_is_no_blocker(self):
        self.assertIsNone(board_rows.blocked_row("| 🔴 Signed offer | 🟢 | x | y | ACME Corp |", COLUMNS))

    def test_an_escaped_pipe_is_one_cell(self):
        self.assertEqual(board_rows.blocked_row("| Offer a \\| b | 🔴 | x | y | ACME Corp |", COLUMNS),
                         ("Offer a \\| b", "ACME Corp"))

    def test_a_row_without_the_party_cell_waits_on_nobody_named(self):
        self.assertEqual(board_rows.blocked_row("| Signed offer | 🔴 |", COLUMNS), ("Signed offer", ""))

    def test_a_row_without_a_topic_or_a_state_cell_is_no_blocker(self):
        self.assertIsNone(board_rows.blocked_row("|  | 🔴 | x | y | ACME Corp |", COLUMNS))
        self.assertIsNone(board_rows.blocked_row("| Signed offer |", COLUMNS))

    def test_a_line_that_is_no_table_row_is_no_blocker(self):
        self.assertIsNone(board_rows.blocked_row("🔴 Signed offer — ACME Corp", COLUMNS))
        self.assertIsNone(board_rows.blocked_row("|---|---|---|---|---|", COLUMNS))


HEADER = ["Topic", "Status", "ref", "Date", "Next step"]
DATE_COLUMNS = ["Date", "Closed"]


class GreenRowTest(unittest.TestCase):
    """The closed row under `status_columns`: the mark 🟢 in the state cell, whatever else it holds."""

    def test_the_mark_in_the_state_cell_is_a_closed_row(self):
        line = "| Contact form shipped | 🟢 DONE | `tasks/_archive/contact-form.md` | 2026-12-04 | — |"
        self.assertEqual(board_rows.green_row(line, COLUMNS),
                         ["Contact form shipped", "🟢 DONE", "`tasks/_archive/contact-form.md`", "2026-12-04", "—"])

    def test_the_mark_outside_the_state_cell_is_no_closed_row(self):
        self.assertIsNone(board_rows.green_row("| 🟢 | Shipped | — | 2026-12-04 | — |", COLUMNS))
        self.assertIsNone(board_rows.green_row("| Shipped | 🔴 | — | — | ACME Corp |", COLUMNS))

    def test_an_empty_topic_is_still_a_closed_row(self):
        self.assertIsNotNone(board_rows.green_row("|  | 🟢 | — | 2026-12-04 | — |", COLUMNS))

    def test_a_line_that_is_no_table_row_or_too_short_is_none(self):
        self.assertIsNone(board_rows.green_row("🟢 Shipped", COLUMNS))
        self.assertIsNone(board_rows.green_row("| 🟢 |", COLUMNS))


class TaskRefsTest(unittest.TestCase):
    def test_links_and_backtick_paths_in_the_order_they_stand(self):
        line = "| [task](tasks/_archive/a.md) and `tasks/b.md` | 🟢 | [a](tasks/_archive/a.md) `data/x.yaml` |"
        self.assertEqual(board_rows.task_refs(line), ["tasks/_archive/a.md", "tasks/b.md"])


class GreenRowDayTest(unittest.TestCase):
    """The day of a closed row: `closed` of the task it refers to, the date column, the state cell —
    never a date in the topic."""

    def day(self, line, closed=None):
        return board_rows.green_row_day(line, COLUMNS, HEADER, DATE_COLUMNS,
                                        lambda ref: (closed or {}).get(ref))

    def test_closed_of_the_task_it_refers_to_comes_first(self):
        line = "| Form, client deadline 2026-12-03 | 🟢 DONE | `tasks/_archive/form.md` | 2026-12-04 | — |"
        self.assertEqual(self.day(line, {"tasks/_archive/form.md": date(2026, 12, 2)}), date(2026, 12, 2))

    def test_a_markdown_link_to_the_task_answers_too(self):
        line = "| Form [task](tasks/_archive/form.md) | 🟢 | — | 2026-12-04 | — |"
        self.assertEqual(self.day(line, {"tasks/_archive/form.md": date(2026, 12, 1)}), date(2026, 12, 1))

    def test_without_an_answer_from_the_task_the_date_column(self):
        line = "| Form, client deadline 2026-12-03 | 🟢 DONE | `tasks/_archive/form.md` | 2026-12-04 | — |"
        self.assertEqual(self.day(line), date(2026, 12, 4))

    def test_without_a_date_column_the_state_cell(self):
        line = "| Form, client deadline 2026-12-03 | 🟢 2026-11-30 | — | — | — |"
        self.assertEqual(self.day(line), date(2026, 11, 30))

    def test_a_date_only_in_the_topic_gives_no_day(self):
        self.assertIsNone(self.day("| Form, client deadline 2026-12-03 | 🟢 DONE | — | — | — |"))

    def test_an_invalid_date_is_skipped(self):
        self.assertEqual(self.day("| Form | 🟢 | — | 2026-13-01 2026-12-04 | — |"), date(2026, 12, 4))


class SameRuleTest(unittest.TestCase):
    """The close pass, the linter (#16, #17) and the length standard count the same closed rows of one
    board under `status_columns` — the rule is board_rows' alone."""

    BOARD = "\n".join([
        "| Topic | Status | ref | Date | Next step |",
        "|---|---|---|---|---|",
        "| Form, deadline 2026-12-03 | 🟢 DONE | `tasks/_archive/form.md` | 2026-12-04 | — |",
        "| 🟢 Not a closed row | 🔴 | — | — | ACME Corp |",
        "| Plain mark | 🟢 | — | 2026-12-01 | — |",
        "| Still open | 🟡 | — | — | — |",
    ])

    @staticmethod
    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    def test_every_reader_counts_two(self):
        import close  # noqa: E402 — beside this file
        lint = self.load("test_board_rows_lint", HERE.parent / "context-lint" / "lint.py")
        text_length = self.load("test_board_rows_text_length", HERE.parent / "context-lint" / "text_length.py")
        lines = self.BOARD.split("\n")
        with mock.patch.object(close, "status_columns", return_value=COLUMNS):
            self.assertEqual(close.green_count(lines), 2)
        self.assertEqual(sum(lint.is_closed_row(line, COLUMNS) for line in lines), 2)
        self.assertEqual(len(text_length.closed_rows(self.BOARD, COLUMNS)), 2)
        # Without the key each keeps its own rule — the 🟢 in cell 0 of the blocked row.
        with mock.patch.object(close, "status_columns", return_value=None):
            self.assertEqual(close.green_count(lines), 1)
        self.assertEqual(sum(lint.is_closed_row(line, None) for line in lines), 0)
        self.assertEqual(len(text_length.closed_rows(self.BOARD)), 0)


if __name__ == "__main__":
    unittest.main()
