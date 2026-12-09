"""Tests for tools/placement/placement.py — run: tools/py -m unittest discover -s tools/placement/tests"""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import placement  # noqa: E402

CONTRACT = """\
entity_roots: [context/projects]
departments:
  roots: [departments]
company: company
registry_path: context/tasks
"""

FOUNDATION = """\
schema: placement/1
kinds:
  - kind: stan pracy encji
    home: <ENTITY>/status.md
    match: ["{entity}/status.md"]
    read: default
    source: core
  - kind: wiedza encji
    home: <ENTITY>/data/
    match: ["{entity}/data/**"]
    read: on_demand
    source: core
  - kind: zadanie
    home: <ENTITY>/tasks/
    match: ["{entity}/tasks/*.md", "{registry}/*.md"]
    read: on_demand
    source: core
  - kind: korespondencja
    home: <ENTITY>/communication/
    match: ["{entity}/communication/**"]
    read: never
    bridge: ekstrakcja
    source: core
  - kind: spis
    home: _index.md
    match: ["**/_index.md"]
    read: default
    source: core
  - kind: znacznik działu
    home: box.yaml
    match: ["{department}/box.yaml"]
    read: on_demand
    source: core
  - kind: rozpiska
    home: placement.yaml
    match: ["placement.yaml", "{company}/placement.yaml", "{department}/placement.yaml"]
    read: on_demand
    source: core
  - kind: narzędzia
    home: tools/
    match: ["tools/**"]
    read: on_demand
    source: core
unresolved: []
"""

COMPANY = """\
schema: placement/1
functions:
  - id: finanse
    name: finanse
  - id: sprzedaz
    name: sprzedaż
    department: SALES
kinds:
  - kind: budżet
    function: finanse
    home: context/finances/
    match: ["/context/finances/*.yaml"]
    read: on_demand
    source: rules
  - kind: notatka o kliencie projektu ALPHA
    function: sprzedaz
    home: ALPHA/data/klient.md
    match: ["{entity:ALPHA}/data/klient.md"]
    read: on_demand
    source: rules
  - kind: CRM
    function: sprzedaz
    home: system zewnętrzny
    read: outside — przez złącze
    source: rules
unresolved:
  - kind: faktura
    function: finanse
    candidates: [system fakturowy, context/finances/documents/]
    source: dziura
"""

DEPARTMENT = """\
schema: placement/1
kinds:
  - kind: prospekt
    home: prospects/<slug>.md
    match: ["prospects/*.md"]
    read: on_demand
    source: rules of the department
"""


class Repo:
    """A throwaway repository with the layout the tests need."""

    def __init__(self, files: dict[str, str]):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text), encoding="utf-8")

    def close(self) -> None:
        self.tmp.cleanup()

    def run(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = placement.main(["--root", str(self.root), *argv])
        return code, out.getvalue()


def base_files(**extra: str) -> dict[str, str]:
    files = {
        "tools/tasks/schema.yaml": CONTRACT,
        "placement.yaml": FOUNDATION,
        "company/placement.yaml": COMPANY,
        "company/status.md": "x",
        "departments/SALES/box.yaml": "name: SALES\nprefix: sales\n",
        "departments/SALES/placement.yaml": DEPARTMENT,
        "departments/SALES/status.md": "x",
        "departments/SALES/prospects/acme.md": "x",
        "context/projects/ALPHA/status.md": "x",
        "context/projects/ALPHA/data/klient.md": "x",
        "context/finances/budget.yaml": "x",
    }
    files.update(extra)
    return files


def findings(text: str) -> list[tuple[str, str, str]]:
    return [tuple(line.split("\t")[:3]) for line in text.splitlines() if line]


class RepositoryFilesTests(unittest.TestCase):
    """`repository_files` — what one `git ls-files` tells, and the disk only where git cannot."""

    def setUp(self):
        self.repo = Repo({"kept.md": "x", "gone.md": "x", "dir/inner.md": "x",
                          ".gitignore": "ignored.md\n"})
        self.root = self.repo.root
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "start")

    def tearDown(self):
        self.repo.close()

    def git(self, *argv: str) -> str:
        return subprocess.run(["git", *argv], cwd=self.root, check=True, capture_output=True,
                              text=True).stdout

    def test_tracked_new_and_ignored(self):
        (self.root / "new.md").write_text("x", encoding="utf-8")
        (self.root / "ignored.md").write_text("x", encoding="utf-8")
        self.assertEqual(placement.repository_files(self.root),
                         [".gitignore", "dir/inner.md", "gone.md", "kept.md", "new.md"])

    def test_a_deleted_tracked_file_is_no_file(self):
        (self.root / "gone.md").unlink()
        self.assertEqual(placement.repository_files(self.root), [".gitignore", "dir/inner.md", "kept.md"])

    def test_a_staged_file_deleted_from_the_disk_is_no_file(self):
        (self.root / "staged.md").write_text("x", encoding="utf-8")
        self.git("add", "staged.md")
        (self.root / "staged.md").unlink()
        self.assertNotIn("staged.md", placement.repository_files(self.root))

    def test_a_submodule_is_no_file(self):
        head = self.git("rev-parse", "HEAD").strip()
        self.git("update-index", "--add", "--cacheinfo", f"160000,{head},sub")
        (self.root / "sub").mkdir()
        self.assertNotIn("sub", placement.repository_files(self.root))

    def test_a_nested_repository_nobody_tracks_is_no_file(self):
        nested = self.root / "nested"
        nested.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=nested, check=True)
        (nested / "inside.md").write_text("x", encoding="utf-8")
        files = placement.repository_files(self.root)
        self.assertFalse([f for f in files if f.startswith("nested")], files)

    def test_a_file_git_does_not_check_out_is_no_file(self):
        self.git("update-index", "--skip-worktree", "gone.md")
        (self.root / "gone.md").unlink()
        self.assertNotIn("gone.md", placement.repository_files(self.root))

    def test_a_link_to_a_directory_is_no_file(self):
        link = self.root / "link"
        try:
            link.symlink_to(self.root / "dir", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this station cannot make a symbolic link")
        self.git("add", "link")
        if "120000" not in self.git("ls-files", "-s", "link"):
            self.skipTest("git keeps links as plain files here (core.symlinks=false)")
        self.assertNotIn("link", placement.repository_files(self.root))

    def test_a_path_with_a_space_and_a_polish_letter(self):
        (self.root / "zażółć gęślą.md").write_text("x", encoding="utf-8")
        self.git("add", "zażółć gęślą.md")
        self.assertIn("zażółć gęślą.md", placement.repository_files(self.root))


class PatternTests(unittest.TestCase):
    def setUp(self):
        self.places = placement.Places(
            entities=["company", "departments/SALES", "context/projects/ALPHA"],
            departments=["departments/SALES"], company="company", registry="context/tasks",
            names={"alpha": ["context/projects/ALPHA"], "sales": ["departments/SALES"],
                   "company": ["company"]})

    def rx(self, pattern, base="", level="foundation"):
        import re
        return re.compile(placement.compile_pattern(pattern, base, level, self.places))

    def test_double_star_spans_directories_and_single_star_does_not(self):
        rx = self.rx("{entity}/data/**")
        self.assertTrue(rx.fullmatch("context/projects/ALPHA/data/a/b/c.md"))
        self.assertFalse(rx.fullmatch("context/projects/BETA/data/c.md"))
        star = self.rx("{entity}/tasks/*.md")
        self.assertTrue(star.fullmatch("company/tasks/t.md"))
        self.assertFalse(star.fullmatch("company/tasks/_archive/t.md"))

    def test_leading_double_star_matches_zero_directories(self):
        rx = self.rx("**/_index.md")
        self.assertTrue(rx.fullmatch("_index.md"))
        self.assertTrue(rx.fullmatch("a/b/_index.md"))

    def test_wildcard_that_starts_a_name_skips_underscore_and_dot_names(self):
        star = self.rx("{entity}/tasks/*.md")
        self.assertTrue(star.fullmatch("company/tasks/t.md"))
        self.assertFalse(star.fullmatch("company/tasks/_index.md"))
        self.assertFalse(star.fullmatch("company/tasks/.draft.md"))
        self.assertTrue(self.rx("{entity}/tasks/t*.md").fullmatch("company/tasks/t_x.md"))
        self.assertFalse(self.rx("{entity}/tasks/?.md").fullmatch("company/tasks/_.md"))
        self.assertFalse(self.rx("{entity}/research/*/**").fullmatch("company/research/_TEMPLATE/a.md"))
        self.assertTrue(self.rx("{entity}/research/_TEMPLATE/**").fullmatch("company/research/_TEMPLATE/a.md"))
        self.assertFalse(self.rx("**/*.md").fullmatch("a/b/_index.md"))
        self.assertTrue(self.rx("**/_index.md").fullmatch("a/b/_index.md"))
        self.assertTrue(self.rx("{entity}/data/**").fullmatch("company/data/_x/y.md"))

    def test_relative_to_base_unless_rooted(self):
        self.assertTrue(self.rx("data/x.md", base="company", level="company").fullmatch("company/data/x.md"))
        self.assertTrue(self.rx("/context/a.md", base="company", level="company").fullmatch("context/a.md"))
        self.assertTrue(self.rx("brand/", base="company", level="company").fullmatch("company/brand/logo.svg"))

    def test_named_entity_and_unknown_name(self):
        self.assertTrue(self.rx("{entity:alpha}/data/**").fullmatch("context/projects/ALPHA/data/x"))
        with self.assertRaises(ValueError):
            self.rx("{entity:GONE}/data/**")

    def test_department_file_cannot_reach_outside(self):
        with self.assertRaises(ValueError):
            self.rx("/context/x.md", base="departments/SALES", level="SALES")
        with self.assertRaises(ValueError):
            self.rx("{entity}/data/**", base="departments/SALES", level="SALES")

    def test_unknown_placeholder(self):
        with self.assertRaises(ValueError):
            self.rx("{nowhere}/x")


class LintTests(unittest.TestCase):
    def test_clean_repository_reports_only_the_homeless_kind(self):
        repo = Repo(base_files())
        try:
            code, out = repo.run("lint")
        finally:
            repo.close()
        self.assertEqual(code, 0)
        self.assertEqual(findings(out), [("WARN", "homeless", "company/placement.yaml")])

    def test_undeclared_folder_is_one_finding_even_with_an_index_in_it(self):
        repo = Repo(base_files(**{
            "context/projects/ALPHA/topics/_index.md": "x",
            "context/projects/ALPHA/topics/a/post.md": "x",
            "context/projects/ALPHA/topics/b/post.md": "x",
        }))
        try:
            _, out = repo.run("lint")
        finally:
            repo.close()
        unforeseen = [f for f in findings(out) if f[1] == "unforeseen"]
        self.assertEqual(unforeseen, [("WARN", "unforeseen", "context/projects/ALPHA/topics/")])
        self.assertIn("2 file(s)", out)

    def test_files_beside_foreseen_ones_group_as_star(self):
        repo = Repo(base_files(**{
            "context/projects/ALPHA/README.md": "x",
            "context/projects/ALPHA/runs.jsonl": "x",
        }))
        try:
            _, out = repo.run("lint")
        finally:
            repo.close()
        self.assertIn(("WARN", "unforeseen", "context/projects/ALPHA/*"), findings(out))

    def test_gitkeep_stands_for_its_folder(self):
        repo = Repo(base_files(**{
            "context/projects/ALPHA/tasks/.gitkeep": "",
            "context/projects/ALPHA/offers/.gitkeep": "",
        }))
        try:
            _, out = repo.run("lint")
        finally:
            repo.close()
        places = [f[2] for f in findings(out) if f[1] == "unforeseen"]
        self.assertEqual(places, ["context/projects/ALPHA/offers/"])

    def test_schema_error_is_an_error(self):
        broken = FOUNDATION.replace("read: never", "read: sometimes")
        repo = Repo(base_files(**{"placement.yaml": broken}))
        try:
            code, out = repo.run("lint")
        finally:
            repo.close()
        self.assertEqual(code, 1)
        self.assertIn(("ERROR", "schema", "placement.yaml"), findings(out))

    def test_unknown_key_and_undeclared_function(self):
        company = COMPANY.replace("function: finanse\n    home: context", "function: nikt\n    colour: red\n    home: context")
        repo = Repo(base_files(**{"company/placement.yaml": company}))
        try:
            code, out = repo.run("lint")
        finally:
            repo.close()
        self.assertEqual(code, 1)
        self.assertIn("unknown key `colour`", out)
        self.assertIn("function `nikt`", out)

    def test_kind_id_names_one_kind(self):
        with_ids = (FOUNDATION.replace("  - kind: wiedza encji\n", "  - kind: wiedza encji\n    id: entity-data\n")
                    .replace("  - kind: zadanie\n", "  - kind: zadanie\n    id: Task_Files\n"))
        repo = Repo(base_files(**{"placement.yaml": with_ids}))
        try:
            rules, _ = placement.load(repo.root)
            code, out = repo.run("lint")
        finally:
            repo.close()
        self.assertEqual(placement.kind_by_id(rules, "entity-data").kind, "wiedza encji")
        self.assertIsNone(placement.kind_by_id(rules, "nothing"))
        self.assertEqual(code, 1)
        self.assertIn("`id: Task_Files` is not kebab-case", out)

    def test_one_id_on_two_kinds_is_an_error(self):
        twice = (FOUNDATION.replace("  - kind: wiedza encji\n", "  - kind: wiedza encji\n    id: same\n")
                 .replace("  - kind: zadanie\n", "  - kind: zadanie\n    id: same\n"))
        repo = Repo(base_files(**{"placement.yaml": twice}))
        try:
            code, out = repo.run("lint")
        finally:
            repo.close()
        self.assertEqual(code, 1)
        self.assertIn("`id: same` already names „wiedza encji”", out)

    def test_missing_foundation_file_is_an_error(self):
        files = base_files()
        del files["placement.yaml"]
        repo = Repo(files)
        try:
            code, out = repo.run("lint")
        finally:
            repo.close()
        self.assertEqual(code, 1)
        self.assertIn(("ERROR", "schema", "placement.yaml"), findings(out))


class CollectionAndSignalTests(unittest.TestCase):
    def test_collections_from_box_yaml_need_no_rows(self):
        repo = Repo(base_files(**{
            "departments/OPS/box.yaml": (
                "name: OPS\nprefix: ops\ncollections:\n"
                "  clients:\n    shape: folder\n    anchor: client.md\n"
                "  leads:\n    shape: file\n"),
            "departments/OPS/status.md": "x",
            "departments/OPS/clients/ACME/client.md": "x",
            "departments/OPS/clients/ACME/data/note.md": "x",
            "departments/OPS/leads/beta.md": "x",
            "departments/OPS/oddities/x.md": "x",
        }))
        try:
            _, out = repo.run("lint")
            _, where = repo.run("where", "departments/OPS/clients/ACME/client.md")
        finally:
            repo.close()
        places = [f[2] for f in findings(out) if f[1] == "unforeseen"]
        self.assertEqual(places, ["departments/OPS/oddities/"])
        self.assertIn("departments/OPS/box.yaml", where)

    def test_index_and_template_are_not_entities_of_a_file_collection(self):
        repo = Repo(base_files(**{
            "departments/OPS/box.yaml": "name: OPS\nprefix: ops\ncollections:\n  leads:\n    shape: file\n",
            "departments/OPS/status.md": "x",
            "departments/OPS/leads/beta.md": "x",
            "departments/OPS/leads/_index.md": "x",
            "departments/OPS/leads/_template.md": "x",
        }))
        try:
            _, entity = repo.run("where", "departments/OPS/leads/beta.md")
            _, index = repo.run("where", "departments/OPS/leads/_index.md")
            _, template = repo.run("where", "departments/OPS/leads/_template.md")
        finally:
            repo.close()
        self.assertIn("encja kolekcji", entity)
        self.assertNotIn("encja kolekcji", index)
        self.assertNotIn("encja kolekcji", template)

    def test_signal_counts_places_and_homeless_kinds(self):
        import json
        repo = Repo(base_files(**{"context/projects/ALPHA/strange/a.md": "x",
                                  "context/projects/ALPHA/strange/b.md": "x"}))
        try:
            code, out = repo.run("signal")
        finally:
            repo.close()
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["value"], 2)
        self.assertEqual(data["details"], {"places": 1, "files": 2, "homeless": 1, "errors": 0})
        self.assertEqual(data["items"][0]["where"], "context/projects/ALPHA/strange/")


COMPANY_DECLARATION = (
    "prefix: org\ncollections:\n"
    "  partners:\n    shape: folder\n    anchor: partner.md\n"
    "  contacts:\n    shape: file\n")


def with_company_row(row: str) -> str:
    """The test company's rule set with one more kind at the head of its rows."""
    return COMPANY.replace("kinds:\n", "kinds:\n" + textwrap.indent(textwrap.dedent(row), "  "), 1)


class CompanyHoldsProjectsAndCollectionsTests(unittest.TestCase):
    """The company holds projects and collections as a department does (layout module, `company.yaml`)."""

    def files(self, **extra: str) -> dict[str, str]:
        return base_files(**{
            "company/placement.yaml": with_company_row("""\
                - kind: deklaracja Firmy
                  home: company.yaml
                  match: ["company.yaml"]
                  read: on_demand
                  source: rules
                """),
            "company/company.yaml": COMPANY_DECLARATION,
            **extra,
        })

    def test_company_collections_from_company_yaml_need_no_rows(self):
        repo = Repo(self.files(**{
            "company/partners/ACME/partner.md": "x",
            "company/partners/ACME/data/note.md": "x",
            "company/contacts/beta.md": "x",
            "company/oddities/x.md": "x",
        }))
        try:
            _, out = repo.run("lint")
            _, anchor = repo.run("where", "company/partners/ACME/partner.md")
            _, card = repo.run("where", "company/contacts/beta.md")
        finally:
            repo.close()
        places = [f[2] for f in findings(out) if f[1] == "unforeseen"]
        self.assertEqual(places, ["company/oddities/"])
        self.assertIn("[company] encja kolekcji `partners`", anchor)
        self.assertIn("kolekcja zadeklarowana w company.yaml Firmy", anchor)
        self.assertIn("(company/company.yaml)", anchor)
        self.assertIn("[company] encja kolekcji `contacts`", card)

    def test_index_is_not_an_entity_of_a_company_file_collection(self):
        repo = Repo(self.files(**{"company/contacts/beta.md": "x", "company/contacts/_index.md": "x"}))
        try:
            _, entity = repo.run("where", "company/contacts/beta.md")
            _, index = repo.run("where", "company/contacts/_index.md")
        finally:
            repo.close()
        self.assertIn("encja kolekcji", entity)
        self.assertNotIn("encja kolekcji", index)       # the index is not an entity of the collection

    def test_a_department_collection_keeps_its_box_yaml_and_level(self):
        repo = Repo(self.files(**{
            "departments/OPS/box.yaml": "name: OPS\nprefix: ops\ncollections:\n  leads:\n    shape: file\n",
            "departments/OPS/status.md": "x",
            "departments/OPS/leads/beta.md": "x",
            "company/contacts/beta.md": "x",
        }))
        try:
            _, dept = repo.run("where", "departments/OPS/leads/beta.md")
            _, view = repo.run("view")
        finally:
            repo.close()
        self.assertIn("[OPS] encja kolekcji `leads`", dept)
        self.assertIn("kolekcja zadeklarowana w box.yaml działu", dept)
        self.assertIn("## `departments/OPS/box.yaml`", view)
        self.assertIn("## `company/company.yaml`", view)
        self.assertIn("Firma (z kolekcjami z company.yaml)", view)

    def test_company_own_row_names_a_collection_file_before_the_derived_kind(self):
        repo = Repo(self.files(**{
            "company/placement.yaml": with_company_row("""\
                - kind: partner Firmy z własną regułą odczytu
                  home: partners/<PARTNER>/partner.md
                  match: ["partners/*/partner.md"]
                  read: default
                  source: rules
                """),
            "company/partners/ACME/partner.md": "x",
        }))
        try:
            _, out = repo.run("where", "company/partners/ACME/partner.md")
        finally:
            repo.close()
        own = out.index("partner Firmy z własną regułą odczytu")
        derived = out.index("encja kolekcji `partners`")
        self.assertLess(own, derived)

    def test_derived_company_kind_comes_before_the_foundation_rows(self):
        repo = Repo(self.files(**{"company/partners/ACME/partner.md": "x",
                                  "company/partners/ACME/status.md": "x"}))
        try:
            _, out = repo.run("where", "company/partners/ACME/status.md")
            _, anchor = repo.run("where", "company/partners/ACME/partner.md")
        finally:
            repo.close()
        self.assertIn("[foundation] stan pracy encji", out)        # the folder is an entity of the collection
        self.assertNotIn("encja kolekcji", out)                    # but only its anchor is the collection's kind
        self.assertTrue(anchor.splitlines()[1].startswith("  [company] encja kolekcji"), anchor)

    def test_company_projects_are_entities_and_need_no_rows(self):
        repo = Repo(self.files(**{
            "company/projects/BETA/status.md": "x",
            "company/projects/BETA/data/note.md": "x",
            "company/projects/BETA/tasks/a.md": "x",
            "company/projects/BETA/communication/m.md": "x",
            "company/projects/BETA/oddities/x.md": "x",
            "company/_index.md": "x",
        }))
        try:
            _, out = repo.run("lint")
            _, status = repo.run("where", "company/projects/BETA/status.md")
            _, data = repo.run("where", "company/projects/BETA/data/note.md")
            _, box = repo.run("where", "company/projects/BETA/box.yaml", "company/box.yaml")
        finally:
            repo.close()
        places = [f[2] for f in findings(out) if f[1] == "unforeseen"]
        self.assertEqual(places, ["company/projects/BETA/oddities/"])
        self.assertIn("[foundation] stan pracy encji", status)
        self.assertIn("[foundation] wiedza encji", data)
        # the company holds no departments: a project of the company is not one, and neither is the company
        self.assertIn("company/projects/BETA/box.yaml: nieprzewidziane", box)
        self.assertIn("company/box.yaml: nieprzewidziane", box)

    def test_company_without_a_declaration_has_no_collections(self):
        repo = Repo(base_files(**{"company/projects/BETA/status.md": "x"}))
        try:
            rules, places = placement.load(repo.root)
        finally:
            repo.close()
        self.assertEqual(places.collections, [])
        self.assertFalse([k for k in rules.kinds if k.level == "company" and k.position == 0])


class WhereAndReportTests(unittest.TestCase):
    def test_where_names_every_kind_and_says_unforeseen(self):
        repo = Repo(base_files())
        try:
            _, out = repo.run("where", "context/projects/ALPHA/data/klient.md", "nowhere/x.md")
        finally:
            repo.close()
        self.assertIn("notatka o kliencie projektu ALPHA", out)
        self.assertIn("wiedza encji", out)
        self.assertIn("nowhere/x.md: nieprzewidziane", out)
        self.assertNotIn("uwaga:", out)

    def test_where_and_view_name_errors_of_shape_before_the_answer(self):
        broken = COMPANY.replace("    read: on_demand\n    source: rules\n  - kind: CRM",
                                 "    read: sometimes\n    source: rules\n  - kind: CRM")
        repo = Repo(base_files(**{"company/placement.yaml": broken}))
        try:
            _, where = repo.run("where", "context/projects/ALPHA/data/klient.md")
            _, view = repo.run("view")
        finally:
            repo.close()
        first = where.splitlines()[0]
        self.assertTrue(first.startswith("uwaga: rozpiska ma 1 błąd(ów) kształtu w company/placement.yaml"), first)
        self.assertIn("`read` starts with none of", first)
        self.assertNotIn("[company]", where.split("\n", 1)[1])          # the broken row foresees nothing
        self.assertEqual(where.count("uwaga:"), 1)
        self.assertEqual(view.splitlines()[2][:6], "uwaga:")             # under the heading, before the levels
        self.assertNotIn("- notatka o kliencie projektu ALPHA →", view)

    def test_report_counts_functions_and_availability(self):
        repo = Repo(base_files(**{"context/projects/ALPHA/strange.txt": "x"}))
        try:
            code, out = repo.run("report")
        finally:
            repo.close()
        self.assertEqual(code, 0)
        self.assertIn("nieprzewidzianych: 1 w 1 miejscach", out)
        self.assertIn("| finanse (`finanse`) | — | 1 | 1 | nie |", out)
        self.assertIn("| sprzedaż (`sprzedaz`) | SALES | 3 | 0 | nie |", out)
        self.assertIn("| `outside` |", out)


if __name__ == "__main__":
    unittest.main()
