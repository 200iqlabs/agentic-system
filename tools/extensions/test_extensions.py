"""Tests for extensions.py — run: tools/py -m unittest tools/extensions/test_extensions.py"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "extensions.py"
sys.path.insert(0, str(HERE))
import extensions  # noqa: E402

SCHEMA = "registry_path: context/tasks\nentity_roots: []\ndepartments:\n  roots: [departments]\n  marker: box.yaml\ncompany: company\n"
HEADER = "---\ndescription: rozszerzenie testowe\nupdated: 2026-10-14\n---\n\n"


class ExtensionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "tools" / "tasks").mkdir(parents=True)
        (self.root / "tools" / "tasks" / "schema.yaml").write_text(SCHEMA, encoding="utf-8")
        (self.root / "company").mkdir()
        for name in ("EXAMPLE_SALES", "EXAMPLE_MARKETING"):
            folder = self.root / "departments" / name
            folder.mkdir(parents=True)
            (folder / "box.yaml").write_text(f"name: {name}\n", encoding="utf-8")
        self.skill = self.root / "skills" / "sa-tasks"
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("---\nname: sa-tasks\n---\n\n# Zadania\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def extension(self, home: str, skill: str, body: str, header: str = HEADER) -> Path:
        folder = self.root / home / "extensions"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{skill}.md"
        path.write_text(header + body, encoding="utf-8")
        return path

    def hook(self, event: dict, *extra: str) -> dict | None:
        event.setdefault("cwd", str(self.root))
        out = subprocess.run([sys.executable, str(SCRIPT), "hook", "--root", str(self.root), *extra],
                             input=json.dumps(event), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout) if out.stdout.strip() else None

    def context(self, event: dict, *extra: str) -> str:
        answer = self.hook(event, *extra)
        self.assertIsNotNone(answer, "the hook said nothing")
        self.assertEqual(answer["hookSpecificOutput"]["hookEventName"], event["hook_event_name"])
        return answer["hookSpecificOutput"]["additionalContext"]

    @staticmethod
    def skill_event(skill: str) -> dict:
        return {"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": skill}}

    # --- what starts it -------------------------------------------------------------------------------------------

    def test_skill_tool_gets_the_company_file_then_the_departments_in_order(self):
        self.extension("departments/EXAMPLE_SALES", "sa-tasks", "Treść działu sprzedaży.\n")
        self.extension("company", "sa-tasks", "# Rozszerzenie Firmy\n\nTreść Firmy.\n")
        self.extension("departments/EXAMPLE_MARKETING", "sa-tasks", "Treść marketingu.\n")
        text = self.context(self.skill_event("sa-tasks"))
        firm = text.index("Treść Firmy.")
        marketing = text.index("Treść marketingu.")
        sales = text.index("Treść działu sprzedaży.")
        self.assertLess(firm, marketing)
        self.assertLess(marketing, sales)
        self.assertIn("[początek — Firma: company/extensions/sa-tasks.md]", text)
        self.assertIn("[początek — dział EXAMPLE_SALES — wiąże tylko przy pracy w tym dziale: "
                      "departments/EXAMPLE_SALES/extensions/sa-tasks.md]", text)
        self.assertIn("[koniec — departments/EXAMPLE_MARKETING/extensions/sa-tasks.md]", text)
        self.assertIn("wygrywa dział", text)
        self.assertIn("o procedurze rozstrzyga skill", text)

    def test_the_header_of_the_file_is_not_given_its_body_is(self):
        self.extension("company", "sa-tasks", "Treść Firmy.\n")
        text = self.context(self.skill_event("sa-tasks"))
        self.assertNotIn("description: rozszerzenie testowe", text)
        self.assertIn("Treść Firmy.", text)

    def test_company_file_alone_does_not_speak_of_departments(self):
        self.extension("company", "sa-tasks", "Treść Firmy.\n")
        text = self.context(self.skill_event("sa-tasks"))
        self.assertNotIn("wygrywa dział", text)
        self.assertIn("wygrywa rozszerzenie", text)

    def test_department_file_alone_is_given(self):
        self.extension("departments/EXAMPLE_MARKETING", "sa-tasks", "Tylko marketing.\n")
        text = self.context(self.skill_event("sa-tasks"))
        self.assertIn("Tylko marketing.", text)
        self.assertIn("wiąże tylko przy pracy w tym dziale", text)

    def test_prompt_opening_with_the_skill_gets_its_extensions(self):
        self.extension("company", "sa-tasks", "Treść Firmy.\n")
        self.assertIn("Treść Firmy.", self.context({"hook_event_name": "UserPromptSubmit", "prompt": "/sa-tasks dzisiaj"}))
        self.assertIn("Treść Firmy.", self.context({"hook_event_name": "UserPromptSubmit", "prompt": "  /sa-tasks"}))
        self.assertIsNone(self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "uruchom /sa-tasks"}))
        self.assertIsNone(self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "/sa-tasksy"}))

    def test_reading_a_skill_file_gets_the_extensions_of_its_folder(self):
        self.extension("company", "sa-tasks", "Treść Firmy.\n")
        relative = {"hook_event_name": "PostToolUse", "tool_name": "Read",
                    "tool_input": {"file_path": "skills/sa-tasks/SKILL.md"}}
        absolute = {"hook_event_name": "PostToolUse", "tool_name": "Read",
                    "tool_input": {"file_path": str(self.skill / "SKILL.md")}}
        self.assertIn("Treść Firmy.", self.context(relative))
        self.assertIn("Treść Firmy.", self.context(absolute))

    def test_reading_another_file_or_a_missing_skill_file_says_nothing(self):
        self.extension("company", "sa-tasks", "Treść Firmy.\n")
        other = self.root / "notatka.md"
        other.write_text("# notatka\n", encoding="utf-8")
        self.assertIsNone(self.hook({"hook_event_name": "PostToolUse", "tool_name": "Read",
                                     "tool_input": {"file_path": str(other)}}))
        self.assertIsNone(self.hook({"hook_event_name": "PostToolUse", "tool_name": "Read",
                                     "tool_input": {"file_path": str(self.root / "x" / "sa-tasks" / "SKILL.md")}}))

    # --- when it is silent ----------------------------------------------------------------------------------------

    def test_a_skill_without_an_extension_says_nothing(self):
        self.extension("company", "sa-ingest", "Treść innego skilla.\n")
        self.assertIsNone(self.hook(self.skill_event("sa-tasks")))

    def test_a_plugin_skill_or_a_strange_name_says_nothing(self):
        self.extension("company", "sa-tasks", "Treść Firmy.\n")
        self.assertIsNone(self.hook(self.skill_event("ss:cfo")))
        self.assertIsNone(self.hook(self.skill_event("../company/extensions/sa-tasks")))
        self.assertIsNone(self.hook({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                                     "tool_input": {"command": "ls"}}))

    def test_a_folder_without_the_department_marker_is_not_a_department(self):
        (self.root / "departments" / "BEZ_ZNACZNIKA").mkdir()
        self.extension("departments/BEZ_ZNACZNIKA", "sa-tasks", "Nie dział.\n")
        self.assertIsNone(self.hook(self.skill_event("sa-tasks")))

    def test_input_that_is_not_an_event_says_nothing_and_never_fails(self):
        for raw in ("", "nie json", "[1, 2]"):
            out = subprocess.run([sys.executable, str(SCRIPT), "hook", "--root", str(self.root)], input=raw,
                                 capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(out.stdout.strip(), "")

    # --- the limit ------------------------------------------------------------------------------------------------

    def test_a_file_too_long_for_the_hook_is_named_not_cut_and_the_next_file_is_still_whole(self):
        long_body = "Długa treść Firmy. " * 700          # about 13 300 characters
        self.extension("company", "sa-tasks", long_body + "KONIEC-FIRMY\n")
        self.extension("departments/EXAMPLE_SALES", "sa-tasks", "Krótka treść działu.\n")
        text = self.context(self.skill_event("sa-tasks"))
        self.assertLessEqual(extensions.size(text), extensions.MAX_CHARS)
        self.assertNotIn("Długa treść Firmy.", text)
        self.assertNotIn("KONIEC-FIRMY", text)
        self.assertIn("[Firma: company/extensions/sa-tasks.md — plik ma", text)
        self.assertIn("przeczytaj go w całości narzędziem Read", text)
        self.assertIn("Krótka treść działu.", text)

    def test_the_output_never_exceeds_the_limit_it_is_given(self):
        for home in ("company", "departments/EXAMPLE_SALES", "departments/EXAMPLE_MARKETING"):
            self.extension(home, "sa-tasks", f"Treść {home}. " * 60 + "\n")
        for limit in (9500, 3000, 1500, 900):
            text = self.context(self.skill_event("sa-tasks"), "--max-chars", str(limit))
            self.assertLessEqual(extensions.size(text), limit, limit)
        squeezed = self.context(self.skill_event("sa-tasks"), "--max-chars", "900")
        self.assertIn("tools/py tools/extensions/extensions.py where sa-tasks", squeezed)

    def test_two_files_that_fit_together_are_both_whole(self):
        self.extension("company", "sa-tasks", "A" * 3000 + "\n")
        self.extension("departments/EXAMPLE_MARKETING", "sa-tasks", "B" * 3000 + "\n")
        text = self.context(self.skill_event("sa-tasks"))
        self.assertIn("A" * 3000, text)
        self.assertIn("B" * 3000, text)

    def test_size_counts_as_the_harness_does(self):
        self.assertEqual(extensions.size("zażółć"), 6)
        self.assertEqual(extensions.size("🙂"), 2)

    def test_polish_plural(self):
        forms = ("plik", "pliki", "plików")
        self.assertEqual([extensions.plural(n, *forms) for n in (1, 2, 4, 5, 12, 22, 25)],
                         ["plik", "pliki", "pliki", "plików", "plików", "pliki", "plików"])

    # --- faults ---------------------------------------------------------------------------------------------------

    def test_an_unreadable_file_is_named_in_one_line(self):
        path = self.extension("company", "sa-tasks", "")
        path.write_bytes(b"\xff\xfe nie utf-8 \x80")
        text = self.context(self.skill_event("sa-tasks"))
        self.assertIn("company/extensions/sa-tasks.md — pliku nie dało się odczytać", text)

    def test_a_contract_that_cannot_be_read_is_said_once_for_a_started_skill(self):
        (self.root / "tools" / "tasks" / "schema.yaml").unlink()
        text = self.context(self.skill_event("sa-tasks"))
        self.assertIn("hak nie ustalił, gdzie leżą Firma i działy", text)
        self.assertIn("extensions/sa-tasks.md", text)
        self.assertIsNone(self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "zwykła wiadomość"}))

    # --- commands -------------------------------------------------------------------------------------------------

    def test_where_lists_the_files_and_fails_without_any(self):
        self.extension("company", "sa-tasks", "Treść Firmy.\n")
        self.extension("departments/EXAMPLE_SALES", "sa-tasks", "Treść działu.\n")
        out = subprocess.run([sys.executable, str(SCRIPT), "where", "sa-tasks", "--root", str(self.root)],
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.splitlines(),
                         ["company/extensions/sa-tasks.md", "departments/EXAMPLE_SALES/extensions/sa-tasks.md"])
        none = subprocess.run([sys.executable, str(SCRIPT), "where", "sa-ingest", "--root", str(self.root)],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(none.returncode, 1)
        self.assertEqual(none.stdout, "")

    def test_show_prints_what_the_hook_would_add(self):
        self.extension("company", "sa-tasks", "Treść Firmy.\n")
        out = subprocess.run([sys.executable, str(SCRIPT), "show", "sa-tasks", "--root", str(self.root)],
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout, self.context(self.skill_event("sa-tasks")))



DECLARED = """settings:
  sweep:
    description: how the sweep asks
    values: [task, ask]
    default: task
  in_ledger:
    description: consents also in the ledger
    values: [true, false]
    default: true
  plan_path:
    description: where the plan lies
    type: pattern
    required: [date]
    allowed: [person, date]
    default: "state/x/{person}/night-{date}.md"
"""


class SettingsTest(ExtensionsTest):
    """A skill declares its settings, an extension sets them (change skille-fundamentu-dla-instancji, D4)."""

    def setUp(self):
        super().setUp()
        (self.skill / "settings.yaml").write_text(DECLARED, encoding="utf-8")

    def run_settings(self, *extra: str) -> tuple[int, str]:
        out = subprocess.run([sys.executable, str(SCRIPT), "settings", "sa-tasks", "--root", str(self.root), *extra],
                             capture_output=True, text=True, encoding="utf-8")
        return out.returncode, out.stdout

    def values(self, *extra: str) -> dict:
        code, out = self.run_settings(*extra)
        self.assertEqual(code, 0, out)
        return json.loads(out)["values"]

    @staticmethod
    def block(text: str) -> str:
        return "Treść dla skilla.\n\n## Settings\n\n```yaml\n" + text + "```\n\n## Dalej\n\nInna treść.\n"

    def test_without_an_extension_the_defaults(self):
        self.assertEqual(self.values(), {"sweep": "task", "in_ledger": True,
                                         "plan_path": "state/x/{person}/night-{date}.md"})

    def test_an_extension_without_the_section_changes_nothing(self):
        self.extension("company", "sa-tasks", "Tylko treść.\n")
        self.assertEqual(self.values()["sweep"], "task")

    def test_the_company_sets_and_the_source_is_named(self):
        self.extension("company", "sa-tasks", self.block("sweep: ask\nin_ledger: false\nplan_path: x/_n-{date}.md\n"))
        code, out = self.run_settings()
        self.assertEqual(code, 0, out)
        data = json.loads(out)
        self.assertEqual(data["values"], {"sweep": "ask", "in_ledger": False, "plan_path": "x/_n-{date}.md"})
        self.assertEqual(data["sources"]["sweep"], "company/extensions/sa-tasks.md")

    def test_the_department_wins_only_when_named(self):
        self.extension("company", "sa-tasks", self.block("sweep: task\n"))
        self.extension("departments/EXAMPLE_SALES", "sa-tasks", self.block("sweep: ask\n"))
        self.assertEqual(self.values()["sweep"], "task")
        self.assertEqual(self.values("--department", "EXAMPLE_SALES")["sweep"], "ask")
        self.assertEqual(self.values("--department", "EXAMPLE_MARKETING")["sweep"], "task")

    def test_another_departments_values_are_checked_and_named(self):
        self.extension("departments/EXAMPLE_SALES", "sa-tasks", self.block("sweep: ask\n"))
        code, out = self.run_settings()
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["unapplied"], {"EXAMPLE_SALES": {"sweep": "ask"}})
        self.extension("departments/EXAMPLE_SALES", "sa-tasks", self.block("sweep: always\n"))
        code, out = self.run_settings()
        self.assertEqual(code, 1, "a department's file is checked even when not applied")
        self.assertIn("sweep: always", out)

    def test_an_unknown_department_is_refused(self):
        code, out = self.run_settings("--department", "NOPE")
        self.assertEqual(code, 1)
        self.assertIn("NOPE", out)

    def test_a_misspelt_name_is_refused(self):
        self.extension("company", "sa-tasks", self.block("sweeep: ask\n"))
        code, out = self.run_settings()
        self.assertEqual(code, 1)
        self.assertIn("`sweeep` is not a setting of sa-tasks", out)

    def test_a_value_outside_the_list_is_refused(self):
        self.extension("company", "sa-tasks", self.block("sweep: always\n"))
        code, out = self.run_settings()
        self.assertEqual(code, 1)
        self.assertIn("`sweep: always` is not one of", out)

    def test_a_pattern_needs_its_placeholder_once_and_no_other(self):
        for bad in ("x/plan.md", "x/{date}-{date}.md", "x/{who}-{date}.md"):
            self.extension("company", "sa-tasks", self.block(f"plan_path: {bad}\n"))
            code, out = self.run_settings()
            self.assertEqual(code, 1, bad)
            self.assertIn("plan_path", out)

    def test_a_section_without_a_block_or_with_broken_yaml_is_refused(self):
        for body in ("## Settings\n\nsweep: ask\n", self.block("sweep: [ask\n"), self.block("- ask\n")):
            self.extension("company", "sa-tasks", body)
            code, _ = self.run_settings()
            self.assertEqual(code, 1, body)

    def test_a_skill_without_declarations_refuses_any_value(self):
        (self.skill / "settings.yaml").unlink()
        self.assertEqual(self.values(), {})
        self.extension("company", "sa-tasks", self.block("sweep: ask\n"))
        code, out = self.run_settings()
        self.assertEqual(code, 1)
        self.assertIn("declared: none", out)

    def test_the_hook_still_gives_the_whole_text_with_the_block(self):
        self.extension("company", "sa-tasks", self.block("sweep: ask\n"))
        text = self.context(self.skill_event("sa-tasks"))
        self.assertIn("sweep: ask", text)
        self.assertIn("Inna treść.", text)

if __name__ == "__main__":
    unittest.main()
