"""Tests of the script `commit_scope.py`.

Run: tools/py -m unittest tools/commit-scope/tests/test_commit_scope_for_paths.py

Part one works on fictional copies of the foundation's table of commit scopes (FOUNDATION below) and of the two tables
of the company's *Commit Convention* (FIXTURE below): what the script reads from the cells, how rows of one name from
both files make one scope, one path, a set of paths, the sentences the lesson-bank rules rest on, an entity's app, and
the input. Part two
runs the script in a throwaway repository laid out as this one, one test per invariant. Part three reads the real `tools/commit-scopes.md` and `company/data/zakresy-commitow.md`.

The tool calls no outside program, so there is no stand-in.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent                                   # tools/commit-scope
REPO = TOOL.parents[1]

sys.path.insert(0, str(TOOL))
import commit_scope as cs  # noqa: E402
class server:  # noqa: N801 — the git environment the script runs under
    @staticmethod
    def git_env() -> dict:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env["GIT_OPTIONAL_LOCKS"] = "0"
        return env

FIXTURE = """# Fictional rules

```bash
## Commit Convention
| `fake` | — | `fake/` | — |
```

## Commit Convention

The format and the rules of the core.

| Kanoniczny scope | Dział | Folder | Odrzucone warianty z historii |
|---|---|---|---|
| `company` | — | `company/` | — |
| `ALPHA` | — | `context/projects/ALPHA/` | `alpha` |
| `BETA` | — | `context/projects/BETA/` | — |
| `CLIENTX` | — | `context/clients/CLIENTX/` | — |
| `SALES` | dział | `departments/SALES/` | `sales` |
| `ACME` | `SALES` | `departments/SALES/customers/ACME/` | — |

Prose between the tables, naming a `stray/` folder that is no row.

| Scope | Obejmuje |
|---|---|
| `template` | `template/` — the template. A tool moved to `template/tools/` has the scope `template` |
| `tools` | `.githooks/` — hook entries. Rozszerza wiersz `tools` tabeli fundamentu |
| `skills` | `private-skills/`, bump submodułu. Shared skills are committed in their own repository |
| `finances` | `context/finances/`, `context/finances.md` |
| `tech-stack` | `company/tech-stack/` |
| `prospects` | `departments/SALES/prospects/`, `context/prospects/` — files, not entities |
| `slides` | `company/skills/org-deck/slides/` i `company/output/decks/` — decks. **Zakres ma dwa człony, jak przy `outputs`** — `docs(ALPHA,slides): …` |
| `zamkniecie` | commity przebiegu zamknięcia (`tools/tasks/close.py`, ustawienia [`tools/tasks/close.yaml`](../tools/tasks/close.yaml)): archived tasks (zakres `docs(tasks,zamkniecie): …`). **Zakres ma dwa człony** — the files' scope and `zamkniecie`. Te commity pisze skrypt, nie agent |

**Adding an entity, add its row.**

## Next section

| Scope | Obejmuje |
|---|---|
| `other` | `outputs/` and `stray/` |
"""


FOUNDATION = """---
description: Fictional foundation scopes.
---

# Fictional foundation scopes

```text
| `fake2` | `fake2/` |
```

## The table

| Scope | Covers |
|---|---|
| `tools` | `tools/` — scripts |
| `skills` | `skills/` — the foundation's skills. A department's skill takes its scope |
| `tasks` | `context/tasks/` — tasks of no entity. **An entity's task takes its entity's scope**, not `tasks` — a task of the company (`company/tasks/`) takes `company` |
| `context` | whatever else lies in `context/` (`operations/`) |
| `repo` | the configuration: `.gitignore`, `.mcp.json`, CI |
| `outputs` | `outputs/` — analyses. **The scope has two members: the origin and `outputs`** — `docs(SALES,outputs): …` |
| `lessons` | a skill's lesson bank, when a commit changes the bank alone. A **foundation skill** keeps its bank in `lessons/<skill>.yaml` at the root; any other skill (`departments/<DEPT>/skills/<name>/`) keeps its bank in `lessons.yaml` beside its `SKILL.md`. **The scope has two members**. A commit that changes a skill together with its bank takes the skill's scope |
| `apps` | an entity's app. Every entity keeps its apps in `apps/` directly in its own folder: the page and its `README.md`. **The scope has two members** — `docs(<SCOPE>,apps): …` |

## A repository's own scopes

Prose naming `stray/`, which is no row.
"""


def rules(text: str = FIXTURE, foundation: str = FOUNDATION) -> cs.Rules:
    return cs.parse_rules(text, foundation)


def scope_of(path: str, text: str = FIXTURE) -> str | None:
    found = cs.resolve(rules(text), path)
    return found.row.scope if found.row else None


# --- part one: the tables, one path, a set of paths, the input ------------------------------------------------------

class WhatIsReadFromTheTables(unittest.TestCase):
    def test_what_each_system_row_covers(self) -> None:
        covers = {(r.table, r.scope): r.covers for r in rules().rows if r.table != "entity"}
        self.assertEqual(covers, {
            ("foundation", "tools"): ("tools/",), ("foundation", "skills"): ("skills/",),
            ("foundation", "tasks"): ("context/tasks/",),  # not `company/tasks/`, named later as a counter-example
            ("foundation", "context"): ("context/",),      # not `operations/`, in parentheses
            ("foundation", "repo"): (".gitignore", ".mcp.json"),
            ("foundation", "outputs"): ("outputs/",),
            ("foundation", "lessons"): (),                 # its banks come from the sentences, not from paths
            ("foundation", "apps"): (),                    # an entity's apps come from its sentence, not from paths
            ("system", "template"): ("template/",),
            ("system", "tools"): (".githooks/",),          # the company's row adds a path to the foundation's
            ("system", "skills"): ("private-skills/",),
            ("system", "finances"): ("context/finances/", "context/finances.md"),
            ("system", "tech-stack"): ("company/tech-stack/",),
            ("system", "prospects"): ("departments/SALES/prospects/", "context/prospects/"),
            ("system", "slides"): ("company/skills/org-deck/slides/", "company/output/decks/"),
            ("system", "zamkniecie"): (),                  # every path of its cell is in parentheses
        })

    def test_entity_rows_and_where_entities_sit(self) -> None:
        r = rules()
        entities = {row.scope: row.covers for row in r.rows if row.table == "entity"}
        self.assertEqual(entities["ACME"], ("departments/SALES/customers/ACME/",))
        self.assertEqual(len(entities), 6)
        self.assertEqual(set(r.entity_parents),
                         {"context/projects/", "context/clients/", "departments/", "departments/SALES/customers/",
                          "departments/SALES/projects/", "company/projects/"})

    def test_two_members_and_script_only_come_from_the_cells(self) -> None:
        r = rules()
        self.assertEqual({row.scope for row in r.rows if row.two_members}, {"slides", "outputs", "lessons", "apps", "zamkniecie"})
        self.assertEqual({row.scope for row in r.rows if row.script_only}, {"zamkniecie"})
        self.assertEqual((r.bank_row.scope, r.root_bank, r.folder_bank, r.bank_with_skill), ("lessons", True, True, True))
        self.assertEqual(r.foundation, "skills/")         # the row covering the foundation's skills (FOUNDATION_SKILLS)
        self.assertEqual(r.apps_row.scope, "apps")
        self.assertEqual(r.warnings, [])

    def test_a_fenced_heading_and_the_next_section_are_not_read(self) -> None:
        scopes = {row.scope for row in rules().rows}
        self.assertNotIn("fake", scopes)
        self.assertNotIn("fake2", scopes)                 # fenced in the foundation's file
        self.assertNotIn("other", scopes)
        self.assertIsNone(scope_of("stray/x.md"))

    def test_rows_of_one_name_are_one_scope_with_the_markers_of_any(self) -> None:
        text = FIXTURE.replace("| `finances` |", "| `outputs` | `extra-outputs/` — ours |\n| `finances` |")
        r = rules(text)
        self.assertEqual({row.table for row in r.rows if row.scope == "outputs"}, {"foundation", "system"})
        self.assertTrue(all(row.two_members for row in r.rows if row.scope == "outputs"))
        out = cs.plan(r, ["extra-outputs/x.md", "outputs/y.md"])
        self.assertEqual(out["proposal"], "one commit, scope `<origin>,outputs` — choose its first member")
        self.assertEqual(out["commits"][0]["table"], "system, foundation")

    def test_a_shape_it_does_not_read_is_an_error(self) -> None:
        entity_head = "| Kanoniczny scope | Dział | Folder | Odrzucone warianty z historii |"
        broken = {
            "no section": FIXTURE.replace("## Commit Convention\n\nThe", "## Something else\n\nThe"),
            "two sections": FIXTURE + "\n## Commit Convention\n",
            "one table": FIXTURE.split("Prose between")[0],
            "no folder column": FIXTURE.replace(entity_head, "| Kanoniczny scope | Dział | Gdzie | Odrzucone |"),
            "three system columns": FIXTURE.replace("| Scope | Obejmuje |\n|---|---|\n| `template`",
                                                    "| Scope | Obejmuje | X |\n|---|---|---|\n| `template`", 1),
            "a scope not in backticks": FIXTURE.replace("| `BETA` |", "| BETA |"),
            "a folder without its slash": FIXTURE.replace("`context/projects/BETA/`", "`context/projects/BETA`"),
            "a row with a cell too many": FIXTURE.replace("| `BETA` | — |", "| `BETA` | — | — |"),
            "lines of | that are no table": FIXTURE.replace("|---|---|---|---|\n", ""),
        }
        for what, text in broken.items():
            with self.subTest(what=what), self.assertRaises(cs.RulesError):
                cs.parse_rules(text, FOUNDATION)
        foundation_head = "| Scope | Covers |\n|---|---|\n"
        broken_foundation = {
            "two tables": FOUNDATION + "\n| A | B |\n|---|---|\n| `x` | `x/` |\n",
            "three columns": FOUNDATION.replace(foundation_head, "| Scope | Covers | X |\n|---|---|---|\n")
                                       .replace("| `tools` | `tools/` — scripts |", "| `tools` | `tools/` | x |"),
            "a row with a cell too many": FOUNDATION.replace("| `tools` | `tools/` — scripts |", "| `tools` | `tools/` | x |"),
            "a scope not in backticks": FOUNDATION.replace("| `tools` |", "| tools |"),
            "lines of | that are no table": FOUNDATION.replace("|---|---|\n", ""),
        }
        for what, text in broken_foundation.items():
            with self.subTest(what=f"foundation: {what}"), self.assertRaises(cs.RulesError):
                cs.parse_rules(FIXTURE, text)

    def test_a_foundation_file_with_no_table_yet_is_a_warning(self) -> None:
        r = rules(foundation="# Commit scopes of the foundation\n\nNo table yet.\n")
        self.assertEqual(len(r.warnings), 3, r.warnings)   # the table, and the lesson-bank and apps sentences with it
        self.assertIn("holds no table of the foundation's system scopes", r.warnings[0])
        self.assertEqual(cs.plan(r, ["template/x.md"])["proposal"], "one commit, scope `template`")
        self.assertIn("ask", cs.plan(r, ["tools/x.py"])["proposal"])


class OnePath(unittest.TestCase):
    def test_the_longest_prefix_wins(self) -> None:
        cases = {
            "context/projects/ALPHA/status.md": "ALPHA",
            "context/projects/ALPHA/tasks/x.md": "ALPHA",              # an entity's task: its entity, not `tasks`
            "departments/SALES/customers/ACME/status.md": "ACME",      # the narrower row inside the department
            "departments/SALES/customers/_index.md": "SALES",
            "departments/SALES/prospects/x.md": "prospects",
            "departments/SALES/tools/mail/inbox.py": "SALES",
            "context/tasks/x.md": "tasks",
            "company/tasks/x.md": "company",
            "company/tech-stack/tools/x.md": "tech-stack",
            "company/data/x.md": "company",
            "company/skills/org-deck/slides/workspace/a.html": "slides",
            "company/skills/org-deck/SKILL.md": "company",
            "template/tools/x.py": "template",
            "skills/sa-x/lessons.yaml": "skills",            # a foundation skill's own file, not a bank: its bank is lessons/
            "company/skills/org-x/lessons.yaml": "lessons",          # any other skill's bank lies beside its SKILL.md
            "context/finances.md": "finances",
            "context/finances.md.bak": "context",                     # a file row matches that file alone
            "context/operations/x.md": "context",
            "context/projects/_index.md": "context",
            "operations/x.md": None,                                  # `operations/` was only an example
            ".gitignore": "repo",
            ".githooks/pre-commit": "tools",                          # the company's row of a foundation scope
            "tools/x.py": "tools",
            "private-skills": "skills",                               # the submodule's own path
            "outputs/business/x.md": "outputs",
            "lessons/sa-x.yaml": "lessons",
            "departments/SALES/skills/sales-x/lessons.yaml": "lessons",
            "AGENTS.md": None,
            "events/2026/x.jsonl": None,
        }
        r = rules()
        for path, scope in cases.items():
            with self.subTest(path=path):
                found = cs.resolve(r, path)
                self.assertEqual(found.row.scope if found.row else None, scope, found.reason)

    def test_an_entity_folder_without_its_row_is_asked_about(self) -> None:
        r = rules()
        for path, folder in (("context/projects/GAMMA/status.md", "context/projects/GAMMA/"),
                             ("departments/SALES/customers/NEWCO/x.md", "departments/SALES/customers/NEWCO/"),
                             ("departments/HR/tasks/x.md", "departments/HR/"),
                             ("context/clients/OTHER/data/x.md", "context/clients/OTHER/")):
            with self.subTest(path=path):
                found = cs.resolve(r, path)
                self.assertIsNone(found.row)
                self.assertIn(f"`{folder}` sits where the table's entities sit", found.reason)
                self.assertIn("ask", found.reason)

    def test_two_rows_covering_it_equally_are_asked_about(self) -> None:
        # a company row giving a foundation row's path another scope
        text = FIXTURE.replace("| `finances` |", "| `scripts` | `tools/` |\n| `finances` |")
        found = cs.resolve(rules(text), "tools/x.py")
        self.assertIsNone(found.row)
        self.assertIn("two rows cover it equally (`tools`, `scripts`)", found.reason)
        # a company row repeating a foundation row's path under the same scope is no conflict
        text = FIXTURE.replace("| `finances` |", "| `tools` | `tools/` — again |\n| `finances` |")
        self.assertEqual(scope_of("tools/x.py", text), "tools")


class TheCompanysProjectsAndCollections(unittest.TestCase):
    """The company holds projects and collection entities like a department (D9310): a row each, the folder name its scope."""

    TEXT = FIXTURE.replace("| `ACME` | `SALES` | `departments/SALES/customers/ACME/` | — |\n",
                           "| `ACME` | `SALES` | `departments/SALES/customers/ACME/` | — |\n"
                           "| `GAMMA` | — | `company/projects/GAMMA/` | — |\n"
                           "| `PARTNERX` | — | `company/partners/PARTNERX/` | — |\n")

    def test_a_row_gives_the_entity_its_folder_name_and_leaves_the_rest_of_the_company(self) -> None:
        r = rules(self.TEXT)
        cases = {
            "company/projects/GAMMA/status.md": "GAMMA",
            "company/projects/GAMMA/tasks/x.md": "GAMMA",        # a task: its entity, not `company`
            "company/partners/PARTNERX/data/x.md": "PARTNERX",
            "company/_index.md": "company",                      # the company's index of its projects is the company's own
            "company/data/x.md": "company",
            "company/tasks/x.md": "company",
            "company/tech-stack/tools/x.md": "tech-stack",       # the narrower row of the company still wins
        }
        for path, scope in cases.items():
            with self.subTest(path=path):
                found = cs.resolve(r, path)
                self.assertEqual(found.row.scope if found.row else None, scope, found.reason)

    def test_the_apps_of_a_company_project_name_it_as_the_first_member(self) -> None:
        found = cs.resolve(rules(self.TEXT), "company/projects/GAMMA/apps/a/index.html")
        self.assertEqual(found.row.scope, "apps")
        self.assertEqual(found.origin.scope, "GAMMA")

    def test_another_project_without_its_row_is_asked_about_once_one_has_a_row(self) -> None:
        r = rules(self.TEXT)
        self.assertIn("company/projects/", r.entity_parents)
        self.assertIn("company/partners/", r.entity_parents)
        for path, folder in (("company/projects/DELTA/status.md", "company/projects/DELTA/"),
                             ("company/partners/OTHER/data/x.md", "company/partners/OTHER/")):
            with self.subTest(path=path):
                found = cs.resolve(r, path)
                self.assertIsNone(found.row)
                self.assertIn(f"`{folder}` sits where the table's entities sit", found.reason)

    def test_the_first_project_is_asked_about_until_its_row_is_written(self) -> None:
        found = cs.resolve(rules(), "company/projects/GAMMA/status.md")
        self.assertIsNone(found.row)
        self.assertIn("`company/projects/GAMMA/` sits where the table's entities sit", found.reason)
        self.assertEqual(scope_of("company/projects/GAMMA/status.md", self.TEXT), "GAMMA")
        self.assertEqual(scope_of("company/data/x.md"), "company")



class TheSetOfPaths(unittest.TestCase):
    def plan(self, *paths: str, text: str = FIXTURE) -> dict:
        return cs.plan(rules(text), list(paths))

    def test_one_scope_is_proposed(self) -> None:
        out = self.plan("context/projects/ALPHA/status.md", "context/projects/ALPHA/tasks/x.md")
        self.assertEqual(out["proposal"], "one commit, scope `ALPHA`")
        self.assertEqual(out["commits"], [{"scope": "ALPHA", "write": "ALPHA", "table": "entity",
                                           "covers": ["context/projects/ALPHA/"], "notes": [],
                                           "paths": ["context/projects/ALPHA/status.md",
                                                     "context/projects/ALPHA/tasks/x.md"]}])
        self.assertEqual((out["no_scope"], out["warnings"]), ([], []))
        self.assertEqual(out["source"], "tools/commit-scopes.md: 8 foundation rows; "
                                        "company/data/zakresy-commitow.md → Commit Convention: 6 entity rows, 8 system rows")

    def test_several_scopes_are_one_commit_each(self) -> None:
        out = self.plan("context/projects/ALPHA/x.md", "template/tools/x.py", "context/projects/ALPHA/y.md")
        self.assertEqual(out["proposal"], "2 commits, one per scope: `ALPHA`, `template`")
        self.assertEqual([g["paths"] for g in out["commits"]],
                         [["context/projects/ALPHA/x.md", "context/projects/ALPHA/y.md"], ["template/tools/x.py"]])

    def test_two_members_leave_the_first_to_the_author(self) -> None:
        out = self.plan("outputs/business/x.md")
        self.assertEqual(out["proposal"], "one commit, scope `<origin>,outputs` — choose its first member")
        self.assertEqual(out["commits"][0]["write"], "<origin>,outputs")
        self.assertIn("the author chooses it", out["commits"][0]["notes"][0])

    def test_a_path_without_a_scope_makes_the_proposal_ask(self) -> None:
        out = self.plan("AGENTS.md", "template/x.py")
        self.assertTrue(out["proposal"].startswith("ask — 1 of 2 path(s) have no scope"), out["proposal"])
        self.assertIn("the rest: `template`", out["proposal"])
        self.assertEqual(out["no_scope"][0]["path"], "AGENTS.md")

    def test_a_scope_only_a_script_writes_is_never_proposed(self) -> None:
        text = FIXTURE.replace("| `zamkniecie` | commity", "| `zamkniecie` | `closing/` — commity")
        out = self.plan("closing/x.md", text=text)
        self.assertEqual(out["commits"][0]["write"], None)
        self.assertIn("never by an agent", out["commits"][0]["notes"][0])
        self.assertTrue(out["proposal"].startswith("ask — 1 of 1"), out["proposal"])

    def test_a_lesson_bank_alone_takes_lessons(self) -> None:
        out = self.plan("departments/SALES/skills/sales-x/lessons.yaml", "lessons/sa-x.yaml")
        self.assertEqual(out["proposal"], "one commit, scope `<origin>,lessons` — choose its first member")

    def test_a_lesson_bank_goes_with_its_skill(self) -> None:
        out = self.plan("departments/SALES/skills/sales-x/lessons.yaml", "departments/SALES/skills/sales-x/SKILL.md")
        self.assertEqual(out["proposal"], "one commit, scope `SALES`")
        self.assertIn("goes with its skill `departments/SALES/skills/sales-x/`", out["commits"][0]["notes"][0])
        out = self.plan("lessons/sa-x.yaml", "skills/sa-x/SKILL.md")
        self.assertEqual(out["proposal"], "one commit, scope `skills`")

    def test_a_lesson_bank_with_another_skills_files_is_split(self) -> None:
        out = self.plan("departments/SALES/skills/sales-x/lessons.yaml", "departments/SALES/skills/sales-y/SKILL.md")
        self.assertEqual(out["proposal"], "2 commits, one per scope: `<origin>,lessons`, `SALES`")


class TheSentencesTheBankRulesRestOn(unittest.TestCase):
    def test_a_sentence_gone_is_a_warning_and_its_rule_is_not_applied(self) -> None:
        for anchor, paths, proposal in (
                (cs.ANCHOR_ROOT_BANK, ["lessons/sa-x.yaml"], "ask — 1 of 1"),
                (cs.ANCHOR_FOLDER_BANK, ["departments/SALES/skills/sales-x/lessons.yaml"], "one commit, scope `SALES`"),
                (cs.ANCHOR_BANK_WITH_SKILL, ["lessons/sa-x.yaml", "skills/sa-x/SKILL.md"], "2 commits")):
            with self.subTest(anchor=anchor):
                self.assertIn(anchor, FOUNDATION)
                out = cs.plan(cs.parse_rules(FIXTURE, FOUNDATION.replace(anchor, "something else")), paths)
                self.assertEqual(len(out["warnings"]), 1, out["warnings"])
                self.assertIn(repr(anchor), out["warnings"][0])
                self.assertTrue(out["proposal"].startswith(proposal), out["proposal"])

    def test_no_bank_sentence_at_all(self) -> None:
        text = FOUNDATION.replace(cs.ANCHOR_ROOT_BANK, "x").replace(cs.ANCHOR_FOLDER_BANK, "y")
        out = cs.plan(cs.parse_rules(FIXTURE, text), ["company/skills/org-x/lessons.yaml"])
        self.assertIn("no cell of a system table says any more where a skill's lesson bank lies", out["warnings"][0])
        self.assertEqual(out["proposal"], "one commit, scope `company`")


class AnEntitysApp(unittest.TestCase):
    def plan(self, *paths: str, text: str = FIXTURE, foundation: str = FOUNDATION) -> dict:
        return cs.plan(cs.parse_rules(text, foundation), list(paths))

    def test_an_app_takes_apps_with_its_entity_as_the_first_member(self) -> None:
        cases = {
            "departments/SALES/apps/map/index.html": ("SALES", "departments/SALES/"),             # a department
            "departments/SALES/apps": ("SALES", "departments/SALES/"),                            # the folder itself
            "context/projects/ALPHA/apps/plan/README.md": ("ALPHA", "context/projects/ALPHA/"),   # a project
            "departments/SALES/customers/ACME/apps/a.html": ("ACME", "departments/SALES/customers/ACME/"),  # a collection entity
            "company/apps/x/index.html": ("company", "company/"),                                 # the company
        }
        for path, (entity, folder) in cases.items():
            with self.subTest(path=path):
                out = self.plan(path)
                self.assertEqual(out["proposal"], f"one commit, scope `{entity},apps`")   # no first member to choose
                group = out["commits"][0]
                self.assertEqual((group["scope"], group["write"], group["table"]), ("apps", f"{entity},apps", "foundation"))
                self.assertEqual(group["covers"], [f"an app of the entity `{entity}`, {folder}apps/"])
                self.assertIn(f"`{entity}` (`{folder}`), read from its row", group["notes"][0])

    def test_the_word_apps_elsewhere_is_no_app(self) -> None:
        r = rules()
        cases = {
            "departments/SALES/data/apps/x.md": "SALES",          # an `apps/` folder deeper inside an entity
            "departments/SALES/apps.md": "SALES",                 # a file of that name
            "departments/SALES/appsx/y.md": "SALES",
            "departments/SALES/customers/ACME/data/my-apps.md": "ACME",
            "tools/apps/x.py": "tools",                           # in the folder of no entity
            "outputs/apps/x.md": "outputs",
            "apps/x/index.html": None,                            # the root is no entity
            "context/projects/apps/x.md": None,                   # a folder where entities sit, with no row
        }
        for path, scope in cases.items():
            with self.subTest(path=path):
                found = cs.resolve(r, path)
                self.assertEqual(found.row.scope if found.row else None, scope, found.reason)
                self.assertIsNone(found.origin)

    def test_an_app_of_an_entity_without_its_row_is_asked_about(self) -> None:
        found = cs.resolve(rules(), "departments/SALES/customers/NEWCO/apps/a.html")
        self.assertIsNone(found.row)
        self.assertIn("`departments/SALES/customers/NEWCO/` sits where the table's entities sit", found.reason)

    def test_apps_of_two_entities_are_two_commits(self) -> None:
        out = self.plan("departments/SALES/apps/a/index.html", "departments/SALES/customers/ACME/apps/b/index.html",
                        "departments/SALES/apps/a/README.md", "departments/SALES/status.md")
        self.assertEqual(out["proposal"], "3 commits, one per scope: `SALES,apps`, `ACME,apps`, `SALES`")
        self.assertEqual([g["paths"] for g in out["commits"]],
                         [["departments/SALES/apps/a/index.html", "departments/SALES/apps/a/README.md"],
                          ["departments/SALES/customers/ACME/apps/b/index.html"], ["departments/SALES/status.md"]])

    def test_a_narrower_row_wins_and_an_equal_one_of_another_scope_is_asked_about(self) -> None:
        text = FIXTURE.replace("| `finances` |", "| `maps` | `departments/SALES/apps/map/` — a map |\n| `finances` |")
        self.assertEqual(scope_of("departments/SALES/apps/map/index.html", text), "maps")
        self.assertEqual(scope_of("departments/SALES/apps/other/index.html", text), "apps")
        text = FIXTURE.replace("| `finances` |", "| `pages` | `departments/SALES/apps/` — pages |\n| `finances` |")
        found = cs.resolve(rules(text), "departments/SALES/apps/x.html")
        self.assertIsNone(found.row)
        self.assertIn("two rows cover it equally (`apps`, `pages`)", found.reason)
        # a company row of the scope's own name naming the folder is no conflict; the entity still gives the first member
        text = FIXTURE.replace("| `finances` |", "| `apps` | `departments/SALES/apps/` — ours |\n| `finances` |")
        self.assertEqual(self.plan("departments/SALES/apps/x.html", text=text)["proposal"], "one commit, scope `SALES,apps`")

    def test_the_sentence_gone_is_a_warning_and_an_app_takes_its_folder(self) -> None:
        self.assertIn(cs.ANCHOR_APPS, FOUNDATION)
        out = self.plan("departments/SALES/apps/a/index.html", foundation=FOUNDATION.replace(cs.ANCHOR_APPS, "something else"))
        self.assertEqual(len(out["warnings"]), 1, out["warnings"])
        self.assertIn(repr(cs.ANCHOR_APPS), out["warnings"][0])
        self.assertEqual(out["proposal"], "one commit, scope `SALES`")


class TheInput(unittest.TestCase):
    def test_separators_and_normalising(self) -> None:
        self.assertEqual(cs.read_paths([], "a/b  c\td"), ["a/b", "c", "d"])
        self.assertEqual(cs.read_paths([], "a/with space.md\nb/c.md\n\n"), ["a/with space.md", "b/c.md"])
        self.assertEqual(cs.read_paths([], "one path with spaces.md\n"), ["one path with spaces.md"])
        self.assertEqual(cs.read_paths(["./a//b/", "a\\b"], "a/b"), ["a/b"])
        self.assertEqual(cs.read_paths(["x/y z.md"], None), ["x/y z.md"])

    def test_a_path_that_is_not_a_plain_relative_one_is_refused(self) -> None:
        for raw in ("/etc/passwd", "~/x", "C:\\x", "c:", "a/../b", "..", "./", "a\x1bb", '"a\\303b"',
                    "x" * (cs.MAX_PATH + 1)):
            with self.subTest(raw=raw[:20]), self.assertRaises(cs.InputError):
                cs.read_paths([raw], None)

    def test_bounds(self) -> None:
        with self.assertRaises(cs.InputError):
            cs.read_paths([], "a " * (cs.MAX_PATHS + 1))
        with self.assertRaises(cs.InputError):
            cs.read_paths([], "a" * (cs.MAX_TEXT + 1))
        with self.assertRaises(cs.InputError):
            cs.read_paths([], " \n ")
        self.assertEqual(len(cs.read_paths([], " ".join(f"p{i}" for i in range(cs.MAX_PATHS)))), cs.MAX_PATHS)


# --- part two: the script as the server runs it ---------------------------------------------------------------------

class Repository(unittest.TestCase):
    """A throwaway repository: the tool's folder, a fictional `company/data/zakresy-commitow.md` and foundation's table, committed."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve() / "repo"
        shutil.copytree(TOOL, self.root / "tools/commit-scope", ignore=shutil.ignore_patterns("__pycache__", "tests"))
        (self.root / "company/data").mkdir(parents=True)
        (self.root / "company/data/zakresy-commitow.md").write_text(FIXTURE, encoding="utf-8")
        (self.root / "template/tools").mkdir(parents=True)
        (self.root / "tools/commit-scopes.md").write_text(FOUNDATION, encoding="utf-8")
        (self.root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        self.extra_setup()
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["config", "commit.gpgsign", "false"], ["config", "core.hooksPath", ".no-hooks"],
                     ["add", "-A"], ["commit", "-q", "-m", "fixture"]):
            subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, env=server.git_env())
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}

    def extra_setup(self) -> None:
        pass

    def tool(self, *words: str, probe: bool = False) -> subprocess.CompletedProcess:
        """The script as the server starts it; with `probe`, under PROBE, which lists the files it opened."""
        argv = [sys.executable, "-E", "-s", "-B", "-X", "utf8", *(("-c", PROBE) if probe else ()),
                str(self.root / "tools/commit-scope/commit_scope.py"), *words]
        return subprocess.run(argv, cwd=self.root, env=self.env, capture_output=True, text=True, encoding="utf-8",
                              stdin=subprocess.DEVNULL, timeout=60)


PROBE = r"""
import runpy, sys
opened = []
sys.addaudithook(lambda event, args: opened.append(str(args[0])) if event == "open" else None)
script = sys.argv[1]
sys.argv = sys.argv[1:]
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit:
    pass
sys.stderr.write("\nOPENED " + repr(sorted({p for p in opened if not p.endswith((".py", ".pyc"))})))
"""


class Script(Repository):
    def test_result_shape(self) -> None:
        out = self.tool("--paths=context/projects/ALPHA/x.md departments/SALES/customers/ACME/y.md")
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual(list(data), ["proposal", "commits", "no_scope", "warnings", "source"])
        self.assertEqual(list(data["commits"][0]), ["scope", "write", "table", "covers", "notes", "paths"])
        self.assertEqual(data["proposal"], "2 commits, one per scope: `ALPHA`, `ACME`")

    def test_paths_as_arguments_by_hand(self) -> None:
        out = self.tool("context/projects/ALPHA/a b.md", "context/projects/ALPHA/c.md")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["commits"][0]["paths"],
                         ["context/projects/ALPHA/a b.md", "context/projects/ALPHA/c.md"])

    def test_the_text_is_one_value_never_a_command_or_an_option(self) -> None:
        out = self.tool("--paths=; rm -rf $(touch pwned) `touch pwned2` --help")
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual([n["path"] for n in data["no_scope"]],
                         [";", "rm", "-rf", "$(touch", "pwned)", "`touch", "pwned2`", "--help"])
        self.assertFalse((self.root / "pwned").exists() or (self.root / "pwned2").exists())

    def test_a_refused_path_refuses_the_whole_call(self) -> None:
        for value in ("context/projects/ALPHA/x.md ../../etc/passwd", "/etc/passwd", "a\nb\x07c", ""):
            with self.subTest(value=value):
                out = self.tool(f"--paths={value}")
                self.assertEqual(out.returncode, 1, out.stdout)
                self.assertEqual(out.stdout, "")
                self.assertTrue(out.stderr.startswith("commit_scope: "), out.stderr)

    def test_the_paths_are_never_opened_only_the_two_rules_files_are_read(self) -> None:
        (self.root / "context/projects/ALPHA").mkdir(parents=True)
        (self.root / "context/projects/ALPHA/real.md").write_text("x", encoding="utf-8")
        out = self.tool("context/projects/ALPHA/real.md", "context/projects/ALPHA/missing.md", probe=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        opened = out.stderr.rsplit("OPENED ", 1)[1]
        self.assertEqual(ast.literal_eval(opened), [str(self.root / "company/data/zakresy-commitow.md"),
                                                    str(self.root / "tools/commit-scopes.md")])
        self.assertEqual(json.loads(out.stdout)["proposal"], "one commit, scope `ALPHA`")

    def test_it_writes_nothing(self) -> None:
        self.tool("--paths=context/projects/ALPHA/x.md outputs/y.md AGENTS.md")
        self.tool("--paths=../x")
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=self.root,
                                capture_output=True, text=True, encoding="utf-8", env=server.git_env()).stdout
        self.assertEqual(status, "")

    def test_rules_it_cannot_read_are_an_error_never_half_an_answer(self) -> None:
        (self.root / "company/data/zakresy-commitow.md").write_text(FIXTURE.split("Prose between")[0], encoding="utf-8")
        out = self.tool("--paths=context/projects/ALPHA/x.md")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(out.stdout, "")
        self.assertIn("holds 1 tables; this tool reads two", out.stderr)
        (self.root / "company/data/zakresy-commitow.md").unlink()
        out = self.tool("--paths=context/projects/ALPHA/x.md")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("cannot read company/data/zakresy-commitow.md", out.stderr)
        (self.root / "company/data/zakresy-commitow.md").write_text(FIXTURE, encoding="utf-8")
        foundation = self.root / "tools/commit-scopes.md"
        foundation.write_text(FOUNDATION + "\n| A | B |\n|---|---|\n| `x` | `x/` |\n", encoding="utf-8")
        out = self.tool("--paths=context/projects/ALPHA/x.md")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("holds 2 tables; this tool reads one", out.stderr)
        foundation.unlink()
        out = self.tool("--paths=context/projects/ALPHA/x.md")
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("cannot read tools/commit-scopes.md", out.stderr)

    def test_only_standard_library_imports(self) -> None:
        tree = ast.parse((TOOL / "commit_scope.py").read_text(encoding="utf-8"))
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "a relative import")
                modules.add(node.module.split(".")[0])
        self.assertEqual(modules, {"__future__", "argparse", "json", "re", "sys", "dataclasses", "pathlib"})
        self.assertTrue(modules <= set(sys.stdlib_module_names) | {"__future__"})


# --- part three: the real rules -------------------------------------------------------------------------------------

class TheRealRules(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = cs.parse_rules((REPO / cs.RULES_REL).read_text(encoding="utf-8"),
                                    (REPO / cs.FOUNDATION_REL).read_text(encoding="utf-8"))

    def entity_under(self, parent: str) -> str:
        """The scope of the first entity row whose folder lies directly under `parent`, read from the real table — so
        the test names no client of ours: the release export refuses a line that does."""
        depth = parent.count("/") + 1
        for row in self.rules.rows:
            if row.table == "entity" and any(c.startswith(parent) and c.count("/") == depth for c in row.covers):
                return row.scope
        self.skipTest(f"no entity row under {parent} in the real table")

    def test_known_paths(self) -> None:
        customer = self.entity_under("departments/SPRZEDAZ/customers/")
        client = self.entity_under("departments/EXAMPLE_DEPARTMENT/clients/")
        cases = {
            "departments/EXAMPLE_DEPARTMENT/tasks/x.md": "EXAMPLE_DEPARTMENT",
            f"departments/SPRZEDAZ/customers/{customer}/status.md": customer,
            "departments/SPRZEDAZ/prospects/x.md": "prospects",
            "departments/EXAMPLE_DEPARTMENT/.template/tools/x.py": "EXAMPLE_DEPARTMENT",   # the template lies in the department
            "openspec/x.md": "openspec",
            "company/tasks/x.md": "company",
            "company/tech-stack/tools/x.md": "tech-stack",
            "registry/task-index.md": "tasks",
            "outputs/business/x.md": "outputs",
            "lessons/sa-tasks.yaml": "lessons",
            "company/skills/org-budget/lessons.yaml": "lessons",
            # rows of the foundation's table and the company's rows that add our paths to them
            "tools/x.py": "tools",
            ".githooks/pre-commit": "tools",
            "skills/x/SKILL.md": "skills",
            "private-skills": "skills",
            "registry/ewaluacja/x.md": "registry",
            ".claude/settings.json": "repo",
            "AGENTS.md": "repo",
            ".gitmodules": "repo",
            ".agents/rules/x.md": "repo",
            # the company's own system scopes, the five the template does not ship yet among them
            "rules.yaml": "fundament",
            "events/2026/10/x.jsonl": "events",
            "sessions/2026/10/x.md": "sessions",
            # an entity's app takes `apps` over the entity it lies in (the foundation's row; D517)
            "departments/EXAMPLE_DEPARTMENT/apps/plan-budowy/index.html": "apps",
            "company/apps/x/README.md": "apps",
            "departments/PRODUCT_AI/apps/x/index.html": "apps",
            f"departments/EXAMPLE_DEPARTMENT/clients/{client}/apps/a.html": "apps",
            "departments/PRODUCT_AI/projects/AI_ACT_COMPLIANCE/apps/x/index.html": "apps",
            "departments/PRODUCT_AI/data/apps/x.md": "PRODUCT_AI",
        }
        for path, scope in cases.items():
            with self.subTest(path=path):
                found = cs.resolve(self.rules, path)
                self.assertEqual(found.row.scope if found.row else None, scope, found.reason)

    def test_what_an_update_writes_has_a_scope_from_the_foundations_table_alone(self) -> None:
        # A repository made from the template whose own tables hold only the company: the paths an update of the
        # template writes at the root, and the state of runs, take a scope with no row of its own (the clean
        # station's trial of 23.10.2026 found all five asked about).
        own = ("## Commit Convention\n\n| Scope | Department | Folder | Variants |\n|---|---|---|---|\n"
               "| `company` | — | `company/` | — |\n\n| Scope | Covers |\n|---|---|\n")
        rules = cs.parse_rules(own, (REPO / cs.FOUNDATION_REL).read_text(encoding="utf-8"))
        cases = {"state/sa-onboarding/jan/2026-10-23.yaml": "state", ".foundation/manifest.yaml": "fundament",
                 "placement.yaml": "fundament", "rules.yaml": "fundament",
                 "company/rules.yaml": "company", "tools/state/patch.py": "tools"}
        for path, scope in cases.items():
            with self.subTest(path=path):
                found = cs.resolve(rules, path)
                self.assertEqual(found.row.scope if found.row else None, scope, found.reason)

    @unittest.skip("(b) oczekuje zakresów z naszej tabeli Firmy (slides, zamkniecie); wersja publiczna ma tabelę startową")
    def test_what_is_read_from_the_cells(self) -> None:
        self.assertEqual(self.rules.warnings, [])
        self.assertEqual({r.scope for r in self.rules.rows if r.two_members}, {"outputs", "lessons", "slides", "apps", "zamkniecie"})
        self.assertEqual({r.scope for r in self.rules.rows if r.script_only}, {"zamkniecie"})
        self.assertEqual({r.scope for r in self.rules.rows if r.table == "foundation"},
                         {"tools", "skills", "tasks", "registry", "repo", "fundament", "agents", "state", "outputs", "lessons",
                          "apps"})
        self.assertEqual(self.rules.bank_row.table, "foundation")
        self.assertEqual(self.rules.apps_row.table, "foundation")
        self.assertEqual(cs.plan(self.rules, ["no-row-here/x.json"])["no_scope"][0]["path"], "no-row-here/x.json")

    def test_an_app_names_its_entity(self) -> None:
        client = self.entity_under("departments/EXAMPLE_DEPARTMENT/clients/")
        cases = {
            "departments/PRODUCT_AI/apps/x/index.html": "PRODUCT_AI,apps",
            f"departments/EXAMPLE_DEPARTMENT/clients/{client}/apps/a.html": f"{client},apps",
            "departments/PRODUCT_AI/projects/AI_ACT_COMPLIANCE/apps/x/index.html": "AI_ACT_COMPLIANCE,apps",
            "departments/SPRZEDAZ/apps/sales-map/index.html": "SPRZEDAZ,apps",
            "company/apps/x/README.md": "company,apps",
        }
        for path, write in cases.items():
            with self.subTest(path=path):
                self.assertEqual(cs.plan(self.rules, [path])["proposal"], f"one commit, scope `{write}`")




if __name__ == "__main__":
    unittest.main()
