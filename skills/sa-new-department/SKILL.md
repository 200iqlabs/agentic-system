---
name: sa-new-department
description: "Opens a new department (a box) from the foundation's skeleton in one step: marker, rules file, card, board, registers, index row; then the scope row, checks, commit, onboarding. Use for \"new department\", \"new box\". NOT for a project."
metadata:
  contract: "1"
  area: entities
  gates: "write-to-our-repository"
---

# /sa-new-department — open a department from the box skeleton

A department is a folder under a department root carrying the marker `box.yaml`, with its own board, rules file, registers and projects (`AGENTS.md` → **Entity Context Management**; the contract of its paths and keys: `departments/_template.md`). Made by hand it is a dozen files, and the one that gets forgotten — the process list, the index row, the scope row — is the one nothing reports until much later.

The work splits in two, on purpose:

- **What can be computed from files, the script does**: where departments live, whether the name and the prefix are free, which files a department carries and what they look like, the index row. The script and the skeleton are the tool [`tools/box-skeleton`](../../tools/box-skeleton/README.md) — `tools/box-skeleton/create.py` lays down the whole tree `tools/box-skeleton/skeleton/`, so a file another change adds there reaches every new department with no edit here.
- **What needs judgement, you do**: the name, the prefix, the goal, the processes, the role covering the rules, the card's prose, the scope row, the commit, the proposals for the company's files.

The skeleton holds the minimum every box carries and nothing of any one company: no rules, no collections — they come with the department's processes. Its prose is written in Polish, the language the template's department content ships in.

## Invocation

```
/sa-new-department <NAME> [what the department is for]
```

The argument settles the name, and the rest of the line the goal when it is one sentence; everything else step 2 asks. With no argument, start at step 1.

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-new-department
```

2. The company's extension file of this skill, `company/extensions/sa-new-department.md`, when it exists (`AGENTS.md` → **Foundation Skills and Company Content**).
3. Nothing else up front: the script reads the layout, the skeleton and the index itself. Its parameters, refusals, placeholders and tests are in `tools/box-skeleton/README.md` — open it when the script refuses or when the skeleton itself is the question.

## Step 1 — Is it a department

A department is an area of work that runs its own projects and processes for a long time — sales, operations, product. Hold the request against the other entities before anything else:

| The request is | It is | Who makes it |
|---|---|---|
| a piece of work with an end, inside an area that exists | a project | not this skill |
| a kind of entity one area keeps — customers, prospects, partners | a collection, declared in that department's `box.yaml` with its first entity | by hand, by `departments/_template.md` → *Collections* |
| the organisation as a whole | the company — one entity in one fixed place, already there | nobody: it ships with the template |
| an area of its own | a department | this skill |

## Step 2 — Establish the inputs

Ask for what the conversation has not settled, one question at a time. Do not guess any of these:

- **Name** — upper-case letters, digits and `_`; words may be joined by one `-` (`OPS`, `SALES-ACME`). It becomes the department's commit scope, so it must be unique across the repository compared case-insensitively (lint check #24). When the person proposes a taken name, the script names the entity that holds it; let them choose another, and rename nothing for them.
- **Prefix** — kebab-case, short: every skill of the department is named `<prefix>-…`. Not `sa` (the foundation's), not the company's, not another department's.
- **Goal** — one sentence from the person: why the department exists. It lands in the card, the rules file and the index row, so an invented one becomes the department's description of record.
- **Processes** — the department's processes from the person's process map, kebab-case, one per process, each id starting with the department's prefix (`<prefix>-intake`, `<prefix>-follow-up`), so no two departments share a process id (skill contract, part 2); none when there is no map yet. Never derive them from the goal: a process id shapes every skill name of the department — the skill of a process is `<process id>-<work>`.
- **Role covering the rules** — a role (`role`) of the people registry that approves changes to the department's rules. Not known yet — leave it out: the store says `unsettled` and the rule-store validator warns until the onboarding block on people and roles settles it.

`--date` defaults to today; pass it only when the person names another day.

## Step 3 — Dry run, and show the person

```bash
tools/py tools/box-skeleton/create.py --name <NAME> --prefix <prefix> --goal "<one sentence>" \
  [--process <id> ...] [--owner-role "<role>"] --dry-run
```

It prints every path it would write, one per line, and the diff of the department index on stderr. Show both and wait for a yes: the name becomes a commit scope and the prefix part of every skill name, and renaming either later breaks `git log --grep` and every link to the skills. A refusal lists every reason at once and writes nothing — see *When it refuses*.

## Step 4 — Run

The same command without `--dry-run`. It writes the department and its row in the department index, and prints the paths it wrote. The script never fills or overwrites an existing folder.

## Step 5 — Fill the card

The script wrote the goal, the covering role and the processes into `department.md`. **Scope and borders** and **People and roles** come from what the person said — ask if they said nothing, and leave a section empty rather than inventing it. In a knowledge base written in another language than the skeleton's, translate the prose and the headings of the files the script wrote — never keys, markers, paths or the `AUTO` markers, which the generators find by their text.

## Step 6 — The commit-scope row, in the same commit

Add a row for the department's name where the repository keeps its scope table (`AGENTS.md` → **Commit Convention**). Then confirm it with the commit-scope tool:

```bash
tools/py tools/commit-scope/commit_scope.py <department path>/box.yaml
```

It must give the department's name as the one scope. A department without its row is as much an error as a missing board, and a row added later means a commit whose scope was not yet declared when it was made.

## Step 7 — Generators, then checks

Fill the generated parts, then check that nothing reports the new department. The commands: in a repository made from the template they read as written, and one that keeps a deployment config passes it (`--config`) as its rules say:

```bash
tools/py tools/tasks/regen.py
tools/py tools/catalog/catalog.py generate --entity <department path>
tools/py tools/box-skeleton/create.py --check --name <NAME>
tools/py tools/context-lint/lint.py <department path>
```

Then the validators of the department's files, each of which reads every department from the layout:

```bash
tools/py tools/rules/validate.py <department path>/rules.yaml
tools/py tools/events/box_ledger.py check
tools/py tools/placement/placement.py lint
```

The catalog generator only where the repository has it. Add the section standard on the department's Markdown files — every one but `CLAUDE.md`, whose one line `@AGENTS.md` is a format the harness dictates — with `tools/py tools/sections/sections.py check <files>`. **Nothing may be reported about the new department.** A finding elsewhere stood before this run and is not its business; a finding under the department is a fault of this procedure or of the skeleton — report it rather than editing around it.

## Step 8 — Commit

Scope = the folder name, literally: `feat(<NAME>): opened the <NAME> department from the box skeleton — <what it is for>`, the title within the repository's limit. The message names the effect, not the files (`AGENTS.md` → **Commit Convention**). Stage only the paths this skill touched — the department folder, the department index, the scope table — since other sessions may work in the same repository, and name them in the commit itself: the pre-commit hook refuses a commit from an agent session that names no paths. The department's files are new, so add them first, then commit those same paths:

```bash
git add -- <department path> <department index> <scope table>
git commit -F <message file> -- <department path> <department index> <scope table>
```

The pre-commit hook adds what it composes itself: the boards it regenerates and the always-on rules file of the department for the other agent harnesses, composed from its `AGENTS.md` (`tools/rules/autoload.py`). That is the hook's work, expected in the commit.

## Step 9 — Hand over

Tell the person, in a few lines: the department that exists now and where its files are; the proposals below; and the next step:

- **Proposals for the company's files, written only on the person's yes and by their own skills**: a company function with `department: <NAME>` in the company's placement rules; the department in the entries of its people in the people registry — each person in their own onboarding, never from a colleague's words.
- **Link the skills** once the department has some: `bash tools/skill-links/link.sh` (a repository that keeps the tool elsewhere names its entry point in its skills README). A department without skills has nothing to link yet.
- **The department's onboarding**: propose `/sa-onboarding <NAME>`. The skeleton brought its blocks — people and roles, the deployment values of its tools — and the onboarding skill walks through them one at a time.

## When it refuses

| Message | What it means | What you do |
|---|---|---|
| exists | the department folder is already there | find out what it holds before anything else; never fill, rename or delete it |
| name taken as a commit scope | another entity, or a row of the scope table, carries the name | tell the person which one; they pick a new name |
| prefix taken | the foundation's, the company's or another department's prefix | the person picks another |
| invalid name, prefix, process, goal, date; reads in YAML as … | the input breaks its shape | ask again; never correct it for the person |
| no department index, unexpected shape, already lists | the department index is missing, has another table, or carries a row with no folder | tell the person; the index is theirs to fix, then run again |
| several department roots | the task contract declares more than one | ask which, and pass `--department-root` |
| template drift, template gap | the skeleton holds a placeholder or a block the script does not know, an unclosed block, a file that no longer reads as YAML, or no `box.yaml` | report it as a fault of the skeleton; do not work around it |

## Boundaries

- **Departments only.** No projects, no collection entities, no company — step 1 routes them — and no department inside a department.
- **Never edit the skeleton, `tools/tasks/layout.py`, the task contract or `departments/_template.md` to make the script pass.** A refusal from them is a gap of the template — report it; a local patch hides it from every repository made from the same template.
- **No trial department in a working tree other sessions share** — every one of them would see it in its linter. A try goes into a linked git worktree, as the tool's in-repository test does (`tools/box-skeleton/README.md`).
- **Nothing written into the company's files by this skill** — only proposals, step 9.
- Do not invent the name, the prefix, the goal, the processes or the covering role. Ask.

## Output contract

| Result | Shape | Checked by |
|---|---|---|
| the department folder, `<department root>/<NAME>/` | every file of `tools/box-skeleton/skeleton/` with `.tmpl` dropped and no placeholder left — the marker with `name`, `prefix`, `processes` when given and an empty `ledger` — and `onboarding/` | `tools/py tools/box-skeleton/create.py --check --name <NAME>` exits 0; the script refuses — every reason, nothing written — whatever would leave a placeholder or break a YAML file |
| the department index | one new row: the name linked to its board, `Active`, the date, the goal | the same script: the dry run shows the diff, `--check` finds the row, and it refuses an index of another shape |
| the board's and the catalog's generated sections | the `AUTO` section of `status.md` and the `AUTO-CATALOG` section of `catalog.md`, filled | `tools/py tools/tasks/regen.py`, `tools/py tools/catalog/catalog.py generate` (step 7) |
| the commit-scope row | one row for the name in the repository's scope table | the commit-scope tool gives the name as the one scope of `<department path>/box.yaml` (step 6) |
| the checks' verdict | nothing reported about the new department by the linter and the validators of step 7 | their own output |
| the commit | scope = the name, the effect in the title; only the department folder, the department index and the scope table staged, plus what the hook composes (step 8) | the agent, against step 8 |
| the handover | a message with three parts, in order: what exists and where; the proposals for the company's files; `/sa-onboarding <NAME>` as the next step (step 9) | the agent, against step 9 |

The script's tests: `tools/py -m unittest tools/box-skeleton/tests/test_create.py` (a small repository in a temporary folder).

## Gates

| Act or rule | Where the run stops | Who judges | Registry row |
|---|---|---|---|
| creating the department — its files and its row in the department index | step 3: the dry run is shown and the run waits for a yes, because the name becomes a commit scope and the prefix part of every skill name | the person, on the inputs and the dry run; `tools/box-skeleton/create.py` refuses — every reason, nothing written — an existing folder, a taken name or prefix, an input of the wrong shape, an index of another shape, a drift or gap of the skeleton | `write-to-our-repository` |
| the commit-scope row in the repository's scope table | step 6, in the same commit as the department | no gate, by design: the name was settled at step 3, and git traces the write; the commit-scope tool confirms the row | `write-to-our-repository` |
| the commit | step 8, after the checks | no gate, by design: a commit to our own repository is traced by git; only the paths this skill touched are staged | `write-to-our-repository` |
| a company function and the people's departments in the company's files | not in this skill: step 9 proposes them, and the skills that own those files write them on the person's yes | the person, through those skills | `write-to-our-repository` |

The rules of *Boundaries* — the skeleton and the template not patched, no trial department in a shared working tree, nothing invented — guard no act of their own: the script's refusal shows a gap of the skeleton, and the agent reports it instead of patching it.

## Edge cases

**Handled**

- *The work is a project, a collection entity or the company.* Route it by the table of step 1.
- *The proposed name or prefix is taken.* Say which entity or department holds it; the person chooses another; rename nothing (step 2).
- *The person has no process map yet.* No `--process`: the marker's `processes` stays commented out and the process list empty — still a list (step 2).
- *The covering role is not known yet.* Leave it out; the department's onboarding settles it (steps 2 and 9).
- *The task contract declares several department roots.* Ask which; pass `--department-root` (*When it refuses*).
- *The script refuses.* It lists every reason at once and writes nothing; for each message, do what *When it refuses* says (step 3).
- *The knowledge base is not written in the skeleton's language.* Translate the prose and headings the script wrote; never keys, markers or paths (step 5).
- *The pre-commit hook adds files to the commit.* The boards it regenerates and the department's composed rules file are its work, expected (step 8).
- *Other sessions work in the same repository.* Stage only the paths this skill touched (step 8); a try goes into a linked worktree (*Boundaries*).
- *A refusal comes from the skeleton, the layout module, the task contract or `departments/_template.md`.* Report it as a gap of the template; never patch those files (*Boundaries*).

**Deliberately not handled**

- *Collections at creation.* A declared collection with nothing in it is a linter finding (empty scope, #31); a collection is declared in the department's `box.yaml` together with its first entity (`departments/_template.md` → *Collections*).
- *Rules with values at creation.* They come with the department's processes and skills, made for this company's work; a rule learnt in another company does not carry over (step 1, the skeleton's minimum).
- *A department made as a copy of another department.* The skeleton is the minimum on purpose: another department's data and rules belong to its company and its processes.
- *Renaming, moving or closing a department.* A different job, which starts from the link graph's blast radius (`AGENTS.md` → **The link graph**); this skill only opens.

**Unresolved — stop and ask**

- The linter or a validator reports a finding under the new department — report it (step 7) and ask whether the department is committed with it or waits for the fix.
- The repository keeps no scope table — ask where the department's scope row goes.

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-new-department.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. Record a case there when the person turned down the department the dry run showed (`rejected`), or kept it after correcting what the run wrote — the card, the marker, the index row, the scope row (`overridden`); when the department was made by hand or another way instead of through the script (`bypassed`); when the script refused, or a check of step 7 reported a fault under the new department (`failed`); when the department was opened only by a way this file does not describe (`workaround`); or when a better way was found (`better_way`):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-new-department --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
