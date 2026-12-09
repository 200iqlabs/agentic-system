"""Tests of the guard against hand-written decision registers (tools/decisions/registers.py).

    tools/py -m unittest tools/decisions/tests/test_registers.py
"""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import decisions  # noqa: E402
import registers  # noqa: E402

MEETING = """# Notatka

### Decyzje podjęte na spotkaniu

- Wyłączamy Meta Ads → `company`
- Cena pudełka do ustalenia → `EXAMPLE_DEPARTMENT`
"""
MEETING_LINKED = """# Notatka

### Decyzje podjęte na spotkaniu

- Wyłączamy Meta Ads → [D901](../decisions/wylaczamy-meta-ads.md)
- Cena pudełka do ustalenia → [D902](../../departments/EXAMPLE_DEPARTMENT/decisions/cena.md)
"""
TABLE = """# Ustalenia

| Data | Decyzja | Kto |
|---|---|---|
| 2026-10-01 | Idziemy pełną ścieżką migracji, bez obejść | Alice |
| 2026-10-02 | Raport tygodniowy w poniedziałek rano | Bob |
"""
VERDICTS = """# Przegląd

| Data | Decyzja | Kto |
|---|---|---|
| 2026-10-01 | keep | Alice |
| 2026-10-02 | drop | Bob |
"""
QUESTIONS = """# Notatka

## Decyzje do podjęcia

- Czy wyłączamy Meta Ads?
- Jaka cena pudełka?
"""


def strong(path: str, text: str) -> list[dict]:
    return [f for f in registers.detect(path, text, check_scope=False, root=Path("/nonexistent"))
            if f["strength"] == "strong"]


class Detect(unittest.TestCase):
    def test_section_of_plain_entries_is_a_register(self):
        found = strong("company/meetings/2026-10-15-daily.md", MEETING)
        self.assertEqual([(f["kind"], f["entries"]) for f in found], [("section-register", 2)])

    def test_section_of_links_to_decision_files_is_not(self):
        self.assertEqual(strong("company/meetings/2026-10-15-daily.md", MEETING_LINKED), [])

    def test_table_with_decision_date_and_author(self):
        found = strong("departments/X/data/ustalenia.md", TABLE)
        self.assertEqual([(f["kind"], f["entries"]) for f in found], [("table-register", 2)])

    def test_verdict_column_is_not_a_register(self):
        self.assertEqual(strong("departments/X/data/przeglad.md", VERDICTS), [])

    def test_section_of_questions_is_not_a_register(self):
        self.assertEqual(strong("company/meetings/2026-10-15-daily.md", QUESTIONS), [])

    def test_code_block_is_skipped(self):
        self.assertEqual(strong("departments/X/data/wzor.md", "# Wzór\n\n```markdown\n" + MEETING + "```\n"), [])

    def test_generated_view_is_left_to_decisions_check(self):
        text = "---\ndescription: x\n---\n\n<!-- AUTO:START -->\n" + TABLE + "<!-- AUTO:END -->\n"
        self.assertEqual(registers.detect("departments/X/data/rejestr-decyzji.md", text, check_scope=False,
                                          root=Path("/nonexistent")), [])


class DrawnIds(unittest.TestCase):
    """An entry citing a drawn decision id the series register holds is a reference, as one citing `D<n>` is."""

    def test_a_drawn_id_of_the_series_is_a_reference_and_its_number_alone_is_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "registry/decisions").mkdir(parents=True)
            (root / "registry/decisions/_index.md").write_text(
                "| # | Data | Encja | Stan | Decyzja |\n|---|---|---|---|---|\n"
                "| D12 | 2026-10-01 | company | przyjęta | [x](../../company/decisions/x.md) |\n"
                "| org-D4821 | 2026-10-25 | company | przyjęta | [y](../../company/decisions/y.md) |\n", encoding="utf-8")
            registers.series_ids.cache_clear()
            self.assertEqual(registers.series_ids(str(root)), frozenset({"D12", "org-D4821"}))
            self.assertTrue(registers._is_ref("Wyłączamy Meta Ads (org-D4821)", root))
            self.assertTrue(registers._is_ref("Cena pudełka (D12)", root))
            self.assertFalse(registers._is_ref("Cena pudełka (D4821)", root))
            self.assertFalse(registers._is_ref("Cena pudełka (alpha-D4821)", root))
            registers.series_ids.cache_clear()


class Scope(unittest.TestCase):
    def test_phase_one_zones_are_out(self):
        for path in ("departments/X/tasks/a.md", "outputs/business/a.md", "tools/decisions/README.md",
                     "skills/sa-x/SKILL.md", "departments/X/decisions/a.md", "departments/X/archive/a.md",
                     "departments/X/_index.md", "company/meetings/meeting-analysis/note-template.md"):
            self.assertIsNotNone(registers.excluded(path, root=Path("/nonexistent")), path)

    def test_knowledge_files_are_in(self):
        for path in ("departments/X/data/a.md", "company/meetings/2026-10-15-daily.md", "FOUNDATION.md"):
            self.assertIsNone(registers.excluded(path, root=Path("/nonexistent")), path)


class Compare(unittest.TestCase):
    R = Path("/nonexistent")

    def test_new_register_is_reported(self):
        hit = registers.compare("company/meetings/a.md", None, MEETING, root=self.R)
        self.assertEqual((hit["before"], hit["after"]), (0, 2))

    def test_entry_turned_into_link_passes(self):
        half = MEETING.replace("→ `company`", "→ [D901](../decisions/a.md)")
        self.assertIsNone(registers.compare("company/meetings/a.md", MEETING, half, root=self.R))

    def test_reworded_entry_passes(self):
        reworded = MEETING.replace("Wyłączamy Meta Ads", "Wyłączamy kampanie Meta Ads")
        self.assertIsNone(registers.compare("company/meetings/a.md", MEETING, reworded, root=self.R))

    def test_added_entry_is_reported(self):
        more = MEETING + "- Raport w poniedziałek → `company`\n"
        hit = registers.compare("company/meetings/a.md", MEETING, more, root=self.R)
        self.assertEqual((hit["before"], hit["after"]), (2, 3))


class Repo(unittest.TestCase):
    """A small repository: the baseline, the linter's check and the hook's comparison."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.write("company/meetings/2026-10-01-daily.md", MEETING)
        self.write("departments/X/data/ustalenia.md", TABLE)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.baseline = self.root / "known.yaml"

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *argv):
        subprocess.run(["git", "-C", str(self.root), *argv], check=True, capture_output=True)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_cmd(self, *argv) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = registers.main(["--root", str(self.root), "--baseline", str(self.baseline), *argv])
        return code, out.getvalue()

    def test_first_baseline_takes_everything_and_lint_is_clean(self):
        self.assertEqual(self.run_cmd("baseline", "--write")[0], 0)
        self.assertEqual(registers.load_baseline(self.baseline),
                         {"company/meetings/2026-10-01-daily.md": 2, "departments/X/data/ustalenia.md": 2})
        self.assertEqual(self.run_cmd("lint"), (0, ""))

    def test_new_and_grown_registers_are_errors_and_a_gone_one_a_warning(self):
        self.run_cmd("baseline", "--write")
        self.write("company/meetings/2026-10-16-daily.md", MEETING)
        self.write("departments/X/data/ustalenia.md", TABLE + "| 2026-10-03 | Nowy cennik od listopada dla klientów | Alice |\n")
        self.write("company/meetings/2026-10-01-daily.md", MEETING_LINKED)
        self.git("add", "-A")
        code, out = self.run_cmd("lint")
        self.assertEqual(code, 1)
        lines = sorted(line.split("\t")[:3] for line in out.splitlines())
        self.assertEqual(lines, [["ERROR", "grown-register", "departments/X/data/ustalenia.md"],
                                 ["ERROR", "new-register", "company/meetings/2026-10-16-daily.md"],
                                 ["WARN", "stale-known", "company/meetings/2026-10-01-daily.md"]])

    def test_baseline_write_lowers_and_drops_but_takes_new_only_when_accepted(self):
        self.run_cmd("baseline", "--write")
        self.write("company/meetings/2026-10-16-daily.md", MEETING)
        self.write("company/meetings/2026-10-01-daily.md", MEETING_LINKED)
        self.git("add", "-A")
        code, out = self.run_cmd("baseline", "--write")
        self.assertEqual(code, 0)
        self.assertIn("not taken in", out)
        self.assertEqual(registers.load_baseline(self.baseline), {"departments/X/data/ustalenia.md": 2})
        self.run_cmd("baseline", "--write", "--accept", "company/meetings/2026-10-16-daily.md")
        self.assertIn("company/meetings/2026-10-16-daily.md", registers.load_baseline(self.baseline))

    def test_staged_warns_on_an_added_entry_and_passes_a_rename(self):
        self.git("mv", "departments/X/data/ustalenia.md", "departments/X/data/ustalenia-2026.md")
        self.assertEqual(self.run_cmd("staged"), (0, ""))
        self.write("company/meetings/2026-10-01-daily.md", MEETING + "- Raport w poniedziałek → `company`\n")
        self.git("add", "-A")
        code, out = self.run_cmd("staged")
        self.assertEqual(code, 1)
        self.assertIn("company/meetings/2026-10-01-daily.md", out)
        self.assertIn("2 → 3", out)


class ViewsLintLine(unittest.TestCase):
    def test_problem_naming_a_file(self):
        self.assertEqual(decisions.lint_line("departments/X/decisions/a.md: no `Decision` section", "v.md"),
                         "ERROR\tdecision-views\tdepartments/X/decisions/a.md\tno `Decision` section")

    def test_problem_naming_no_file_speaks_of_the_view(self):
        self.assertEqual(decisions.lint_line("refused: the view is broken", "departments/X/data/rejestr-decyzji.md"),
                         "ERROR\tdecision-views\tdepartments/X/data/rejestr-decyzji.md\trefused: the view is broken")


if __name__ == "__main__":
    unittest.main()
