---
description: The department skeleton and the script that creates a department from it — command, files, placeholders, refusals, check, tests. Open before changing the skeleton or when the script refuses.
updated: 2026-12-07
review: at every change of the `box.yaml` keys in the department contract (`departments/_template.md`) and at a new skeleton file
---

# tools/box-skeleton — the department skeleton and creating a department

## What for

A new department (a box) is a dozen files the foundation's tools read: the marker, the rules file with its import, the card, the board, the catalog, the placement table, the rule store, the onboarding blocks — and a row in the department index. By hand one of them is always missing, and nothing says so until the first run that needs it. This folder keeps the **skeleton** — the tree of a new department's files with placeholders — and the **script** that lays it down deterministically from parameters. When to use it, what to ask the person and what to do after: the skill [`sa-new-department`](../../skills/sa-new-department/SKILL.md); this file describes the machinery.

The department contract (standard paths and `box.yaml` keys) is [`departments/_template.md`](../../departments/_template.md). The skeleton does not repeat it: its `box.yaml` points at the key table and leaves the sections whose default has a home of its own commented out.

## Command

```bash
tools/py tools/box-skeleton/create.py --name <DEPARTMENT> --prefix <prefix> --goal "<one sentence>" \
  [--process <id> ...] [--owner-role "<role>"] \
  [--department-root <path>] [--date YYYY-MM-DD] [--root <repository>] [--schema <task contract>] [--dry-run]
tools/py tools/box-skeleton/create.py --check --name <DEPARTMENT>
```

| Parameter | Meaning |
|---|---|
| `--name` | the department's folder name, upper case (digits and `_` too), words may be joined by one hyphen — `SALES-ACME` — also its commit scope, so unique in the repository |
| `--prefix` | the start of every skill name of the department, kebab-case |
| `--goal` | one sentence: what the department is for — goes into the card, the rules file and the index row |
| `--process` | a process of the department, kebab-case; repeatable. Goes into `processes` of `box.yaml` |
| `--owner-role` | the role from the people registry that covers the department's rules (`covering_role`); without it `unsettled` |
| `--department-root` | the department root, when the task contract declares more than one |

Where departments lie comes from the entity layout (`tools/tasks/layout.py` over the task contract), never from a hard-coded `departments/`. Output: every path written on its own line (a folder ends in `/`, the index last) and exit 0. With `--dry-run` the same paths and the index diff on stderr, nothing written. A refusal: exit 1 and every reason on its own line on stderr, nothing written.

`--check` reads a department made from the skeleton — prefix and processes from its `box.yaml` — and says whether every file the skeleton gives is there, with no placeholder left, with the rule store's `home` equal to the name and with a row in the department index (exit 0 or 1, one line per gap). Content the person added later is not compared.

## Refusals

Every reason at once, before anything is created: the folder exists (a department is created once; the script fills in and overwrites nothing); the name is taken as a commit scope (another entity carries it, compared without case, or the scope table has it for another folder); the prefix is taken (another department's, the foundation's `sa`, the company's); the input has the wrong shape (a name not in upper case, a prefix or process not kebab-case, an empty goal, a bad date, a value YAML reads as something other than text); the index has no four-column table or already names the department; `template drift` or `template gap` (a placeholder or block the script does not know, an unclosed block, a YAML file that does not read once filled, no `box.yaml`) — an error of the skeleton to report, not to work around.

## The skeleton's files

`skeleton/` is copied **whole**: a file another change adds there reaches every new department with no change to the script. Paths relative to the department folder:

| File | At the start |
|---|---|
| `box.yaml.tmpl` | `name`, `prefix`, `processes` (when given), `ledger` with empty lists; the other keys commented out with a pointer to the key contract |
| `AGENTS.md.tmpl`, `CLAUDE.md.tmpl` | the department's rules file (where rules and knowledge lie, paths at first need, the commit scope) and its `@AGENTS.md` import |
| `department.md.tmpl` | the card: the goal from the parameter, empty "Scope and limits", the covering role, the processes, decisions |
| `status.md.tmpl`, `catalog.md.tmpl` | an empty board with the `AUTO` markers, the catalog of the department's files with `AUTO-CATALOG` markers for `data/` |
| `placement.yaml.tmpl`, `rules.yaml.tmpl` | `kinds: []`, `unresolved: []`; `rules: []` with the covering role |
| `onboarding/*.yaml`, [`extensions/sa-onboarding.md`](skeleton/extensions/sa-onboarding.md) | the department's onboarding blocks and their questions |

The script also makes the `onboarding/` folder, which the foundation's tools look for by path. What the skeleton deliberately does not lay down — `status_archive.md`, a projects `_index.md`, `decisions/`, skills, tools, collections — is made at first need.

## Placeholders and conditional blocks

`{{NAME}}`, `{{PREFIX}}`, `{{GOAL}}`, `{{DATE}}` (today by default), `{{OWNER_ROLE}}` (`--owner-role` or `unsettled`), `{{DEPT_PATH}}` and `{{ROOT_REL}}` (the department's path from the root and the way back to the root, for paths in registers and links to root files), and the optional `{{PROCESSES}}` and `{{PROCESSES_TEXT}}`. Lines between `{{#KEY}}` and `{{/KEY}}` stay only when the key has a value, lines between `{{^KEY}}` and `{{/KEY}}` only when it has none; a block marker stands alone on its line. A file whose path carries an optional key with no value is not created. A key outside this list, a key with no value outside its block, an unclosed block — `template drift`.

## Why `.tmpl`

The skeleton lies in `tools/`, and the repository's tools read files by name and extension: a `rules.yaml` with `home: {{NAME}}` would be a rule store outside its home, `AGENTS.md` and `CLAUDE.md` would be rules files, and a link to `{{ROOT_REL}}/AGENTS.md` a dead link. The `.tmpl` extension (the script drops it) takes the template out of all of them at once with no exception in the linter's configuration. A new skeleton file a tool could take for a live one gets `.tmpl`.

## Tests

```bash
tools/py -m unittest tools/box-skeleton/tests/test_create.py
```

A small copy of a repository in a temporary folder with the whole skeleton of this folder: creating with and without processes, `--dry-run`, every refusal, `template drift`, an unclosed block, `--check` — and on the created department the entity layout, the task generator, the rule store validator, the placement table, the events ledger's department section, the section standard and the linter.

## What the script does not do

It writes no commit-scope row (the scope table is the repository's, and the core says to add it in the same commit as the department), commits nothing, runs no generators or skill links, changes no company files and makes no collections — those are the steps of the skill [`sa-new-department`](../../skills/sa-new-department/SKILL.md).
