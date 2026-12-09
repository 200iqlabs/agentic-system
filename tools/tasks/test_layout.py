"""Tests for the department layout — run with `tools/py -m unittest tools/tasks/test_layout.py`.

One fixture repository, built the way a knowledge base looks after the move to
departments: a department with a project, a folder-shaped collection and a file-shaped
one, a folder in the department root that is not a department, and the company-level
registry. Every tool that reads the layout is asked about the same tree — the generator,
the daily report, the linter and the link graph — because the point of layout.py is that
they cannot disagree.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE_TOOLS = HERE.parent
# The neutral contract and configurations the tests were written for: the neutral copy in tools/_neutral/
# keeps them, and the files beside the tools are this repository's own, which they read by default.
NEUTRAL_TOOLS = HERE.parents[1] / "tools" / "_neutral" / "tools"
NEUTRAL_SCHEMA = NEUTRAL_TOOLS / "tasks" / "schema.yaml"
sys.path.insert(0, str(HERE))
import layout  # noqa: E402
import regen  # noqa: E402
import regen_today  # noqa: E402

import yaml  # noqa: E402

LINT = TEMPLATE_TOOLS / "context-lint" / "lint.py"
GRAPH = TEMPLATE_TOOLS / "context-graph" / "graph.py"


def git(root, *args, env=None):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   cwd=root, check=True, capture_output=True,
                   env={**os.environ, **(env or {})})


def next_id_without_origin(test) -> str:
    """regen.next_id() in the fixture repository, which has no remote: the number comes, and a
    warning naming the missing origin goes to standard error (D1)."""
    regen._said.clear()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        found = regen.next_id()
    test.assertIn("no remote `origin`", err.getvalue())
    return found


def task(task_id, title, status="open"):
    # `open` by default: a board gives a full row only to a task in progress or blocked, and
    # these tests find a task on the board of its entity by the link in that row.
    return (f"---\nid: {task_id}\ntitle: \"{title}\"\nowner: alice\nstatus: {status}\n"
            f"priority: normal\ncreated: 2026-01-05\n---\n\nBody.\n")


STATUS = ("# Status\n\n> **Last updated:** 2026-01-05\n\n| Stan | Pozycja | Piłka | Notatka |\n"
          "|---|---|---|---|\n\n## Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")


class LayoutFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema["entity_roots"] = []
        schema["departments"] = {"roots": ["departments"], "marker": "box.yaml",
                                 "projects_dir": "projects"}
        schema.pop("template_example_entity", None)
        schema["id_prefix"] = "TST"
        self.schema = schema
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        lint_cfg = yaml.safe_load((NEUTRAL_TOOLS / "context-lint" / "config.yaml")
                                  .read_text(encoding="utf-8"))
        lint_cfg["scan_roots"] = []
        # The checks of other tools (the settings block) call scripts this throwaway repository does not
        # carry; they are tested with their tools, and here would only report that the script is missing.
        lint_cfg["external_checks"] = []
        self.write("tools/context-lint/config.yaml", yaml.safe_dump(lint_cfg, allow_unicode=True))
        graph_cfg = yaml.safe_load((NEUTRAL_TOOLS / "context-graph" / "config.yaml")
                                   .read_text(encoding="utf-8"))
        self.write("tools/context-graph/config.yaml", yaml.safe_dump(graph_cfg, allow_unicode=True))

        # company level
        self.write("context/tasks/_index.md", "# Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        self.write("context/tasks/company-policy.md", task("TST-1", "Company policy"))
        # department root
        self.write("departments/_index.md", "# Departments\n\n| Dział |\n|---|\n| SALES |\n| OPS |\n")
        self.write("departments/SALES/box.yaml",
                   "name: SALES\nprefix: sales\ncollections:\n"
                   "  customers:\n    shape: folder\n    anchor: customer.md\n"
                   "  prospects:\n    shape: file\n")
        self.write("departments/SALES/status.md", STATUS)
        self.write("departments/SALES/catalog.md",
                   "# Catalog\n\n- `customers/` — klienci\n- `prospects/` — prospekci\n")
        self.write("departments/SALES/_index.md", "# Projects\n\n| Projekt |\n|---|\n| FAIR_2026 |\n")
        self.write("departments/SALES/tasks/call-back.md", task("TST-2", "Call back"))
        # project
        fair = "departments/SALES/projects/FAIR_2026"
        self.write(f"{fair}/project.md", "# Fair\n")
        self.write(f"{fair}/status.md", STATUS)
        self.write(f"{fair}/catalog.md", "# Catalog\n\n- `data/notes.md` — notatki\n")
        self.write(f"{fair}/tasks/book-stand.md", task("TST-3", "Book the stand"))
        self.write(f"{fair}/data/notes.md", "> **Last updated:** 2026-01-05\n\nNotes.\n")
        # folder-shaped collection
        self.write("departments/SALES/customers/_index.md", "# Customers\n\n| Klient |\n|---|\n| ACME |\n")
        acme = "departments/SALES/customers/ACME"
        self.write(f"{acme}/customer.md", "# Acme\n")
        self.write(f"{acme}/status.md", STATUS)
        self.write(f"{acme}/catalog.md", "# Catalog\n")
        self.write(f"{acme}/tasks/renew.md", task("TST-4", "Renew the contract"))
        # file-shaped collection
        self.write("departments/SALES/prospects/_index.md", "# Prospects\n\n- globex.md\n")
        self.write("departments/SALES/prospects/globex.md", "# Globex\n")
        # a folder in the department root with no marker
        self.write("departments/OPS/status.md", STATUS)
        self.write("departments/OPS/catalog.md", "# Catalog\n")

        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def rel(self, p):
        return Path(p).resolve().relative_to(self.root).as_posix()

    def lint(self):
        out = subprocess.run(
            [sys.executable, str(LINT), "--json", "--root", str(self.root),
             "--config", str(self.root / "tools/context-lint/config.yaml")],
            capture_output=True, text=True, encoding="utf-8")
        return json.loads(out.stdout)["findings"]


class LayoutTest(LayoutFixture):
    def test_number_prefix_is_read_from_the_marker_beside_the_prefix(self):
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\nnumber_prefix: deals\n")
        sales = layout.load(self.root, self.schema).departments[0]
        self.assertEqual((sales.prefix, sales.number_prefix), ("sales", "deals"))
        self.write("departments/SALES/box.yaml", "name: SALES\nprefix: sales\nnumber_prefix:\n")
        self.assertIsNone(layout.load(self.root, self.schema).departments[0].number_prefix)

    def test_department_found_by_marker_and_holds_its_entities(self):
        lay = layout.load(self.root, self.schema)
        self.assertEqual([d.name for d in lay.departments], ["SALES"])
        sales = lay.departments[0]
        self.assertEqual(sales.prefix, "sales")
        self.assertIsNone(sales.number_prefix, "no `number_prefix` in the marker — the numbers take `prefix`")
        self.assertEqual([(c.name, c.shape, c.anchor) for c in sales.collections],
                         [("customers", "folder", "customer.md"), ("prospects", "file", None)])
        self.assertEqual(
            [self.rel(e) for e in lay.folder_entities()],
            ["departments/SALES", "departments/SALES/customers/ACME",
             "departments/SALES/projects/FAIR_2026"])
        self.assertEqual(
            sorted(self.rel(p) for p in lay.nested_entities(sales.path)),
            ["departments/SALES/customers", "departments/SALES/projects",
             "departments/SALES/prospects"])
        self.assertEqual(lay.problems, [])

    def test_projects_index_is_the_departments_own(self):
        lay = layout.load(self.root, self.schema)
        by_kind = {c.kind: c for c in lay.containers() if c.kind in ("projects", "departments")}
        self.assertEqual(self.rel(by_kind["projects"].index), "departments/SALES/_index.md")
        self.assertTrue(by_kind["departments"].strict)

    def test_both_layouts_at_once_count_a_department_once(self):
        self.write("context/projects/LEGAL/box.yaml", "name: LEGAL\n")
        self.write("context/projects/LEGACY/status.md", STATUS)
        schema = dict(self.schema, entity_roots=["context/projects"],
                      departments={"roots": ["departments", "context/projects"]})
        lay = layout.load(self.root, schema)
        entities = [self.rel(e) for e in lay.folder_entities()]
        self.assertEqual(entities.count("context/projects/LEGAL"), 1)
        self.assertIn("context/projects/LEGACY", entities)
        flat = [c for c in lay.containers() if self.rel(c.path) == "context/projects"]
        self.assertEqual(len(flat), 1)
        self.assertFalse(flat[0].strict)

    def test_broken_marker_is_reported_not_guessed(self):
        self.write("departments/SALES/box.yaml",
                   "name: SALEZ\ncollections:\n  customers:\n    shape: table\n"
                   "  projects:\n    shape: folder\n")
        lay = layout.load(self.root, self.schema)
        text = "\n".join(lay.problems)
        self.assertIn("SALEZ", text)
        self.assertIn("shape: table", text)
        self.assertIn("repeats the projects directory", text)
        self.assertEqual(lay.departments[0].collections, ())


class GeneratorTest(LayoutFixture):
    def configure(self):
        regen.errors.clear()
        regen.configure(self.root, self.root / "tools/tasks/schema.yaml")

    def test_tasks_indexed_on_both_levels_and_in_collections(self):
        self.configure()
        tasks = {t["id"]: t["entity"] for t in regen.collect_tasks()}
        self.assertEqual(tasks, {"TST-1": "—", "TST-2": "SALES",
                                 "TST-3": "FAIR_2026", "TST-4": "ACME"})
        self.assertEqual(regen.errors, [])

    def test_boards_of_department_and_project_are_written(self):
        self.configure()
        sys.argv = ["regen.py", "--root", str(self.root),
                    "--schema", str(self.root / "tools/tasks/schema.yaml")]
        self.assertEqual(regen.main(), 0)
        sales = (self.root / "departments/SALES/status.md").read_text(encoding="utf-8")
        fair = (self.root / "departments/SALES/projects/FAIR_2026/status.md").read_text(encoding="utf-8")
        self.assertIn("(tasks/call-back.md)", sales)
        self.assertNotIn("book-stand", sales)
        self.assertIn("(tasks/book-stand.md)", fair)
        index = (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")
        self.assertIn("`departments/SALES/projects/FAIR_2026/tasks/book-stand.md`", index)

    def test_misplaced_task_directory_is_reported(self):
        self.write("departments/SALES/data/tasks/stray.md", task("TST-9", "Stray"))
        self.write("departments/OPS/tasks/no-marker.md", task("TST-8", "No marker"))
        self.configure()
        regen.find_task_dirs()
        text = "\n".join(regen.errors)
        self.assertIn("departments/SALES/data/tasks", text)
        self.assertIn("departments/OPS/tasks", text)

    def test_next_id_sees_every_level(self):
        self.configure()
        self.assertEqual(next_id_without_origin(self), "TST-5")


class ReportTest(LayoutFixture):
    def test_department_silence_ignores_its_projects(self):
        old = {"GIT_AUTHOR_DATE": "2026-01-01T12:00:00", "GIT_COMMITTER_DATE": "2026-01-01T12:00:00"}
        git(self.root, "commit", "-q", "--amend", "--no-edit", "--date=2026-01-01T12:00:00", env=old)
        self.write("departments/SALES/projects/FAIR_2026/data/more.md", "More.\n")
        new = {"GIT_AUTHOR_DATE": "2026-03-01T12:00:00", "GIT_COMMITTER_DATE": "2026-03-01T12:00:00"}
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "project work", env=new)
        regen.configure(self.root, self.root / "tools/tasks/schema.yaml")
        silent = dict(regen_today.silent_entities(date(2026, 3, 2), 30))
        self.assertIn("SALES", silent)
        self.assertIn("ACME", silent)
        self.assertNotIn("FAIR_2026", silent)

    def test_with_the_activity_key_the_department_is_still_measured_without_its_projects(self):
        # The contract's rule of a move (D2) on top of the measure's own exclusions: the project's
        # work keeps only the project off the quiet list, and a housekeeping commit to the
        # department's own files is no move of the department.
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(
            {**self.schema, "activity": {"skip_merges": True, "housekeeping_scopes": ["sys"]}},
            allow_unicode=True))
        old = {"GIT_AUTHOR_DATE": "2026-01-01T12:00:00", "GIT_COMMITTER_DATE": "2026-01-01T12:00:00"}
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "--amend", "--no-edit", "--date=2026-01-01T12:00:00", env=old)
        new = {"GIT_AUTHOR_DATE": "2026-03-01T12:00:00", "GIT_COMMITTER_DATE": "2026-03-01T12:00:00"}
        self.write("departments/SALES/projects/FAIR_2026/data/more.md", "More.\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "feat(FAIR_2026): project work", env=new)
        self.write("departments/SALES/catalog.md", "# Catalog\n\n- `customers/` — klienci\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "chore(sys): tidy the catalogs", env=new)
        regen.configure(self.root, self.root / "tools/tasks/schema.yaml")
        silent = dict(regen_today.silent_entities(date(2026, 3, 2), 30))
        self.assertEqual(silent.get("SALES"), 60)
        self.assertIn("ACME", silent)
        self.assertNotIn("FAIR_2026", silent)


class LintTest(LayoutFixture):
    def test_department_scopes_are_checked(self):
        findings = self.lint()
        errors = [(f["check"], f["path"]) for f in findings if f["level"] == "ERROR"]
        self.assertIn(("structure", "departments/OPS/box.yaml"), errors)
        self.assertEqual([e for e in errors if e[0] != "structure"], [])

    def test_project_file_reported_once_not_again_under_its_department(self):
        self.write("departments/SALES/projects/FAIR_2026/data/uncatalogued.md", "x\n")
        hits = [f for f in self.lint()
                if f["check"] == "catalog" and "uncatalogued" in f["path"]]
        self.assertEqual(len(hits), 1, hits)

    def test_folder_name_used_twice_is_an_error(self):
        acme = "departments/SALES/projects/ACME"
        for name in ("project.md", "status.md", "catalog.md"):
            self.write(f"{acme}/{name}", STATUS if name == "status.md" else "# x\n")
        self.write("departments/SALES/_index.md", "# Projects\n\n| FAIR_2026 |\n| ACME |\n")
        paths = [f["path"] for f in self.lint() if f["check"] == "entity-name"]
        self.assertEqual(sorted(paths), ["departments/SALES/customers/ACME",
                                         "departments/SALES/projects/ACME"])

    def test_missing_collection_anchor_is_a_structure_error(self):
        (self.root / "departments/SALES/customers/ACME/customer.md").unlink()
        errors = [(f["check"], f["path"]) for f in self.lint() if f["level"] == "ERROR"]
        self.assertIn(("structure", "departments/SALES/customers/ACME/customer.md"), errors)

    def test_unreadable_layout_is_an_error_not_a_silent_skip(self):
        schema = dict(self.schema, departments={"roots": [123]})
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        layout_errors = [f for f in self.lint() if f["check"] == "layout"]
        self.assertEqual(len(layout_errors), 1, layout_errors)
        self.assertEqual(layout_errors[0]["level"], "ERROR")
        self.assertIn("not checked", layout_errors[0]["message"])
        # A run scoped to one entity — the way /sa-close-session lints — still says so.
        out = subprocess.run(
            [sys.executable, str(LINT), "--json", "--root", str(self.root),
             "--config", str(self.root / "tools/context-lint/config.yaml"),
             str(self.root / "departments/SALES")],
            capture_output=True, text=True, encoding="utf-8")
        scoped = [f for f in json.loads(out.stdout)["findings"] if f["check"] == "layout"]
        self.assertEqual(len(scoped), 1, scoped)
        self.assertEqual(out.returncode, 1)

    def test_empty_collection_is_reported_and_a_department_without_projects_is_not(self):
        self.assertEqual([f for f in self.lint() if f["check"] == "empty-scope"], [])
        # OPS becomes a department with no projects/ at all; SALES declares a collection
        # nothing has been filed in yet.
        self.write("departments/OPS/box.yaml", "name: OPS\n")
        self.write("departments/SALES/box.yaml",
                   "name: SALES\nprefix: sales\ncollections:\n"
                   "  customers:\n    shape: folder\n    anchor: customer.md\n"
                   "  prospects:\n    shape: file\n"
                   "  partners:\n    shape: folder\n")
        self.write("departments/SALES/partners/_index.md", "# Partners\n")
        empty = [f for f in self.lint() if f["check"] == "empty-scope"]
        self.assertEqual([(f["level"], f["path"]) for f in empty],
                         [("WARN", "departments/SALES/partners")])
        self.assertIn("departments/SALES/box.yaml", empty[0]["message"])

    def test_projects_index_of_a_department_is_not_an_orphan(self):
        orphans = [f["path"] for f in self.lint() if f["check"] == "orphan"]
        self.assertNotIn("departments/SALES/_index.md", orphans)
        self.assertNotIn("departments/_index.md", orphans)


class GraphTest(LayoutFixture):
    def test_file_in_project_belongs_to_the_project(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("graph_under_test", GRAPH)
        graph = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = graph
        spec.loader.exec_module(graph)
        cfg = graph.load_config(str(self.root / "tools/context-graph/config.yaml"))
        rules = graph.resolve_rules(cfg, str(self.root))
        self.assertIn("departments", graph.node_roots(cfg, rules))
        found = graph.entity_of("departments/SALES/projects/FAIR_2026/data/notes.md",
                                rules["entity_scopes"])
        self.assertEqual(found, ("FAIR_2026", "departments/SALES/projects/FAIR_2026"))
        found = graph.entity_of("departments/SALES/data/x.md", rules["entity_scopes"])
        self.assertEqual(found, ("SALES", "departments/SALES"))


class CompanyFixture(LayoutFixture):
    """The same tree, with the company the contract names: one entity in one fixed place,
    with a board, a catalog and a task of its own — beside the registry, which keeps the
    task with no entity."""

    def setUp(self):
        super().setUp()
        self.schema["company"] = "company"
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(self.schema, allow_unicode=True))
        self.write("company/status.md", STATUS)
        self.write("company/catalog.md", "# Catalog\n\n- `data/policy.md` — polityka\n")
        self.write("company/data/policy.md", "Policy.\n")
        self.write("company/tasks/budget.md", task("TST-5", "Close the budget"))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "company")


class CompanyLayoutTest(CompanyFixture):
    def test_company_is_an_entity_and_not_a_container(self):
        lay = layout.load(self.root, self.schema)
        self.assertEqual(self.rel(lay.company), "company")
        self.assertIn("company", [self.rel(e) for e in lay.folder_entities()])
        self.assertNotIn("company", [self.rel(c.path) for c in lay.containers()])
        self.assertIn("company", [self.rel(b) for b in lay.search_bases()])
        self.assertIn("company/tasks", [self.rel(d) for d in lay.task_dirs("tasks")])
        self.assertEqual([self.rel(p) for p in lay.nested_entities(lay.company)], ["company/projects"])
        self.assertEqual(lay.departments[0].name, "SALES")
        self.assertNotIn("company", [d.name for d in lay.departments], "the company is not a department")
        self.assertIn("company", lay.entity_names())
        self.assertEqual(lay.problems, [])

    def test_no_key_no_company_and_no_folder_no_entity(self):
        bare = dict(self.schema)
        bare.pop("company")
        lay = layout.load(self.root, bare)
        self.assertIsNone(lay.company)
        self.assertNotIn("company", [self.rel(e) for e in lay.folder_entities()])
        lay = layout.load(self.root, dict(self.schema, company="nowhere"))
        self.assertIsNone(lay.company_entity())
        self.assertNotIn("nowhere", [self.rel(e) for e in lay.folder_entities()])
        self.assertEqual(lay.problems, [])

    def test_company_holding_a_root_or_the_registry_is_refused(self):
        lay = layout.load(self.root, dict(self.schema, company="departments"))
        self.assertIsNone(lay.company)
        self.assertIn("holds the declared root", "\n".join(lay.problems))
        lay = layout.load(self.root, dict(self.schema, company="context"))
        self.assertIsNone(lay.company)
        self.assertIn("is the task registry", "\n".join(lay.problems))
        lay = layout.load(self.root, dict(self.schema, company="../elsewhere"))
        self.assertIsNone(lay.company)
        self.assertIn("not a directory inside the repository", "\n".join(lay.problems))


class CompanyGeneratorTest(CompanyFixture):
    def configure(self):
        regen.errors.clear()
        regen.configure(self.root, self.root / "tools/tasks/schema.yaml")

    def test_company_task_indexed_and_shown_on_the_company_board(self):
        self.configure()
        tasks = {t["id"]: t["entity"] for t in regen.collect_tasks()}
        self.assertEqual(tasks["TST-5"], "company")
        self.assertEqual(tasks["TST-1"], "—")  # the registry keeps the task with no entity
        self.assertEqual(regen.errors, [])
        sys.argv = ["regen.py", "--root", str(self.root),
                    "--schema", str(self.root / "tools/tasks/schema.yaml")]
        self.assertEqual(regen.main(), 0)
        board = (self.root / "company/status.md").read_text(encoding="utf-8")
        self.assertIn("(tasks/budget.md)", board)
        self.assertNotIn("company-policy", board)
        index = (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")
        self.assertIn("`company/tasks/budget.md`", index)
        self.assertIn("| company |", index)
        self.assertEqual(next_id_without_origin(self), "TST-6")

    def test_company_task_dir_without_the_key_is_not_indexed(self):
        bare = dict(self.schema)
        bare.pop("company")
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(bare, allow_unicode=True))
        self.configure()
        self.assertNotIn("TST-5", {t["id"] for t in regen.collect_tasks()})


class CompanyReportTest(CompanyFixture):
    def test_company_measured_for_silence_and_read_for_blockers(self):
        self.write("company/status.md", STATUS.replace(
            "|---|---|---|---|\n",
            "|---|---|---|---|\n| 🔴 | Grant decision | Funder | waiting |\n"))
        regen.configure(self.root, self.root / "tools/tasks/schema.yaml")
        ages = dict(regen_today.entity_ages(date.today()))
        self.assertIn("company", ages)
        blocked = regen_today.blocked_rows()
        self.assertIn(("company", "Grant decision — waiting on: Funder"),
                      [(e, r) for e, r in blocked])


class CompanyLintTest(CompanyFixture):
    def test_company_checked_as_an_entity_without_an_index_row(self):
        findings = self.lint()
        errors = [(f["check"], f["path"]) for f in findings if f["level"] == "ERROR"]
        self.assertEqual([e for e in errors if e[0] != "structure"], [])
        self.assertFalse([f for f in findings if f["path"].startswith("company")
                          and f["check"] == "index"])
        (self.root / "company/catalog.md").unlink()
        self.write("company/data/uncatalogued.md", "x\n")
        errors = [(f["check"], f["path"]) for f in self.lint() if f["level"] == "ERROR"]
        self.assertIn(("structure", "company/catalog.md"), errors)
        self.assertFalse([e for e in errors if e[0] == "index" and e[1].startswith("company")])

    def test_per_entity_checks_reach_the_company(self):
        self.write("company/data/uncatalogued.md", "x\n")
        self.write("company/status.md", STATUS.replace(
            "|---|---|---|---|\n", "|---|---|---|---|\n| ⚪ | Hand-written | us | x |\n"))
        self.write("company/data/confirmed.md", "---\nverified:\n  - by: alice\n---\nx\n")
        self.write("company/catalog.md",
                   "# Catalog\n\n- `data/policy.md`\n- `data/confirmed.md`\n")
        errors = {(f["check"], f["path"]) for f in self.lint() if f["level"] == "ERROR"}
        self.assertIn(("catalog", "company/data/uncatalogued.md"), errors)
        self.assertIn(("manual-task", "company/status.md"), errors)
        self.assertIn(("verified-shape", "company/data/confirmed.md"), errors)

    def test_company_name_is_held_against_every_other_entity(self):
        clash = "departments/SALES/projects/Company"
        for name in ("project.md", "status.md", "catalog.md"):
            self.write(f"{clash}/{name}", STATUS if name == "status.md" else "# x\n")
        self.write("departments/SALES/_index.md", "# Projects\n\n| FAIR_2026 |\n| Company |\n")
        paths = sorted(f["path"] for f in self.lint() if f["check"] == "entity-name")
        self.assertEqual(paths, ["company", clash])

    def test_company_anchors_are_not_orphans(self):
        orphans = [f["path"] for f in self.lint() if f["check"] == "orphan"]
        self.assertNotIn("company/status.md", orphans)
        self.assertNotIn("company/catalog.md", orphans)


class CompanyGraphTest(CompanyFixture):
    def test_file_in_company_belongs_to_the_company(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("graph_company_under_test", GRAPH)
        graph = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = graph
        spec.loader.exec_module(graph)
        cfg = graph.load_config(str(self.root / "tools/context-graph/config.yaml"))
        rules = graph.resolve_rules(cfg, str(self.root))
        self.assertIn("company", graph.node_roots(cfg, rules))
        self.assertEqual(rules["entities"], ["company"])
        self.assertNotIn("company", rules["entity_scopes"])
        self.assertEqual(graph.entity_of("company/data/policy.md", rules["entity_scopes"],
                                         rules["entities"]), ("company", "company"))
        # Its folders are not entities: a file one level down still belongs to the company.
        self.assertEqual(graph.entity_of("company/brand/templates/x.md", rules["entity_scopes"],
                                         rules["entities"]), ("company", "company"))
        self.assertTrue(graph.exempt(str(self.root), "company/status.md", rules))
        self.assertTrue(graph.exempt(str(self.root), "company/catalog.md", rules))
        self.assertFalse(graph.exempt(str(self.root), "company/data/policy.md", rules))


class CompanyHoldingsFixture(CompanyFixture):
    """The company with projects and collections of its own: a project, a folder-shaped
    collection and a file-shaped one, declared in `company.yaml` the way a department
    declares them in `box.yaml`; the company's own `_index.md` lists them."""

    DECLARATION = ("prefix: tst\ncollections:\n"
                   "  partners:\n    shape: folder\n    anchor: partner.md\n"
                   "  watchlist:\n    shape: file\n")

    def setUp(self):
        super().setUp()
        self.write("company/company.yaml", self.DECLARATION)
        self.write("company/_index.md", "# Company projects\n\n| Projekt |\n|---|\n| GRANT_2026 |\n")
        grant = "company/projects/GRANT_2026"
        self.write(f"{grant}/project.md", "# Grant\n")
        self.write(f"{grant}/status.md", STATUS)
        self.write(f"{grant}/catalog.md", "# Catalog\n\n- `data/notes.md` — notatki\n")
        self.write(f"{grant}/tasks/apply.md", task("TST-6", "Apply for the grant"))
        self.write(f"{grant}/data/notes.md", "> **Last updated:** 2026-01-05\n\nNotes.\n")
        self.write("company/partners/_index.md", "# Partners\n\n| Partner |\n|---|\n| ZETA |\n")
        zeta = "company/partners/ZETA"
        self.write(f"{zeta}/partner.md", "# Zeta\n")
        self.write(f"{zeta}/status.md", STATUS)
        self.write(f"{zeta}/catalog.md", "# Catalog\n")
        self.write(f"{zeta}/tasks/call.md", task("TST-7", "Call Zeta"))
        self.write("company/watchlist/_index.md", "# Watchlist\n\n- initech.md\n")
        self.write("company/watchlist/initech.md", "# Initech\n")
        self.write("company/catalog.md",
                   "# Catalog\n\n- `data/policy.md` — polityka\n- `partners/` — partnerzy\n"
                   "- `watchlist/` — obserwowani\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "company holdings")


class CompanyHoldingsLayoutTest(CompanyHoldingsFixture):
    def test_company_holds_projects_and_collections_like_a_department(self):
        lay = layout.load(self.root, self.schema)
        holder = lay.company_holder
        self.assertEqual((holder.name, holder.prefix), ("company", "tst"))
        self.assertEqual(self.rel(holder.projects), "company/projects")
        self.assertEqual([(c.name, c.shape, c.anchor) for c in holder.collections],
                         [("partners", "folder", "partner.md"), ("watchlist", "file", None)])
        self.assertEqual(
            [self.rel(e) for e in lay.folder_entities()],
            ["company", "company/partners/ZETA", "company/projects/GRANT_2026",
             "departments/SALES", "departments/SALES/customers/ACME",
             "departments/SALES/projects/FAIR_2026"])
        self.assertEqual(
            sorted(self.rel(p) for p in lay.nested_entities(lay.company)),
            ["company/partners", "company/projects", "company/watchlist"])
        self.assertEqual([d.name for d in lay.departments], ["SALES"])
        self.assertEqual(lay.problems, [])

    def test_the_companys_projects_are_listed_by_its_own_index(self):
        lay = layout.load(self.root, self.schema)
        by_kind = {c.kind: c for c in lay.containers() if self.rel(c.path).startswith("company/")
                   and c.kind != "collection"}
        self.assertEqual(self.rel(by_kind["projects"].index), "company/_index.md")
        self.assertEqual(self.rel(by_kind["projects"].department), "company")
        collections = {self.rel(c.path): (c.shape, self.rel(c.index), c.anchor)
                       for c in lay.containers() if c.kind == "collection"
                       and self.rel(c.path).startswith("company/")}
        self.assertEqual(collections, {
            "company/partners": ("folder", "company/partners/_index.md", "partner.md"),
            "company/watchlist": ("file", "company/watchlist/_index.md", None)})
        self.assertIn("company/projects/GRANT_2026/tasks", [self.rel(d) for d in lay.task_dirs("tasks")])
        self.assertIn("company/partners/ZETA/tasks", [self.rel(d) for d in lay.task_dirs("tasks")])
        self.assertIn("grant_2026", lay.entity_names())

    def test_no_declaration_file_still_has_projects_at_the_default_place(self):
        (self.root / "company/company.yaml").unlink()
        lay = layout.load(self.root, self.schema)
        self.assertEqual(lay.company_holder.collections, ())
        self.assertIsNone(lay.company_holder.prefix)
        self.assertIn("company/projects/GRANT_2026", [self.rel(e) for e in lay.folder_entities()])
        self.assertNotIn("company/partners/ZETA", [self.rel(e) for e in lay.folder_entities()])
        self.assertEqual(lay.problems, [])

    def test_no_company_no_holder(self):
        bare = dict(self.schema)
        bare.pop("company")
        lay = layout.load(self.root, bare)
        self.assertIsNone(lay.company_holder)
        self.assertNotIn("company/projects/GRANT_2026", [self.rel(e) for e in lay.folder_entities()])
        lay = layout.load(self.root, dict(self.schema, company="nowhere"))
        self.assertIsNone(lay.company_holder)

    def test_broken_declaration_is_reported_not_guessed(self):
        self.write("company/company.yaml",
                   "prefix: tst\ncollections:\n  partners:\n    shape: table\n"
                   "  projects:\n    shape: folder\n  ../elsewhere:\n    shape: folder\n")
        lay = layout.load(self.root, self.schema)
        text = "\n".join(lay.problems)
        self.assertIn("company/company.yaml", text)
        self.assertIn("shape: table", text)
        self.assertIn("repeats the projects directory", text)
        self.assertIn("must be a directory inside the holder", text)
        self.assertEqual(lay.company_holder.collections, ())
        self.write("company/company.yaml", "- not\n- a mapping\n")
        self.assertIn("not a mapping", "\n".join(layout.load(self.root, self.schema).problems))
        self.write("company/company.yaml", "prefix: [unclosed\n")
        self.assertIn("unreadable", "\n".join(layout.load(self.root, self.schema).problems))

    def test_a_collection_in_a_folder_of_the_entity_layout_is_refused(self):
        self.write("company/company.yaml",
                   "collections:\n  data:\n    shape: file\n  data/finanse:\n    shape: folder\n")
        lay = layout.load(self.root, self.schema)
        self.assertEqual(lay.company_holder.collections, ())
        self.assertEqual(sum("a folder of the entity layout" in p for p in lay.problems), 2)

    def test_departments_inside_the_company_are_still_refused(self):
        lay = layout.load(self.root, dict(self.schema, company="departments"))
        self.assertIsNone(lay.company)
        self.assertIsNone(lay.company_holder)


class CompanyHoldingsGeneratorTest(CompanyHoldingsFixture):
    def configure(self):
        regen.errors.clear()
        regen.configure(self.root, self.root / "tools/tasks/schema.yaml")

    def test_tasks_of_the_companys_projects_and_collections_are_indexed(self):
        self.configure()
        tasks = {t["id"]: t["entity"] for t in regen.collect_tasks()}
        self.assertEqual(tasks["TST-5"], "company")
        self.assertEqual(tasks["TST-6"], "GRANT_2026")
        self.assertEqual(tasks["TST-7"], "ZETA")
        self.assertEqual(regen.errors, [])
        self.assertEqual(next_id_without_origin(self), "TST-8")

    def test_boards_of_the_company_and_its_project_are_written_apart(self):
        self.configure()
        sys.argv = ["regen.py", "--root", str(self.root),
                    "--schema", str(self.root / "tools/tasks/schema.yaml")]
        self.assertEqual(regen.main(), 0)
        company = (self.root / "company/status.md").read_text(encoding="utf-8")
        grant = (self.root / "company/projects/GRANT_2026/status.md").read_text(encoding="utf-8")
        self.assertIn("(tasks/budget.md)", company)
        self.assertNotIn("apply", company)
        self.assertIn("(tasks/apply.md)", grant)
        index = (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")
        self.assertIn("`company/projects/GRANT_2026/tasks/apply.md`", index)

    def test_misplaced_task_directory_in_the_company_is_reported(self):
        self.write("company/data/tasks/stray.md", task("TST-9", "Stray"))
        self.write("company/projects/NO_PROJECT_MD/tasks/x.md", task("TST-10", "No project file"))
        self.configure()
        regen.find_task_dirs()
        text = "\n".join(regen.errors)
        self.assertIn("company/data/tasks", text)

    def test_a_task_in_a_collection_the_declaration_lost_is_reported(self):
        self.write("company/company.yaml", "prefix: tst\n")
        self.configure()
        regen.find_task_dirs()
        self.assertIn("company/partners/ZETA/tasks", "\n".join(regen.errors))

    def test_a_commit_with_a_task_in_a_company_collection_keeps_it_on_the_board(self):
        # The generator runs on a snapshot of the index at commit time: without `company.yaml`
        # in it the collection is unknown, its task directory is refused and the task is lost.
        self.write("company/partners/ZETA/tasks/second.md", task("TST-8", "Second call"))
        git(self.root, "add", "company/partners/ZETA/tasks/second.md")
        done = subprocess.run([sys.executable, str(HERE / "regen.py"), "--stage", "--root", str(self.root),
                               "--schema", str(self.root / "tools/tasks/schema.yaml")],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("does not allow", done.stderr)
        staged = subprocess.run(["git", "show", ":company/partners/ZETA/status.md"], cwd=self.root,
                                capture_output=True, text=True, encoding="utf-8").stdout
        self.assertIn("(tasks/second.md)", staged)
        index = subprocess.run(["git", "show", ":context/tasks/_index.md"], cwd=self.root,
                               capture_output=True, text=True, encoding="utf-8").stdout
        self.assertIn("company/partners/ZETA/tasks/second.md", index)

    def test_numbers_of_the_companys_projects_and_collections_take_the_companys_prefix(self):
        import id_alloc
        for entity in ("company", "company/projects/GRANT_2026", "company/partners/ZETA"):
            self.assertEqual(id_alloc.entity_prefix(self.root, self.schema, self.root / entity), "tst")
        with self.assertRaises(id_alloc.IdError):
            id_alloc.entity_prefix(self.root, self.schema, self.root / "company/projects/NOT_A_PROJECT")
        declared, _ = id_alloc.declared_prefixes(self.root, self.schema)
        self.assertEqual([p for p, _w in declared if p == "tst"], ["tst"], "the prefix is declared once")


class CompanyHoldingsReportTest(CompanyHoldingsFixture):
    def test_company_silence_ignores_its_projects(self):
        old = {"GIT_AUTHOR_DATE": "2026-01-01T12:00:00", "GIT_COMMITTER_DATE": "2026-01-01T12:00:00"}
        git(self.root, "commit", "-q", "--amend", "--no-edit", "--date=2026-01-01T12:00:00", env=old)
        self.write("company/projects/GRANT_2026/data/more.md", "More.\n")
        new = {"GIT_AUTHOR_DATE": "2026-03-01T12:00:00", "GIT_COMMITTER_DATE": "2026-03-01T12:00:00"}
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "project work", env=new)
        regen.configure(self.root, self.root / "tools/tasks/schema.yaml")
        silent = dict(regen_today.silent_entities(date(2026, 3, 2), 30))
        self.assertIn("company", silent)
        self.assertIn("ZETA", silent)
        self.assertNotIn("GRANT_2026", silent)


class CompanyHoldingsLintTest(CompanyHoldingsFixture):
    def test_the_companys_projects_and_collections_are_checked_and_clean(self):
        errors = [(f["check"], f["path"]) for f in self.lint() if f["level"] == "ERROR"]
        self.assertEqual([e for e in errors if e[0] != "structure"], [])
        self.assertNotIn("company/projects", " ".join(p for _c, p in errors))

    def test_project_file_reported_once_not_again_under_the_company(self):
        self.write("company/projects/GRANT_2026/data/uncatalogued.md", "x\n")
        hits = [f for f in self.lint() if f["check"] == "catalog" and "uncatalogued" in f["path"]]
        self.assertEqual(len(hits), 1, hits)
        self.assertEqual(hits[0]["path"], "company/projects/GRANT_2026/data/uncatalogued.md")

    def test_a_project_of_the_company_needs_its_files_and_an_index_row(self):
        (self.root / "company/projects/GRANT_2026/project.md").unlink()
        errors = [(f["check"], f["path"]) for f in self.lint() if f["level"] == "ERROR"]
        self.assertIn(("structure", "company/projects/GRANT_2026/project.md"), errors)
        self.write("company/projects/GRANT_2026/project.md", "# Grant\n")
        self.write("company/_index.md", "# Company projects\n\n| Projekt |\n|---|\n")
        errors = [(f["check"], f["path"]) for f in self.lint() if f["level"] == "ERROR"]
        self.assertTrue([e for e in errors if e[0] == "index" and "GRANT_2026" in e[1]], errors)

    def test_missing_anchor_of_a_company_collection_is_a_structure_error(self):
        (self.root / "company/partners/ZETA/partner.md").unlink()
        errors = [(f["check"], f["path"]) for f in self.lint() if f["level"] == "ERROR"]
        self.assertIn(("structure", "company/partners/ZETA/partner.md"), errors)

    def test_name_of_a_company_project_is_held_against_every_other_entity(self):
        clash = "company/projects/ACME"
        for name in ("project.md", "status.md", "catalog.md"):
            self.write(f"{clash}/{name}", STATUS if name == "status.md" else "# x\n")
        self.write("company/_index.md", "# Company projects\n\n| GRANT_2026 |\n| ACME |\n")
        paths = sorted(f["path"] for f in self.lint() if f["check"] == "entity-name")
        self.assertEqual(paths, [clash, "departments/SALES/customers/ACME"])

    def test_empty_company_collection_is_reported_naming_the_declaration(self):
        self.write("company/company.yaml", self.DECLARATION + "  archive-of-deals:\n    shape: folder\n")
        self.write("company/archive-of-deals/_index.md", "# Deals\n")
        empty = [f for f in self.lint() if f["check"] == "empty-scope"]
        self.assertEqual([(f["level"], f["path"]) for f in empty],
                         [("WARN", "company/archive-of-deals")])
        self.assertIn("company/company.yaml", empty[0]["message"])
        self.assertNotIn("box.yaml", empty[0]["message"])

    def test_a_company_without_projects_is_not_reported(self):
        import shutil
        shutil.rmtree(self.root / "company/projects")
        (self.root / "company/_index.md").unlink()
        self.assertEqual([f for f in self.lint() if f["check"] == "empty-scope"], [])

    def test_broken_declaration_is_a_layout_error(self):
        self.write("company/company.yaml", "collections:\n  partners:\n    shape: table\n")
        layout_errors = [f for f in self.lint() if f["check"] == "layout"]
        self.assertEqual([(f["level"], f["path"]) for f in layout_errors], [("ERROR", "company/company.yaml")])

    def test_index_of_the_companys_projects_is_not_an_orphan(self):
        orphans = [f["path"] for f in self.lint() if f["check"] == "orphan"]
        self.assertNotIn("company/_index.md", orphans)
        self.assertNotIn("company/partners/_index.md", orphans)

    def test_company_catalog_does_not_list_what_its_projects_hold(self):
        hits = [f["path"] for f in self.lint()
                if f["check"] == "catalog" and f["path"].startswith("company/")]
        self.assertEqual(hits, [])


class CompanyHoldingsGraphTest(CompanyHoldingsFixture):
    def test_file_in_a_company_project_belongs_to_the_project(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("graph_company_holdings_under_test", GRAPH)
        graph = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = graph
        spec.loader.exec_module(graph)
        cfg = graph.load_config(str(self.root / "tools/context-graph/config.yaml"))
        rules = graph.resolve_rules(cfg, str(self.root))
        self.assertIn("company", graph.node_roots(cfg, rules))
        self.assertEqual(graph.entity_of("company/projects/GRANT_2026/data/notes.md",
                                         rules["entity_scopes"], rules["entities"]),
                         ("GRANT_2026", "company/projects/GRANT_2026"))
        self.assertEqual(graph.entity_of("company/partners/ZETA/status.md",
                                         rules["entity_scopes"], rules["entities"]),
                         ("ZETA", "company/partners/ZETA"))
        self.assertEqual(graph.entity_of("company/data/policy.md", rules["entity_scopes"],
                                         rules["entities"]), ("company", "company"))
        self.assertIn("company/_index.md", rules["scope_indexes"])
        self.assertTrue(graph.exempt(str(self.root), "company/partners/ZETA/partner.md", rules))
        self.assertFalse(graph.exempt(str(self.root), "company/partners/ZETA/other.md", rules))


if __name__ == "__main__":
    unittest.main()
