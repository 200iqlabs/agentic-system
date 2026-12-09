"""Tests of the skill validator — every case on a throwaway repository.

    tools/py -m unittest template/skills/sa-skill-creator/scripts/test_validate.py   (from a consuming repository)
    tools/py -m unittest skills/sa-skill-creator/scripts/test_validate.py            (from the template's own root)
"""

from __future__ import annotations

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lesson_bank  # noqa: E402
import validate  # noqa: E402

# The bash on PATH: a bare "bash" makes Windows start WSL's bash from System32, which sees no Windows paths.
BASH = shutil.which("bash") or "bash"

SCHEMA = """\
entity_roots: []
departments:
  roots: [departments]
  marker: box.yaml
  projects_dir: projects
template_example_entity: departments/EXAMPLE
"""

CONTRACT_BODY = """\
# {name}

Steps.

## Output contract

A file at `out/result.md` with a `status:` header; `scripts/` holds nothing to check it with.

## Gates

None — the skill only reads. (In the tests that name rows: consent-to-act, skill-change, no-such-row.)

## Edge cases

Handled, deliberately not handled, unresolved — stop and ask.

## After the run

Record a case in the lesson bank when the run was overruled — `lessons.yaml` beside this file, or
`lessons/{name}.yaml` at the repository root for a foundation skill.
"""


GATES_TEXT = "None — the skill only reads. (In the tests that name rows: consent-to-act, skill-change, no-such-row.)\n"


def skill_text(name: str, *, description: str = "Does one thing. Use when asked for that thing.",
               contract: bool = False, area: str | None = "sales-outreach", gates: str | None = "none",
               body: str | None = None, extra_header: str = "") -> str:
    header = f"---\nname: {name}\ndescription: '{description}'\n{extra_header}"
    if contract:
        header += 'metadata:\n  contract: "1"\n'
        if area is not None:
            header += f"  area: {area}\n"
        if gates is not None:
            header += f'  gates: "{gates}"\n'
    header += "---\n\n"
    if body is None:
        body = CONTRACT_BODY.format(name=name) if contract else f"# {name}\n\nSteps.\n"
    return header + body


class Repo(unittest.TestCase):
    """A repository with a foundation source, one department and one local source."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.write("tools/tasks/schema.yaml", SCHEMA)
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\n")
        self.config = dict(validate.DEFAULTS, foundation="skills", sources=[{"path": "local-skills", "kind": "local"}])

    # helpers ---------------------------------------------------------------
    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def skill(self, source: str, name: str, **kwargs) -> str:
        rel = f"{source}/{name}"
        self.write(f"{rel}/SKILL.md", skill_text(name, **kwargs))
        if kwargs.get("contract") and source != "skills":      # a foundation skill's absent bank is an empty one
            self.write(f"{rel}/lessons.yaml", lesson_bank.dump(lesson_bank.empty(name)))
        return rel

    def bank_file(self, rel: str) -> Path:
        """Where the bank of the skill at `rel` lies: the root for a foundation skill (`skills` here), else beside it."""
        source, name = rel.rsplit("/", 1)
        if source == "skills":
            return self.root / "lessons" / f"{name}.yaml"
        return self.root / rel / "lessons.yaml"

    def put_bank(self, rel: str, doc: dict) -> Path:
        target = self.bank_file(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(lesson_bank.dump(doc), encoding="utf-8")
        return target

    def run_validator(self, **kwargs):
        skills, loose, notes, _ = validate.run(self.root, self.config, **kwargs)
        self.notes = notes
        return loose + [f for s in skills for f in s.findings]

    def errors(self, **kwargs) -> list[str]:
        return [f"[{f.check}] {f.message}" for f in self.run_validator(**kwargs) if f.level == "ERROR"]

    def warnings(self, **kwargs) -> list[str]:
        return [f"[{f.check}] {f.message}" for f in self.run_validator(**kwargs) if f.level == "WARN"]

    def assertError(self, check: str, fragment: str = "", **kwargs):
        found = self.errors(**kwargs)
        self.assertTrue(any(e.startswith(f"[{check}]") and fragment in e for e in found),
                        f"no [{check}] error holding {fragment!r} in {found}")


class EverySkill(Repo):
    def test_a_skill_outside_the_contract_passes_the_base_checks(self):
        self.skill("skills", "sa-alpha")
        self.skill("departments/SALES/skills", "sales-day")
        self.skill("local-skills", "helper")
        self.assertEqual(self.errors(), [])

    def test_the_name_is_the_folder_name(self):
        self.write("skills/sa-alpha/SKILL.md", skill_text("alpha"))
        self.assertError("name", "the folder is `sa-alpha`")

    def test_a_header_that_is_not_yaml_is_an_error_with_the_way_out(self):
        self.write("skills/sa-alpha/SKILL.md", "---\nname: sa-alpha\ndescription: Does it: all of it\n---\n\nbody\n")
        self.assertError("header", "quote a value")

    def test_a_missing_description_is_an_error(self):
        self.write("skills/sa-alpha/SKILL.md", "---\nname: sa-alpha\n---\n\nbody\n")
        self.assertError("header", "`description` is missing")

    def test_a_folder_without_the_skill_file_is_reported_not_judged(self):
        self.write("skills/sa-alpha/notes.md", "x")
        self.assertEqual(self.errors(), [])
        self.assertTrue(any("no SKILL.md" in w for w in self.warnings()))

    def test_a_workspace_folder_is_skipped(self):
        self.write("skills/sa-alpha-workspace/evals.json", "{}")
        self.assertEqual(self.run_validator(), [])

    def test_a_long_description_warns_outside_the_contract_and_fails_under_it(self):
        long = "x" * 1100
        self.skill("skills", "sa-alpha", description=long)
        self.assertEqual(self.errors(), [])
        self.assertTrue(any(w.startswith("[description-length]") for w in self.warnings()))
        self.skill("skills", "sa-alpha", description=long, contract=True)
        self.assertError("description-length", "1100 characters")

    def test_a_description_of_exactly_250_characters_passes_under_the_contract_and_251_fails(self):
        self.skill("skills", "sa-alpha", description="x" * 250, contract=True)
        self.assertEqual([e for e in self.errors() if "description-length" in e], [])
        self.assertEqual([w for w in self.warnings() if "description-length" in w], [])
        self.skill("skills", "sa-alpha", description="x" * 251, contract=True)
        self.assertError("description-length", "251 characters")

    def test_a_skill_md_past_the_character_limit_warns_and_never_fails(self):
        # Short lines, so only the character limit (not the line limit) can trip.
        body = "# sa-alpha\n\n" + ("ąę word " * 9 + "\n") * 240
        self.skill("skills", "sa-alpha", body=body)
        length = len(skill_text("sa-alpha", body=body))
        self.assertGreater(length, 15000)
        self.assertEqual([e for e in self.errors() if "[length]" in e], [])
        self.assertTrue(any(w.startswith("[length]") and f"{length} characters" in w for w in self.warnings()))

    def test_a_skill_md_within_the_character_limit_draws_no_length_warning(self):
        body = "# sa-alpha\n\n" + ("ąę word " * 9 + "\n") * 150
        self.skill("skills", "sa-alpha", body=body)
        self.assertLess(len(skill_text("sa-alpha", body=body)), 15000)
        self.assertEqual([w for w in self.warnings() if w.startswith("[length]")], [])

    def test_the_character_limit_is_configurable(self):
        self.skill("skills", "sa-alpha", body="# sa-alpha\n\n" + "x" * 200 + "\n")
        self.assertEqual([w for w in self.warnings() if w.startswith("[length]")], [])
        self.config.update(validate.load_config(str(self.write("config.yaml", "skill_chars_warn: 100\n"))),
                           foundation="skills", sources=[{"path": "local-skills", "kind": "local"}])
        self.assertTrue(any(w.startswith("[length]") for w in self.warnings()))


class Placement(Repo):
    def test_a_foundation_skill_carries_the_foundation_prefix(self):
        self.skill("skills", "alpha")
        self.assertError("placement", "starts with `sa-`")

    def test_a_department_skill_carries_the_department_prefix(self):
        self.skill("departments/SALES/skills", "day")
        self.assertError("placement", "starts with `sales-`")

    def test_a_local_skill_carries_neither(self):
        self.skill("local-skills", "sa-helper")
        self.assertError("placement", "belongs to foundation skills")
        self.skill("local-skills", "sales-helper")
        self.assertError("placement", "belongs to a department")

    def test_an_exception_needs_a_reason_and_silences_the_check(self):
        self.skill("local-skills", "sa-helper")
        self.config["placement_exceptions"] = [{"skill": "sa-helper", "reason": "moves with its tool"}]
        self.assertEqual(self.errors(), [])
        config = self.write("config.yaml", "placement_exceptions:\n  - skill: sa-helper\n")
        with self.assertRaises(validate.Unusable):
            validate.load_config(str(config))

    def test_an_unknown_configuration_key_is_refused(self):
        config = self.write("config.yaml", "sorces: []\n")
        with self.assertRaises(validate.Unusable):
            validate.load_config(str(config))

    def test_an_own_skill_in_the_foundation_source_is_told_its_two_homes(self):
        self.skill("skills", "report")
        self.assertError("placement", "the `skills/` folder of the department")
        self.assertError("placement", "`company/skills/`")


class TransitionalSource(Repo):
    """A repository's own source (`kind: local`) is transitional: the home of an own skill is a department or the
    company."""

    def placement(self, level: str) -> list[str]:
        return [f.message for f in self.run_validator() if f.check == "placement" and f.level == level]

    def test_a_skill_in_it_draws_a_warning_naming_both_homes(self):
        self.skill("local-skills", "helper")
        self.assertEqual(self.errors(), [])
        warned = self.placement("WARN")
        self.assertEqual(len(warned), 1)
        self.assertIn("`local-skills` is a transitional source", warned[0])
        self.assertIn("the `skills/` folder of the department", warned[0])
        self.assertIn("`company/skills/`", warned[0])

    def test_the_warning_leaves_the_exit_code_at_zero(self):
        self.skill("local-skills", "helper")
        config = self.write("config.yaml", "foundation: skills\nsources:\n  - path: local-skills\n    kind: local\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = validate.main(["--root", str(self.root), "--config", str(config)])
        self.assertEqual(code, 0)
        self.assertIn("[placement]", out.getvalue())

    def test_an_exception_silences_the_warning(self):
        self.skill("local-skills", "helper")
        self.config["placement_exceptions"] = [{"skill": "helper", "reason": "moves with its task"}]
        self.assertEqual(self.placement("WARN"), [])

    def test_the_company_prefix_does_not_belong_in_it(self):
        self.write("company/company.yaml", "prefix: firma\n")
        self.skill("local-skills", "firma-helper")
        self.assertError("placement", "the prefix `firma-` belongs to the company")
        self.assertEqual(self.placement("WARN"), [])


class Company(Repo):
    """The company's skills: `company/skills`, judged by the prefix and processes of `company/company.yaml`."""

    SRC = "company/skills"

    def setUp(self):
        super().setUp()
        self.write("company/company.yaml", "prefix: firma\n")

    def inventory(self) -> dict:
        _, _, _, inventory = validate.run(self.root, self.config, read_all=True)
        return inventory

    def test_a_skill_with_the_company_prefix_passes_and_is_listed_as_the_companys(self):
        rel = self.skill(self.SRC, "firma-finanse")
        self.assertEqual(self.run_validator(), [])
        inventory = self.inventory()
        self.assertEqual({s.rel: (s.source.path, s.source.kind) for s in inventory["every"]}[rel],
                         ("company/skills", "company"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            validate.print_list(inventory)
        self.assertIn("| `firma-finanse` | `company/skills` | company |", out.getvalue())

    def test_without_the_company_file_every_company_skill_is_told_to_declare_the_prefix(self):
        (self.root / "company" / "company.yaml").unlink()
        self.skill(self.SRC, "firma-finanse")
        self.skill(self.SRC, "firma-raport")
        found = [e for e in self.errors() if e.startswith("[placement]")]
        self.assertEqual(len(found), 2)
        self.assertTrue(all("`company/company.yaml` does not exist" in e and "`prefix: <word>`" in e for e in found))
        self.write("company/company.yaml", "processes: [close]\n")
        self.assertError("placement", "`company/company.yaml` declares no `prefix`")

    def test_a_skill_without_the_company_prefix(self):
        self.skill(self.SRC, "raport")
        self.assertError("placement", "a company skill starts with `firma-`")

    def test_a_prefix_of_a_department_fails_every_company_skill_and_names_the_department(self):
        self.write("company/company.yaml", "prefix: sales\n")
        first = self.skill(self.SRC, "sales-report")
        second = self.skill(self.SRC, "sales-close")
        found = [f for f in self.run_validator() if f.check == "placement" and f.level == "ERROR"]
        self.assertEqual(sorted(f.where for f in found), sorted([first, second]))
        self.assertTrue(all("the department departments/SALES" in f.message for f in found))

    def test_the_foundations_prefix_is_not_the_companys(self):
        self.write("company/company.yaml", "prefix: sa\n")
        self.skill(self.SRC, "sa-report")
        self.assertError("placement", "is the foundation's")

    def test_the_company_folder_comes_from_the_configuration(self):
        self.write("org/company.yaml", "prefix: org\n")
        rel = self.skill("org/skills", "org-report")
        self.config["company"] = "org"
        self.assertEqual(self.errors(), [])
        self.assertEqual({s.rel: s.source.kind for s in self.inventory()["every"]}[rel], "company")
        for value in ("company: []\n", "company: ''\n"):
            with self.subTest(value=value), self.assertRaises(validate.Unusable):
                validate.load_config(str(self.write("config.yaml", value)))

    def test_a_company_skills_bank_lies_beside_it(self):
        rel = self.skill(self.SRC, "firma-finanse", contract=True, area="finance")
        self.assertEqual(self.errors(), [])
        (self.root / rel / "lessons.yaml").unlink()
        self.assertError("bank", "`lessons.yaml` is missing beside SKILL.md")

    def test_the_company_processes_judge_the_names_of_its_skills(self):
        self.write("company/company.yaml", "prefix: firma\nprocesses: [zamkniecie-miesiaca]\n")
        wrong = self.skill(self.SRC, "firma-raport", contract=True, area="zamkniecie-miesiaca")
        right = self.skill(self.SRC, "firma-zamkniecie-miesiaca-raport", contract=True, area="zamkniecie-miesiaca")
        naming = [f for f in self.run_validator() if f.check == "naming"]
        self.assertEqual([(f.where, f.level) for f in naming], [(wrong, "WARN")])
        self.assertIn("`firma-zamkniecie-miesiaca-<work>`", naming[0].message)
        self.assertIn("company/company.yaml", naming[0].message)
        self.assertNotIn(right, [f.where for f in naming])

    def test_a_company_process_list_the_check_cannot_use_is_said(self):
        self.write("company/company.yaml", "prefix: firma\nprocesses: zamkniecie\n")
        rel = self.skill(self.SRC, "firma-raport", contract=True, area="raporty")
        naming = [f for f in self.run_validator() if f.check == "naming"]
        self.assertEqual([f.where for f in naming], [rel])
        self.assertIn("were not checked", naming[0].message)
        self.assertIn("company/company.yaml", naming[0].message)

    def test_a_foundation_skill_names_no_company_skill(self):
        self.skill(self.SRC, "firma-finanse")
        self.skill("skills", "sa-alpha", body="# a\n\nAn own skill lies in company/skills/; then run firma-finanse.\n")
        found = [e for e in self.errors() if e.startswith("[foundation]")]
        self.assertEqual(len(found), 1)
        self.assertIn("the company skill `firma-finanse`", found[0])

    def test_a_repository_made_from_the_template_judges_its_company_skill_without_configuration(self):
        self.write("company/company.yaml", "prefix: company\n")
        self.skill("skills", "sa-alpha")
        rel = self.skill(self.SRC, "company-onboarding", contract=True, area="onboarding")
        skills, loose, _, _ = validate.run(self.root, validate.load_config(None))
        self.assertEqual({s.rel: s.source.kind for s in skills}[rel], "company")
        findings = loose + [f for s in skills for f in s.findings]
        self.assertEqual([f"[{f.check}] {f.message}" for f in findings if f.level == "ERROR"], [])


class Channel(Repo):
    def test_one_name_in_two_sources_arrives_twice(self):
        self.skill("skills", "sa-alpha")
        self.skill("local-skills", "sa-alpha")
        self.config["placement_exceptions"] = [{"skill": "sa-alpha", "reason": "test"}]
        self.assertError("channel", "also comes from")

    def test_a_twin_in_a_plugin_source(self):
        self.skill("skills", "sa-alpha")
        self.write("plugin/skills/sa-alpha/SKILL.md", skill_text("sa-alpha"))
        self.write("plugin/skills/alpha/SKILL.md", skill_text("alpha"))
        self.config["plugin_sources"] = ["plugin/skills"]
        self.assertError("channel", "carries a skill of the same name")
        (self.root / "plugin/skills/sa-alpha/SKILL.md").unlink()
        self.assertEqual(self.errors(), [])
        self.assertTrue(any("under its old name" in w for w in self.warnings()))

    def test_a_missing_plugin_source_is_a_note(self):
        self.skill("skills", "sa-alpha")
        self.config["plugin_sources"] = ["../not-here/skills"]
        self.assertEqual(self.errors(), [])
        self.assertTrue(any("not on this station" in n for n in self.notes))


class Contract(Repo):
    def test_a_complete_skill_passes(self):
        self.skill("departments/SALES/skills", "sales-day", contract=True)
        self.assertEqual(self.errors(), [])

    def test_an_unknown_version(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        path = self.root / rel / "SKILL.md"
        path.write_text(path.read_text(encoding="utf-8").replace('contract: "1"', 'contract: "7"'), encoding="utf-8")
        self.assertError("contract", "the known version is 1")

    def test_metadata_values_are_text(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        path = self.root / rel / "SKILL.md"
        path.write_text(path.read_text(encoding="utf-8").replace('contract: "1"', "contract: 1"), encoding="utf-8")
        self.assertError("contract", "must be a string")

    def test_the_area_is_declared(self):
        self.skill("skills", "sa-alpha", contract=True, area=None)
        self.assertError("area")
        self.skill("skills", "sa-alpha", contract=True, area="Sales Outreach")
        self.assertError("area")

    def test_the_gates_are_declared(self):
        self.skill("skills", "sa-alpha", contract=True, gates=None)
        self.assertError("gates", "or `none`")
        self.skill("skills", "sa-alpha", contract=True, gates="none consent-to-act")
        self.assertError("gates", "not both")

    def test_a_gate_named_in_the_header_is_named_in_the_text(self):
        self.skill("skills", "sa-alpha", contract=True, gates="send-the-offer")
        self.assertError("gates", "the skill's text never does")

    def test_a_placeholder_of_the_skeleton_may_not_stay(self):
        body = CONTRACT_BODY.format(name="sa-alpha") + "\nRun `tools/py <path to sa-skill-creator>/scripts/lesson_bank.py`.\n"
        self.skill("skills", "sa-alpha", contract=True, body=body)
        self.assertError("sections", "placeholder")

    def test_each_of_the_four_sections_is_required(self):
        for heading in ("Output contract", "Gates", "Edge cases", "After the run"):
            body = CONTRACT_BODY.format(name="sa-alpha").replace(f"## {heading}", "## Something else")
            self.skill("skills", "sa-alpha", contract=True, body=body)
            self.assertError("sections", heading.lower())

    def test_an_empty_section_is_an_error(self):
        body = CONTRACT_BODY.format(name="sa-alpha").replace(GATES_TEXT, "")
        self.skill("skills", "sa-alpha", contract=True, body=body)
        self.assertError("sections", "is empty")

    def test_a_heading_inside_a_code_fence_is_not_a_section(self):
        body = CONTRACT_BODY.format(name="sa-alpha").replace("## Gates\n\n" + GATES_TEXT, "```\n## Gates\n\nnone\n```\n")
        self.skill("skills", "sa-alpha", contract=True, body=body)
        self.assertError("sections", "gates")

    def test_headings_in_another_language_come_from_the_configuration(self):
        body = (CONTRACT_BODY.format(name="sales-day")
                .replace("## Output contract", "## Kontrakt wyniku")
                .replace("## Gates", "## 5. Bramki")
                .replace("## Edge cases", "## Przypadki brzegowe")
                .replace("## After the run", "## Po przebiegu: co zmienić"))
        self.skill("departments/SALES/skills", "sales-day", contract=True, body=body)
        self.assertEqual(len([e for e in self.errors() if e.startswith("[sections]")]), 4)
        self.config["headings"] = {"output_contract": ["Kontrakt wyniku"], "gates": ["Bramki"],
                                   "edge_cases": ["Przypadki brzegowe"], "after_the_run": ["Po przebiegu"]}
        self.assertEqual(self.errors(), [])

    def test_the_bank_lies_beside_a_department_skill_and_the_skill_names_it(self):
        rel = self.skill("departments/SALES/skills", "sales-day", contract=True)
        (self.root / rel / "lessons.yaml").unlink()
        self.assertError("bank", "is missing")
        body = CONTRACT_BODY.format(name="sales-day").replace("`lessons.yaml`", "the bank")
        self.skill("departments/SALES/skills", "sales-day", contract=True, body=body)
        self.assertError("bank", "never names `lessons.yaml`")

    def test_a_foundation_skills_bank_lies_at_the_root_and_may_be_absent(self):
        self.skill("skills", "sa-alpha", contract=True)
        self.assertEqual(self.errors(), [])
        self.assertFalse((self.root / "skills" / "sa-alpha" / "lessons.yaml").exists())
        body = CONTRACT_BODY.format(name="sa-alpha").replace("`lessons/sa-alpha.yaml`", "its bank")
        self.skill("skills", "sa-alpha", contract=True, body=body)
        self.assertError("bank", "never names `lessons/sa-alpha.yaml`")

    def test_a_bank_with_records_in_a_foundation_skills_folder_is_an_error_under_the_contract_or_not(self):
        doc = lesson_bank.empty("sa-alpha")
        doc["cases"].append({"id": "2026-03-04-alice-1", "date": "2026-03-04", "signal": "rejected", "what": "w",
                             "evidence": ["session:abc"], "recorded_by": "agent"})
        for contract in (True, False):
            for name in ("lessons.yaml", "experience.yaml"):
                with self.subTest(contract=contract, name=name):
                    rel = self.skill("skills", "sa-alpha", contract=contract)
                    stray = self.write(f"{rel}/{name}", lesson_bank.dump(doc))
                    self.assertError("bank", f"`{name}` in the foundation skill's folder holds 1 record(s)")
                    self.assertError("bank", "`lessons/sa-alpha.yaml`")
                    stray.unlink()

    def test_an_empty_bank_in_a_foundation_skills_folder_is_a_warning(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        self.write(f"{rel}/lessons.yaml", lesson_bank.dump(lesson_bank.empty("sa-alpha")))
        self.assertEqual(self.errors(), [])
        self.assertTrue(any("empty and never read" in w for w in self.warnings()))

    def test_a_department_skill_with_the_banks_old_name_is_told_to_rename_it(self):
        rel = self.skill("departments/SALES/skills", "sales-day", contract=True)
        (self.root / rel / "lessons.yaml").rename(self.root / rel / "experience.yaml")
        self.assertError("bank", "the bank's old name")

    def test_a_broken_bank_fails_the_skill(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        doc = lesson_bank.empty("sa-alpha")
        doc["lessons"].append({"id": "skip-it", "kind": "rule", "observed": "o", "lesson": "l", "applies_to": "a",
                               "does_not_apply_to": "d", "loosens": "nothing", "cases": [], "state": "accepted",
                               "proposed_on": "2026-03-04"})
        self.put_bank(rel, doc)
        found = self.errors()
        self.assertTrue(any("at least one case" in e for e in found))
        self.assertTrue(any("human:<id>" in e for e in found))

    def test_the_scope_of_a_lesson_is_checked_and_a_bank_without_scopes_is_valid(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        doc = lesson_bank.empty("sa-alpha")
        doc["cases"].append({"id": "2026-03-04-alice-1", "date": "2026-03-04", "signal": "rejected", "what": "w",
                             "evidence": ["session:abc"], "recorded_by": "agent"})
        lesson = {"id": "quote-the-source", "kind": "rule", "observed": "o", "lesson": "l", "applies_to": "a",
                  "does_not_apply_to": "d", "loosens": "nothing", "cases": ["2026-03-04-alice-1"],
                  "state": "accepted", "proposed_on": "2026-03-04", "decided_by": "human:alice",
                  "decided_on": "2026-03-05", "words": "yes"}
        doc["lessons"].append(dict(lesson))
        self.put_bank(rel, doc)
        self.assertEqual(self.errors(), [])                     # no `for` — a lesson for everyone
        doc["lessons"] = [dict(lesson, **{"for": "station:alpha-mac"})]
        self.put_bank(rel, doc)
        self.assertEqual(self.errors(), [])
        doc["lessons"] = [dict(lesson, **{"for": "team:sales"})]
        self.put_bank(rel, doc)
        self.assertError("bank", "`for` is 'team:sales'")
        doc["lessons"] = [dict(lesson, **{"for": "person:bob"})]
        self.put_bank(rel, doc)
        self.assertError("bank", "a lesson for bob is decided by bob")

    def test_a_file_the_skill_never_names_is_unrouted(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        self.write(f"{rel}/reference.md", "details")
        self.write(f"{rel}/AGENTS.md", "rules a tool loads")
        self.assertError("unrouted", "`reference.md`")
        self.assertEqual(len(self.errors()), 1)

    def test_dependencies_do_not_live_in_a_skill(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        self.write(f"{rel}/scripts/node_modules/pkg/index.js", "x")
        self.assertError("heavy", "node_modules")
        legacy = self.skill("skills", "sa-beta")
        self.write(f"{legacy}/node_modules/pkg/index.js", "x")
        self.assertTrue(any(w.startswith("[heavy]") for w in self.warnings(paths=[str(self.root / legacy)])))

    def test_require_contract_is_the_creators_check(self):
        rel = self.skill("skills", "sa-alpha")
        self.assertEqual(self.errors(paths=[str(self.root / rel)]), [])
        self.assertError("contract", "must declare", paths=[str(self.root / rel)], require_contract=True)

    def test_a_path_that_is_no_skill_is_unusable_input(self):
        with self.assertRaises(validate.Unusable):
            self.run_validator(paths=[str(self.root / "skills" / "sa-nowhere")])


class Uses(Repo):
    """The declaration of what a skill uses — checked for its shape in every skill that carries it."""

    def declare(self, lines: str, *, contract: bool = True) -> str:
        rel = self.skill("departments/SALES/skills", "sales-day", contract=contract,
                         extra_header="" if contract else "metadata:\n")
        path = self.root / rel / "SKILL.md"
        text = path.read_text(encoding="utf-8")
        anchor = '  gates: "none"\n' if contract else "metadata:\n"
        path.write_text(text.replace(anchor, anchor + textwrap.indent(lines, "  "), 1), encoding="utf-8")
        return rel

    def uses_errors(self) -> list[str]:
        return [e for e in self.errors() if e.startswith("[uses]")]

    def test_a_skill_with_a_declaration_passes(self):
        self.declare('tools: "Read Write mcp__sales-tools__read_thread"\n'
                     'shell_commands: |\n  tools/py tools/sections/sections.py tree\n'
                     'write_dirs: "departments/SALES/output"\nweb_domains: "example.org"\n'
                     'subagents: ""\n')
        self.assertEqual(self.errors(), [])

    def test_a_declaration_written_as_a_list_is_an_error_and_only_one(self):
        self.declare("tools: [Read, Write]\n")
        found = [e for e in self.errors() if "metadata.tools" in e]
        self.assertEqual(len(found), 1, found)
        self.assertIn("[uses] `metadata.tools` must be text", found[0])

    def test_a_skill_without_a_declaration_draws_nothing_here(self):
        self.skill("departments/SALES/skills", "sales-day", contract=True)
        self.assertEqual(self.uses_errors(), [])



class Foundation(Repo):
    def test_a_foundation_skill_names_no_department_and_no_department_skill(self):
        self.skill("departments/SALES/skills", "sales-day")
        self.skill("skills", "sa-alpha", body="# a\n\nThen run sales-day on departments/SALES.\n")
        found = self.errors()
        self.assertTrue(any("the department skill `sales-day`" in e for e in found))
        self.assertTrue(any("the department `departments/SALES`" in e for e in found))

    def test_the_templates_example_department_may_be_named(self):
        self.write("departments/EXAMPLE/box.yaml", "name: EXAMPLE\nprefix: example\n")
        self.skill("departments/EXAMPLE/skills", "example-report")
        self.skill("skills", "sa-alpha", body="# a\n\nAs in departments/EXAMPLE, with example-report.\n")
        self.assertEqual(self.errors(), [])

    def test_a_department_skill_may_name_its_neighbours(self):
        self.skill("departments/SALES/skills", "sales-day")
        self.skill("departments/SALES/skills", "sales-followup", body="# a\n\nAfter sales-day.\n")
        self.assertEqual(self.errors(), [])


PEOPLE = """\
people:
  - id: lucja
    first_name: Łucja
    role: Sales
    git_identities: unsettled
    channels: unsettled
    preferences: unsettled
  - id: vendor-support
    role: Vendor support
    git_identities: unsettled
    channels: unsettled
    preferences: unsettled
"""


class HardCoded(Repo):
    """A department's or the company's skill names no person of the people registry and no brand of the company —
    the rule `skill-bez-nazw-na-sztywno`; a warning, its names read from those two homes."""

    DEPT = "departments/SALES/skills"

    def setUp(self):
        super().setUp()
        self.write("company/people.yaml", PEOPLE)
        self.write("company/company.yaml", "prefix: firma\n")
        (self.root / "company" / "brand" / "acme-studio").mkdir(parents=True)

    def hard_coded(self) -> list[str]:
        return [w for w in self.warnings() if w.startswith("[hard-coded]")]

    def test_a_person_named_by_first_name_or_id_draws_one_warning_naming_the_registry(self):
        rel = self.skill(self.DEPT, "sales-day", body="# a\n\nAsk Łucja before sending.\n")
        self.write(f"{rel}/scripts/route.py", "OWNER = 'lucja'\n")
        found = self.hard_coded()
        self.assertEqual(len(found), 1, found)
        self.assertIn("`SKILL.md`, `scripts/route.py` name the person `Łucja` (`lucja`)", found[0])
        self.assertIn("company/people.yaml", found[0])
        self.assertIn("departments/SALES/extensions/sales-day.md", found[0])
        self.assertIn("skill-bez-nazw-na-sztywno", found[0])
        self.assertEqual(self.errors(), [])

    def test_a_name_inside_a_longer_word_is_no_person(self):
        self.skill(self.DEPT, "sales-day", body="# a\n\nŁucjan wrote `lucja-mode` and `xlucja`.\n")
        self.assertEqual(self.hard_coded(), [])

    def test_an_entry_without_a_first_name_is_no_person(self):
        self.skill(self.DEPT, "sales-day", body="# a\n\nEscalate to vendor-support.\n")
        self.assertEqual(self.hard_coded(), [])

    def test_a_brand_is_found_in_its_spellings_and_its_path(self):
        rel = self.skill("company/skills", "firma-deck", body="# a\n\nDecks in the ACME Studio look.\n")
        self.write(f"{rel}/style.css", "/* from company/brand/acme-studio/tokens.css */\n")
        self.write(f"{rel}/page.html", "<a href='https://acmestudio.com'>x</a>\n")
        self.write(f"{rel}/notes.md", "Acme-Studio again.\n")
        found = self.hard_coded()
        self.assertEqual(len(found), 1, found)
        self.assertIn("and 1 more name the brand `acme-studio`", found[0])
        self.assertIn("company/brand/acme-studio/", found[0])
        self.assertIn("company/extensions/firma-deck.md", found[0])

    def test_a_folder_name_with_an_underscore_is_an_entity_not_the_brand(self):
        self.skill(self.DEPT, "sales-day", body="# a\n\nRead departments/ACME_STUDIO/data/x.md.\n")
        self.assertEqual(self.hard_coded(), [])

    def test_the_bank_and_an_extensions_folder_are_not_judged(self):
        rel = self.skill(self.DEPT, "sales-day")
        self.write(f"{rel}/lessons.yaml", "# the case: Łucja overruled the run\n")
        self.write(f"{rel}/extensions/sales-day.md", "Łucja, ACME Studio.\n")
        self.write(f"{rel}/logo.png", "Łucja")
        self.assertEqual(self.hard_coded(), [])

    def test_a_foundation_skill_and_the_templates_example_department_are_not_judged_here(self):
        self.skill("skills", "sa-alpha", body="# a\n\nŁucja, ACME Studio.\n")
        self.write("departments/EXAMPLE/box.yaml", "name: EXAMPLE\nprefix: example\n")
        self.skill("departments/EXAMPLE/skills", "example-report", body="# a\n\nŁucja, ACME Studio.\n")
        self.assertEqual(self.hard_coded(), [])

    def test_without_a_registry_or_brands_nothing_is_named_and_nothing_said(self):
        (self.root / "company" / "people.yaml").unlink()
        (self.root / "company" / "brand" / "acme-studio").rmdir()
        self.skill(self.DEPT, "sales-day", body="# a\n\nŁucja, ACME Studio.\n")
        self.assertEqual(self.hard_coded(), [])
        self.assertEqual([n for n in self.notes if "people" in n], [])

    def test_an_unreadable_registry_is_said_and_the_brands_are_still_judged(self):
        self.write("company/people.yaml", "people: [\n")
        self.skill(self.DEPT, "sales-day", body="# a\n\nŁucja, ACME Studio.\n")
        found = self.hard_coded()
        self.assertEqual(len(found), 1, found)
        self.assertIn("the brand `acme-studio`", found[0])
        self.assertTrue(any("people registry is unreadable" in n for n in self.notes), self.notes)

    def test_a_skill_that_declares_its_platform_may_name_that_brand_and_no_other(self):
        (self.root / "company" / "brand" / "beta-shop").mkdir(parents=True)
        self.skill(self.DEPT, "sales-day", extra_header='metadata:\n  platform: "acme-studio"\n',
                   body="# a\n\nSessions on the ACME Studio platform, decks in the Beta Shop look.\n")
        found = self.hard_coded()
        self.assertEqual(len(found), 1, found)
        self.assertIn("the brand `beta-shop`", found[0])

    def test_a_declared_platform_does_not_hide_a_person(self):
        self.skill(self.DEPT, "sales-day", extra_header='metadata:\n  platform: "acme-studio"\n',
                   body="# a\n\nAsk Łucja before a session on ACME Studio.\n")
        found = self.hard_coded()
        self.assertEqual(len(found), 1, found)
        self.assertIn("the person `Łucja`", found[0])

    def test_a_declared_platform_with_no_brand_folder_is_a_warning_of_its_own(self):
        self.skill(self.DEPT, "sales-day", extra_header='metadata:\n  platform: "acme"\n',
                   body="# a\n\nSessions on the ACME Studio platform.\n")
        found = self.hard_coded()
        self.assertEqual(len(found), 2, found)
        self.assertTrue(any("`metadata.platform` names `acme`" in w for w in found), found)
        self.assertTrue(any("the brand `acme-studio`" in w for w in found), found)


class Naming(Repo):
    """The name and the area against the processes the skill's layer lists (contract.md, part 2)."""

    DEPT = "departments/SALES/skills"

    def setUp(self):
        super().setUp()
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\nprocesses: [outreach, after-sale]\n")

    def naming(self) -> dict[str, list[str]]:
        """The naming warnings, by skill folder."""
        found: dict[str, list[str]] = {}
        for f in self.run_validator():
            if f.check == "naming":
                self.assertEqual(f.level, "WARN", "the naming check never fails a skill")
                found.setdefault(f.where, []).append(f.message)
        return found

    def test_a_skill_of_a_process_and_the_whole_process_pass(self):
        self.skill(self.DEPT, "sales-outreach-followup", contract=True, area="outreach")
        self.skill(self.DEPT, "sales-outreach", contract=True, area="outreach")
        self.assertEqual(self.naming(), {})

    def test_an_area_that_is_a_process_needs_the_process_in_the_name(self):
        rel = self.skill(self.DEPT, "sales-followup", contract=True, area="outreach")
        found = self.naming()
        self.assertEqual(list(found), [rel])
        self.assertIn("`sales-outreach-<work>`", found[rel][0])
        self.assertIn("departments/SALES/box.yaml", found[rel][0])
        self.assertEqual(self.errors(), [])

    def test_a_name_that_starts_with_a_process_takes_it_as_its_area(self):
        rel = self.skill(self.DEPT, "sales-outreach-pricing", contract=True, area="pricing")
        found = self.naming()
        self.assertEqual(list(found), [rel])
        self.assertIn("takes it as its area", found[rel][0])

    def test_a_process_of_several_words_is_matched_against_the_whole_start(self):
        whole = self.skill(self.DEPT, "sales-after-sale-report", contract=True, area="after-sale")
        cut = self.skill(self.DEPT, "sales-after-report", contract=True, area="after-sale")
        found = self.naming()
        self.assertNotIn(whole, found)
        self.assertIn(cut, found)

    def test_the_longest_process_wins(self):
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\nprocesses: [after, after-sale]\n")
        self.skill(self.DEPT, "sales-after-sale-report", contract=True, area="after-sale")
        self.assertEqual(self.naming(), {})

    def test_a_process_id_with_the_prefix_names_its_skills_with_the_prefix_once(self):
        """New process ids carry the layer's prefix (06.11.2026); the skill is `<process id>-<work>`."""
        self.write("departments/SALES/box.yaml",
                   "name: SALES\nprefix: sales\nprocesses: [outreach, sales-first-contact]\n")
        self.skill(self.DEPT, "sales-first-contact-prospecting", contract=True, area="sales-first-contact")
        self.skill(self.DEPT, "sales-first-contact", contract=True, area="sales-first-contact")
        self.skill(self.DEPT, "sales-outreach-followup", contract=True, area="outreach")
        self.assertEqual(self.naming(), {})
        doubled = self.skill(self.DEPT, "sales-sales-first-contact-report", contract=True, area="sales-first-contact")
        wrong = self.skill(self.DEPT, "sales-first-contact-pricing", contract=True, area="pricing")
        found = self.naming()
        self.assertEqual(sorted(found), sorted([doubled, wrong]))
        self.assertIn("`sales-first-contact-<work>`", found[doubled][0])
        self.assertIn("takes it as its area", found[wrong][0])

    def test_a_skill_outside_any_process_is_not_judged_by_its_name(self):
        self.skill(self.DEPT, "sales-revenue-estimate", contract=True, area="research")
        self.assertEqual(self.naming(), {})

    def test_a_layer_without_a_list_is_not_checked(self):
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\n")
        self.skill(self.DEPT, "sales-followup", contract=True, area="outreach")
        self.assertEqual(self.naming(), {})

    def test_a_list_the_check_cannot_use_is_said_at_every_skill_under_the_contract(self):
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\nprocesses: outreach\n")
        under = self.skill(self.DEPT, "sales-followup", contract=True, area="outreach")
        self.skill(self.DEPT, "sales-old")
        found = self.naming()
        self.assertEqual(list(found), [under])
        self.assertIn("were not checked", found[under][0])
        self.assertIn("departments/SALES/box.yaml", found[under][0])

    def test_a_process_name_outside_kebab_case_makes_the_list_unusable(self):
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\nprocesses: [Outreach]\n")
        rel = self.skill(self.DEPT, "sales-outreach-followup", contract=True, area="outreach")
        self.assertIn("were not checked", self.naming()[rel][0])

    def test_a_skill_outside_the_contract_is_not_judged(self):
        self.skill(self.DEPT, "sales-followup")
        self.assertEqual(self.naming(), {})

    def test_a_skill_of_a_source_without_a_layer_prefix_is_not_judged(self):
        self.skill("local-skills", "outreach-followup", contract=True, area="outreach")
        self.assertEqual(self.naming(), {})

    def test_the_foundations_processes_come_from_the_file_beside_the_creator(self):
        listed = self.write("foundation-processes.yaml", "processes: [onboarding]\n")
        with mock.patch.object(validate, "FOUNDATION_PROCESSES", listed):
            wrong = self.skill("skills", "sa-setup", contract=True, area="onboarding")
            right = self.skill("skills", "sa-onboarding-setup", contract=True, area="onboarding")
            found = self.naming()
        self.assertEqual(list(found), [wrong])
        self.assertIn("`sa-onboarding-<work>`", found[wrong][0])
        self.assertIn("foundation-processes.yaml", found[wrong][0])
        self.assertNotIn(right, found)

    def test_the_foundation_file_that_ships_lists_processes_in_the_shape_of_a_marker(self):
        processes, problem = validate.read_processes(validate.FOUNDATION_PROCESSES)
        self.assertIsNone(problem)
        self.assertIsInstance(processes, tuple)


class Staged(Repo):
    """What the pre-commit hook sees: the index, and only the skills the commit stages."""

    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.skill("skills", "sa-alpha")
        self.skill("skills", "sa-beta")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "two skills outside the contract")

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def staged_errors(self) -> list[str]:
        return self.errors(staged=True)

    def test_nothing_staged_prints_nothing(self):
        out = io.StringIO()
        config = self.write("config.yaml", "foundation: skills\n")
        with contextlib.redirect_stdout(out):
            code = validate.main(["--root", str(self.root), "--config", str(config), "--staged"])
        self.assertEqual((code, out.getvalue()), (0, ""))

    def test_an_edit_of_an_old_skill_does_not_demand_the_contract(self):
        self.write("skills/sa-alpha/SKILL.md", skill_text("sa-alpha") + "\nOne more step.\n")
        self.git("add", "skills/sa-alpha")
        self.assertEqual(self.staged_errors(), [])

    def test_a_new_skill_must_declare_the_contract(self):
        self.skill("skills", "sa-gamma")
        self.git("add", "skills/sa-gamma")
        found = self.staged_errors()
        self.assertEqual(len(found), 1)
        self.assertIn("a skill added by this commit must declare", found[0])
        self.skill("skills", "sa-gamma", contract=True)
        self.git("add", "skills/sa-gamma")
        self.assertEqual(self.staged_errors(), [])

    def test_a_moved_skill_is_not_a_new_skill(self):
        self.git("mv", "skills/sa-alpha", "skills/sa-delta")
        self.write("skills/sa-delta/SKILL.md", skill_text("sa-delta"))
        self.git("add", "-A", "skills")
        self.assertEqual(self.staged_errors(), [])

    def test_a_new_skill_in_a_transitional_source_stops_the_commit_naming_both_homes(self):
        self.skill("local-skills", "helper", contract=True)
        self.git("add", "local-skills/helper")
        found = [e for e in self.staged_errors() if e.startswith("[placement]")]
        self.assertEqual(len(found), 1)
        self.assertIn("a skill added by this commit does not go into `local-skills`", found[0])
        self.assertIn("the `skills/` folder of the department", found[0])
        self.assertIn("`company/skills/`", found[0])

    def test_an_exception_lets_a_new_skill_into_a_transitional_source(self):
        self.skill("local-skills", "helper", contract=True)
        self.git("add", "local-skills/helper")
        self.config["placement_exceptions"] = [{"skill": "helper", "reason": "waits for its tool"}]
        self.assertEqual(self.staged_errors(), [])

    def test_a_skill_moved_within_a_transitional_source_is_not_new(self):
        self.skill("local-skills", "helper")
        self.git("add", "local-skills/helper")
        self.git("commit", "-q", "-m", "a local skill from before")
        self.git("mv", "local-skills/helper", "local-skills/helper-two")
        self.write("local-skills/helper-two/SKILL.md", skill_text("helper-two"))
        self.git("add", "-A", "local-skills")
        self.assertEqual(self.staged_errors(), [])
        self.assertTrue(any(w.startswith("[placement]") for w in self.warnings(staged=True)))

    def test_a_new_company_skill_is_judged_like_every_skill_under_the_contract(self):
        self.write("company/company.yaml", "prefix: firma\n")
        self.skill("company/skills", "firma-finanse", contract=True, area="finance")
        self.git("add", "company")
        self.assertEqual(self.staged_errors(), [])
        self.git("rm", "-q", "--cached", "company/skills/firma-finanse/lessons.yaml")
        self.assertError("bank", "`lessons.yaml` is missing beside SKILL.md", staged=True)

    def test_only_what_is_staged_is_judged(self):
        self.write("skills/sa-beta/SKILL.md", "no header at all\n")          # another session's work in progress
        self.write("skills/sa-alpha/SKILL.md", skill_text("sa-alpha") + "\nMore.\n")
        self.git("add", "skills/sa-alpha")
        self.assertEqual(self.staged_errors(), [])

    def test_the_staged_content_is_judged_not_the_working_tree(self):
        self.write("skills/sa-alpha/SKILL.md", "no header at all\n")
        self.git("add", "skills/sa-alpha")
        self.write("skills/sa-alpha/SKILL.md", skill_text("sa-alpha"))      # fixed on disk, not staged
        self.assertTrue(any(e.startswith("[header]") for e in self.staged_errors()))

    def test_a_declared_contract_is_not_dropped(self):
        self.skill("skills", "sa-alpha", contract=True)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "alpha under the contract")
        self.write("skills/sa-alpha/SKILL.md", skill_text("sa-alpha"))
        self.git("add", "skills/sa-alpha")
        self.assertTrue(any("not dropped" in e for e in self.staged_errors()))

    def test_a_refused_lesson_cannot_be_deleted_from_the_bank(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        doc = lesson_bank.empty("sa-alpha")
        doc["cases"].append({"id": "2026-03-04-alice-1", "date": "2026-03-04", "signal": "rejected", "what": "w",
                             "evidence": ["session:abc"], "recorded_by": "agent"})
        doc["lessons"].append({"id": "skip-the-check", "kind": "rule", "observed": "o", "lesson": "l",
                               "applies_to": "a", "does_not_apply_to": "d", "loosens": "the address check",
                               "cases": ["2026-03-04-alice-1"], "state": "rejected", "proposed_on": "2026-03-04",
                               "decided_by": "human:alice", "decided_on": "2026-03-05", "words": "no"})
        self.put_bank(rel, doc)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "a refused lesson")
        doc["lessons"] = []
        self.put_bank(rel, doc)
        self.git("add", "-A")
        self.assertTrue(any("lesson `skip-the-check` was removed" in e for e in self.staged_errors()))
        doc["lessons"] = [dict(lesson_bank.parse(self.git("show", "HEAD:lessons/sa-alpha.yaml"))["lessons"][0],
                               state="accepted")]
        self.put_bank(rel, doc)
        self.git("add", "-A")
        self.assertTrue(any("from `rejected` to `accepted`" in e for e in self.staged_errors()))

    def test_a_scope_changed_without_its_history_stops_the_commit(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        doc = self._bank_with_a_case()
        doc["lessons"].append({"id": "quote-the-source", "kind": "rule", "observed": "o", "lesson": "l",
                               "applies_to": "a", "does_not_apply_to": "d", "loosens": "nothing",
                               "cases": ["2026-03-04-alice-1"], "state": "accepted", "proposed_on": "2026-03-04",
                               "decided_by": "human:alice", "decided_on": "2026-03-05", "words": "yes"})
        self.put_bank(rel, doc)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "a lesson for everyone")
        doc["lessons"][0]["for"] = "person:alice"
        self.put_bank(rel, doc)
        self.git("add", "-A")
        self.assertTrue(any("without a recorded change" in e for e in self.staged_errors()))
        doc["lessons"][0]["rescoped"] = [{"from": "everyone", "to": "person:alice", "by": "human:alice",
                                          "on": "2026-03-10", "words": "only mine"}]
        self.put_bank(rel, doc)
        self.git("add", "-A")
        self.assertEqual(self.staged_errors(), [])

    def _bank_with_a_case(self) -> dict:
        doc = lesson_bank.empty("sa-alpha")
        doc["cases"].append({"id": "2026-03-04-alice-1", "date": "2026-03-04", "signal": "rejected", "what": "w",
                             "evidence": ["session:abc"], "recorded_by": "agent"})
        return doc

    def test_a_commit_that_touches_only_the_root_bank_judges_its_skill(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        self.put_bank(rel, self._bank_with_a_case())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "a case")
        self.put_bank(rel, lesson_bank.empty("sa-alpha"))
        self.git("add", "lessons/sa-alpha.yaml")
        self.assertTrue(any("case `2026-03-04-alice-1` was removed" in e for e in self.staged_errors()))

    def test_deleting_the_root_bank_deletes_its_records(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        self.put_bank(rel, self._bank_with_a_case())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "a case")
        self.git("rm", "-q", "lessons/sa-alpha.yaml")
        self.assertTrue(any("case `2026-03-04-alice-1` was removed" in e for e in self.staged_errors()))

    def test_moving_a_bank_out_of_the_foundation_skills_folder_keeps_every_record(self):
        rel = self.skill("skills", "sa-alpha", contract=True)
        self.write(f"{rel}/experience.yaml", lesson_bank.dump(self._bank_with_a_case()))
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "-m", "a bank in the old place")
        (self.root / "lessons").mkdir()
        self.git("mv", f"{rel}/experience.yaml", "lessons/sa-alpha.yaml")
        self.assertEqual(self.staged_errors(), [])
        self.put_bank(rel, lesson_bank.empty("sa-alpha"))
        self.git("add", "-A")
        self.assertTrue(any("case `2026-03-04-alice-1` was removed" in e for e in self.staged_errors()))

    def test_a_tracked_copy_in_an_editor_directory_is_a_second_channel(self):
        self.write(".claude/skills/sa-alpha/SKILL.md", skill_text("sa-alpha"))
        self.git("add", "-A")
        self.write("skills/sa-alpha/SKILL.md", skill_text("sa-alpha") + "\nMore.\n")
        self.git("add", "skills/sa-alpha")
        self.assertTrue(any("second channel" in e for e in self.staged_errors()))


class Hook(unittest.TestCase):
    """The foundation's pre-commit hook, run in a repository made of the foundation's own files. A repository built
    from the foundation carries it as `tools/hooks/pre-commit`; this repository keeps it in
    `tools/hooks/foundation/`, and its own hook only sources it (D726) — so it is taken from there when it lies there."""

    def setUp(self):
        foundation = Path(__file__).resolve().parents[3]
        hooks = foundation / "tools" / "hooks"
        self.hook = hooks / "foundation" / "pre-commit" if (hooks / "foundation" / "pre-commit").is_file() \
            else hooks / "pre-commit"
        if shutil.which("bash") is None or not self.hook.is_file() or not (foundation / "tools" / "py").is_file():
            self.skipTest("no bash, or the foundation's hook and entry point are not beside this skill")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        ignore = shutil.ignore_patterns("__pycache__", "experience.yaml", "lessons.yaml")
        for rel in ("tools/py", "tools/tasks/layout.py", "tools/tasks/schema.yaml"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(foundation / rel, self.root / rel)
        (self.root / "tools" / "hooks").mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.hook, self.root / "tools" / "hooks" / "pre-commit")
        shutil.copytree(foundation / "tools" / "_vendor", self.root / "tools" / "_vendor", ignore=ignore)
        shutil.copytree(Path(__file__).resolve().parents[1], self.root / "skills" / "sa-skill-creator", ignore=ignore)
        (self.root / "skills" / "sa-old" ).mkdir()
        (self.root / "skills" / "sa-old" / "SKILL.md").write_text(skill_text("sa-old"), encoding="utf-8")
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "-m", "a repository made from the template")

    def git(self, *args: str) -> str:
        done = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def run_hook(self) -> subprocess.CompletedProcess:
        return subprocess.run([BASH, str(self.root / "tools" / "hooks" / "pre-commit")], cwd=self.root,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")

    def test_a_new_skill_without_the_contract_halts_the_commit(self):
        (self.root / "skills" / "sa-new").mkdir()
        (self.root / "skills" / "sa-new" / "SKILL.md").write_text(skill_text("sa-new"), encoding="utf-8")
        self.git("add", "skills/sa-new")
        done = self.run_hook()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("must declare the skill contract", done.stderr)
        self.assertIn("a staged skill has errors", done.stderr)

    def test_an_edit_of_an_old_skill_and_a_commit_without_skills_go_through_in_silence(self):
        (self.root / "skills" / "sa-old" / "SKILL.md").write_text(skill_text("sa-old") + "\nMore.\n", encoding="utf-8")
        self.git("add", "skills/sa-old")
        done = self.run_hook()
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.git("commit", "-q", "--no-verify", "-m", "edit")
        (self.root / "note.txt").write_text("x", encoding="utf-8")
        self.git("add", "note.txt")
        done = self.run_hook()
        self.assertEqual((done.returncode, done.stderr), (0, ""))


class ThisSkill(unittest.TestCase):
    """The creator is a skill under its own contract — judged where it lies."""

    def test_the_creator_passes_its_own_validator(self):
        skill_dir = Path(__file__).resolve().parents[1]
        code, out = validate.git(skill_dir, "rev-parse", "--show-toplevel")
        if code != 0:
            self.skipTest("not inside a git work tree")
        root = Path(out.strip()).resolve()
        skills, _, _, _ = validate.run(root, validate.load_config(None), paths=[str(skill_dir)],
                                       require_contract=True)
        self.assertEqual(len(skills), 1)
        self.assertEqual([f"[{f.check}] {f.message}" for f in skills[0].findings if f.level == "ERROR"], [])


if __name__ == "__main__":
    unittest.main()
