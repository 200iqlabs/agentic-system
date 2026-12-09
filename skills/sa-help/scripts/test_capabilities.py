"""Tests of the capability list — every case on a throwaway repository.

    tools/py -m unittest skills/sa-help/scripts/test_capabilities.py
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import capabilities  # noqa: E402

SCHEMA = """\
entity_roots: []
departments:
  roots: [departments]
  marker: box.yaml
  projects_dir: projects
template_example_entity: departments/EXAMPLE
"""

def skill_text(name: str, description: str, *, area: str | None = None, user_only: bool = False) -> str:
    header = f"---\nname: {name}\ndescription: '{description}'\n"
    if user_only:
        header += "disable-model-invocation: true\n"
    if area:
        header += f'metadata:\n  contract: "1"\n  area: {area}\n  gates: "none"\n'
    return header + f"---\n\n# {name}\n\nSteps.\n"


class Tree(unittest.TestCase):
    """A repository with a foundation, a company, two departments (one the template's example), a local and an
    external source and a plugin source that is not on the station."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        reader, problem = capabilities.load_reader()
        self.assertIsNone(problem)
        # The foundation's processes are read from beside the real validator; the tests use their own.
        patcher = mock.patch.object(reader, "FOUNDATION_PROCESSES", self.root / "foundation-processes.yaml")
        patcher.start()
        self.addCleanup(patcher.stop)

        self.write("tools/tasks/schema.yaml", SCHEMA)
        self.write("skills-config.yaml",
                   "foundation: skills\n"
                   "sources:\n  - path: local-skills\n    kind: local\n  - path: vendor/skills\n    kind: external\n"
                   "plugin_sources:\n  - ../no-such-plugin/skills\n")
        self.write("foundation-processes.yaml", "processes: []\n")
        self.skill("skills/sa-tasks", "Manage the task registry, e.g. create a task. Use when asked.",
                   area="task-registry")
        self.skill("skills/sa-help", "The one entry point for help. Started only by the person.",
                   area="user-guidance", user_only=True)
        self.skill("skills/sa-plain", "A skill outside the contract. It has no area.")
        self.write("company/company.yaml", "prefix: org\nprocesses: [month-close]\n")
        self.skill("company/skills/org-budget", "Closes the month. Use at month end.", area="month-close")
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\nprocesses: [outreach, demo]\n")
        self.skill("departments/SALES/skills/sales-outreach-day", "Runs the outreach day. Use every morning.",
                   area="outreach")
        self.skill("departments/SALES/skills/sales-sync", "Mirrors the CRM.", area="crm-sync")
        self.write("departments/EXAMPLE/box.yaml", "name: EXAMPLE\nprefix: example\n")
        self.skill("departments/EXAMPLE/skills/example-demo", "Shows how a skill looks.")
        self.skill("local-skills/sa-waiting", "Waits for its move. Truly.")
        self.skill("vendor/skills/vendor-secret", "Not listed.")

    # helpers ---------------------------------------------------------------
    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def skill(self, rel: str, description: str, **kwargs) -> None:
        self.write(f"{rel}/SKILL.md", skill_text(rel.rsplit("/", 1)[1], description, **kwargs))

    def args(self, *extra: str, rhythms: bool = True) -> list[str]:
        base = ["--root", str(self.root), "--config", str(self.root / "skills-config.yaml")]
        return base + list(extra)

    def run_main(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = capabilities.main(argv)
            except SystemExit as exc:       # argparse refuses an argument by exiting
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def markdown(self, *extra: str, rhythms: bool = True) -> str:
        code, out, err = self.run_main(self.args(*extra, rhythms=rhythms))
        self.assertEqual(code, 0, err)
        return out

    def data(self, *extra: str) -> dict:
        code, out, err = self.run_main(self.args("--json", *extra))
        self.assertEqual(code, 0, err)
        return json.loads(out)


class Skills(Tree):
    def test_layers_come_in_order_and_external_sources_are_only_named(self):
        report = self.data()
        keys = [layer["key"] for layer in report["skills"]["layers"]]
        self.assertEqual(keys, ["foundation", "company", "department:EXAMPLE", "department:SALES",
                                "local:local-skills"])
        names = {s["name"] for layer in report["skills"]["layers"] for s in layer["skills"]}
        self.assertNotIn("vendor-secret", names)
        not_listed = {s["path"]: s for s in report["skills"]["not_listed"]}
        self.assertEqual(not_listed["vendor/skills"]["count"], 1)
        self.assertFalse(not_listed["../no-such-plugin/skills"]["present"])
        text = self.markdown()
        self.assertIn("Not listed here", text)
        self.assertIn("`../no-such-plugin/skills` (plugin, not on this station)", text)

    def test_a_skill_shows_its_first_sentence_under_its_area(self):
        text = self.markdown()
        self.assertIn("*task-registry*\n- `sa-tasks` — Manage the task registry, e.g. create a task.\n", text)
        self.assertIn("*no area*\n- `sa-plain` — A skill outside the contract.\n", text)

    def test_a_skill_only_the_person_starts_is_shown_as_a_command(self):
        text = self.markdown()
        self.assertIn("- `/sa-help` — The one entry point for help. · only the person starts it", text)
        skill = next(s for layer in self.data()["skills"]["layers"] for s in layer["skills"] if s["name"] == "sa-help")
        self.assertTrue(skill["user_only"])

    def test_the_template_example_department_is_marked(self):
        self.assertIn("### Department EXAMPLE (the template's example) — 1", self.markdown())

    def test_a_long_first_sentence_is_cut_in_the_markdown_and_whole_in_json(self):
        long = "Does " + "a great many things " * 20 + "in one go. Use rarely."
        self.skill("skills/sa-long", long)
        line = next(l for l in self.markdown().splitlines() if "`sa-long`" in l)
        self.assertTrue(line.endswith("…"))
        self.assertLessEqual(len(line), capabilities.SUMMARY_MAX + len("- `sa-long` — "))
        skill = next(s for layer in self.data()["skills"]["layers"] for s in layer["skills"] if s["name"] == "sa-long")
        self.assertTrue(skill["summary"].endswith("in one go."))

    def test_an_unreadable_header_is_listed_with_its_problem(self):
        self.write("skills/sa-bad/SKILL.md", "no front matter here\n")
        self.assertIn("- `sa-bad` — the header cannot be read: no front matter", self.markdown())


class Filters(Tree):
    def test_one_department(self):
        report = self.data("--layer", "department:sales")
        self.assertEqual([layer["key"] for layer in report["skills"]["layers"]], ["department:SALES"])
        self.assertEqual(report["skills"]["not_listed"], [])

    def test_one_area(self):
        report = self.data("--area", "outreach")
        names = [s["name"] for layer in report["skills"]["layers"] for s in layer["skills"]]
        self.assertEqual(names, ["sales-outreach-day"])
        self.assertEqual([p["name"] for e in report["processes"]["layers"] for p in e["processes"]], ["outreach"])

    def test_an_area_nobody_has_names_the_areas_there_are(self):
        text = self.markdown("--area", "astrology")
        self.assertIn("No skill has the area `astrology`. The areas: crm-sync, month-close, outreach", text)

    def test_an_unknown_department_is_a_bad_argument(self):
        code, _, err = self.run_main(self.args("--layer", "department:NOPE"))
        self.assertEqual(code, 2)
        self.assertIn("EXAMPLE, SALES", err)

    def test_a_layer_in_no_known_form_is_a_bad_argument(self):
        code, _, err = self.run_main(self.args("--layer", "everything"))
        self.assertEqual(code, 2)
        self.assertIn("not a layer", err)

    def test_an_unreadable_configuration_is_a_bad_argument(self):
        self.write("skills-config.yaml", "no_such_key: 1\n")
        code, _, err = self.run_main(self.args())
        self.assertEqual(code, 2)
        self.assertIn("unknown key", err)


class Processes(Tree):
    def test_a_department_lists_its_processes_with_their_skills(self):
        text = self.markdown()
        self.assertIn("### Department SALES · `departments/SALES/box.yaml`\n"
                      "- **outreach** — `sales-outreach-day`\n"
                      "- **demo** — no skill has this area yet\n", text)

    def test_the_company_lists_its_processes_too(self):
        self.assertIn("- **month-close** — `org-budget`", self.markdown())

    def test_layers_with_no_or_an_empty_list_are_named_once(self):
        self.assertIn("Declaring no processes: Foundation, Department EXAMPLE (the template's example).", self.markdown())

    def test_a_list_the_validator_cannot_use_is_said(self):
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\nprocesses: Outreach\n")
        self.assertIn("- the list cannot be used: `processes` must be a list", self.markdown())




class MissingSources(Tree):
    def test_no_company_and_no_departments_still_lists_the_rest(self):
        for rel in ("company/company.yaml", "company/skills/org-budget/SKILL.md"):
            (self.root / rel).unlink()
        (self.root / "tools/tasks/schema.yaml").unlink()
        code, out, err = self.run_main(self.args("--schema", str(self.root / "tools/tasks/schema.yaml")))
        self.assertEqual(code, 0, err)
        self.assertIn("`sa-tasks`", out)
        self.assertIn("note: the entity layout could not be read", out)
        self.assertNotIn("Department SALES", out)
        self.assertIn("No skills yet: Company (`company/skills`)", out)

    def test_a_missing_skill_reader_is_a_note(self):
        with mock.patch.object(capabilities, "load_reader", return_value=(None, "the skill reader is missing")):
            code, out, _ = self.run_main(self.args())
        self.assertEqual(code, 0)
        self.assertIn("note: the skill reader is missing", out)


class Sentences(unittest.TestCase):
    def test_an_abbreviation_does_not_end_the_sentence(self):
        self.assertEqual(capabilities.first_sentence("Lists things, e.g. tasks. Then more."),
                         "Lists things, e.g. tasks.")

    def test_a_closing_quote_stays_with_its_sentence(self):
        self.assertEqual(capabilities.first_sentence('Says "hello." Then more.'), 'Says "hello."')

    def test_text_with_no_sentence_end_is_returned_whole(self):
        self.assertEqual(capabilities.first_sentence("  No end\n here  "), "No end here")

    def test_a_dotted_name_is_not_a_sentence_end(self):
        self.assertEqual(capabilities.first_sentence("Reads config.yaml first. Then works."), "Reads config.yaml first.")


if __name__ == "__main__":
    unittest.main()
