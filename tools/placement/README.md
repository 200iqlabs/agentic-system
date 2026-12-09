---
description: The placement rule set — which kind of material lives where, how it is read, and the linter check that reports a file in a place the set does not foresee. Open it before adding a kind of material, before settling a kind with no home, and when the `placement` check of the linter speaks.
updated: 2026-11-01
review: when a level of rules is added or moved, when the row contract changes
---

# tools/placement — where each kind of material lives

## What it is

The rules saying where a file goes used to live as prose in five places: the storage table of the company's rules, the entity layout of the core, the skill convention, the task registry and the commit scope table. Prose fails silently: material lands where no rule names it, or is never written because its author did not know where, and nothing reports either. The placement rule set is the same rules as data, so a script can run over them (rule R14).

Three files, one format, one per level of rules, each found by where it lies:

| File | Level | Holds |
|---|---|---|
| `placement.yaml` in the root | foundation | kinds every deployment has — the entity layout, the task registry, the system's own files. No path, entity, system or person of the company: what depends on the repository comes from placeholders |
| `<company>/placement.yaml` | company | the company's own kinds, and **the list of its functions** the kinds are gathered from |
| `<DEPARTMENT>/placement.yaml` | department (box) | the kinds of one department, every path relative to its folder |

**A department's collections need no rows.** What its `box.yaml` declares under `collections` — a folder-shaped collection with the anchor every entity carries, a file-shaped one with a Markdown file per entity — the tool reads through the layout module and foresees as it stands: the marker is the one home of what a department keeps as entities, and a second copy in the placement file would drift. So a new department is covered by the foundation's standard paths and its marker, and needs a placement file of its own only for kinds neither names; what is left is what the check and the heartbeat report.

**The company holds projects and collections the same way, and needs no rows for them either.** Its collections are the `collections` of `company/company.yaml` (the company's declaration file, where a department's marker is `box.yaml`), read through the same layout module and foreseen as they stand, at the level `company` — after the company's own rows, before the foundation's, as a department's come after its own. Its projects lie at `<company>/projects/<PROJECT>/` and are entities, so the foundation's `{entity}` rows foresee their files exactly as they foresee a department's project; `{department}` stays the departments alone, because the company has none.

R14: the general rule catches everything, the specific one makes it concrete — so a file counts towards the first kind that foresees it, department before company before foundation. The company's folder comes from the task contract (`company:`), the departments from the foundation's layout module (`tools/tasks/layout.py`); no list of either is kept here.

## The row

```yaml
schema: placement/1
last_updated: 2026-10-08

kinds:
  - kind: what the material is, in one line            # required
    id: company-facts                                  # optional, kebab-case, unique in the merged rule set — see below
    function: finanse                                  # the company function producing it — see below
    home: where it lives, for a person                 # required
    match: ["data/**", "/context/finances/*.yaml"]     # the paths the checker accepts as this home
    read: on_demand — how it reaches the agent         # required: default | on_demand | never | outside
    bridge: how what matters gets out of a `never` home
    trust: whether the `verified` field applies
    freshness: what keeps it current
    sync: the source-of-truth variant, for a home shared with a system outside
    source: where the rule is set                      # required — the file does not set rules, it gathers them
    task: REPO-487

unresolved:            # kinds with no home — a decision settles each, never this file
  - kind: …
    function: …
    candidates: [the homes in question]
    source: where the gap was found
    task: the task carrying the decision

functions:             # the company's file only
  - id: finanse
    name: finanse — budżet, transakcje, koszty, konta
    department: SALES                                  # a department running the function lends it to its rows
    confirmed: {by: alice, at: 2026-10-09}             # the person who confirmed the function's list of kinds
```

The read rules, as the core uses them: `default` is read without asking, `on_demand` when the work touches it, `never` only on an explicit request — what matters in it reaches the agent by its `bridge`, the extraction into a file that is read — and `outside` lives outside the repository and is reached through a connector or a script. A `never` row without a `bridge`, and an `outside` row without a `sync`, are what the availability analysis lists: *has a home* and *reaches the agent* are two different things.

`id` is how a tool names a kind, since `kind` is a sentence for a person and changes with its wording: the onboarding tool's probe of a block's home (`placement_home` in [`tools/onboarding/README.md`](../onboarding/README.md)) counts the files in the home of the kind it names by `id`, so a moved home never leaves the check looking at an empty place. Only a kind a tool names needs one; the check reports an id that is not kebab-case and one id on two kinds.

A row restates a rule that holds elsewhere and names it in `source`; where the two disagree, `source` wins and the row is corrected. A kind outside every level's list is not guessed at: tell the person, and the answer becomes a row.

## Paths and placeholders

`match` holds globs: `**` is any number of directories, `*` stays within one, `?` is one character, and a pattern ending in `/` means everything below. A pattern is relative to the folder of the file holding it; one starting with `/` is from the repository root. **A `*` or `?` that starts a name never matches a name starting with `_` or `.`** — the linter and the entity layout skip such names too — so an `_index.md`, a `_template.md`, a `_TEMPLATE.<x>/` folder or a dot-file is foreseen only by a pattern that names it (`**/_index.md`, `research/_TEMPLATE.kierunek/**`), never by `prospects/*.md` written for the entities beside it; `**` still crosses every directory, `_archive/` included (decision of 15.10). Placeholders, all from the entity layout:

| Placeholder | Stands for |
|---|---|
| `{entity}` | any entity directory — company, departments, projects, folder-shaped collection entities |
| `{entity:NAME}` | the entity whose folder is NAME, wherever it lies — names are unique (lint check #24), so the row survives a project moving into a department |
| `{department}` | any department |
| `{company}` | the company's folder |
| `{registry}` | the task registry (`registry_path`) |

A department file uses neither placeholders nor `/`: a box speaks only about its own folder, so copied to another repository it keeps meaning the same thing (rule `pudelko-nie-kopiuje-fundamentu`).

Two kinds of file are judged by their folder. A `.gitkeep` holds an empty directory open, so it is foreseen exactly when a file in its folder would be — an empty `offers/` nobody declared is reported, not excused by its placeholder. A file of a kind that may lie anywhere (every pattern starting with `**/` — an `_index.md`, a `.gitignore`) does not make its folder foreseen, so a folder nobody declared stays one finding even with an index in it.

## Commands

```bash
tools/py tools/placement/placement.py view                  # the merged rule set, narrowest level first
tools/py tools/placement/placement.py view --function finanse
tools/py tools/placement/placement.py where <path>…         # which kinds have a home at a path — also one not written yet
tools/py tools/placement/placement.py report                # coverage and availability, as Markdown
tools/py tools/placement/placement.py lint                  # findings in the linter's format
tools/py tools/placement/placement.py signal                # the same count as JSON (`placement-unforeseen`)
```

`where` is the question to ask before writing a file whose home you do not know; `report` is the analysis — what has a home, what has none, which homes reach the agent and how — counted, never estimated.

## The check in the linter

`lint` is wired into the linter as the external check `placement` (`tools/context-lint/config.yaml` → `external_checks`) and speaks in the linter's format and exit convention:

| Check | Level | What it reports |
|---|---|---|
| `placement:schema` | ERROR | a placement file the checker cannot read — wrong `schema`, an unknown key, a missing field, a pattern that cannot mean anything, a function nobody declared. Its rows are not counted, so its files would look unforeseen; the error says so instead |
| `placement:unforeseen` | WARN | files in a place no level foresees — one finding per wholly-unforeseen folder, `dir/*` for files lying directly in a folder that also holds foreseen ones |
| `placement:homeless` | WARN | a kind recorded as having no home, until a decision gives it one |

**The signal `placement-unforeseen`** counts the same thing — unforeseen places plus kinds with no home — as JSON for a script that asks.

The files are the working tree's, tracked and new, minus what git ignores — a new file in a wrong place is reported before it is committed. Unforeseen places are warnings, not errors: the remedy is a decision — add the kind with the rule behind it, or move the material — and an error would stop the synchronisation of every session over a folder one of them did not touch. The entry has no `path`, because the rule set speaks about the whole tree.

## Adding a kind, settling a homeless one

1. Find the level: does the kind hold in every deployment (foundation), in this company (company), or in one department? A department's kind goes into its own file — create it next to `box.yaml` when it has none.
2. Write the row with `source` naming where the rule is set. A home no rule sets yet is not a row — it is a decision owed: write it under `unresolved` with the candidates, and bring it to the person.
3. A new directory inside an entity is named in the rule set, with its read rule, before its first file lands (rule `nowy-katalog-w-ukladzie-encji`).
4. Run `lint` and `report`; commit the placement file with the scope of its level (`repo` for the root, `company`, the department's folder name).

## Where it meets other work

- The single inbox in the root moves the entry of raw material out of entities: the `inbox/` row changes with it, and the ingest takes the list of kinds from here.
- The placement manifest by paths says which *layer* a file belongs to for updates; this rule set says which *kind* it is and how it is read. Both map paths, for different questions; the manifest is not built here.
- The generated catalog lists an entity's files from their headers; the rule set lists kinds and needs no header field.
- Reachability from the link graph answers which file anything points at; this rule set answers which file has a home.

The tool and the foundation's file belong to the foundation of this repository.

## Tests

```bash
tools/py -m unittest discover -s tools/placement/tests
```

## Context files and data storage rules in full

Moved here from the rules core (`FOUNDATION.md` → *Context Files & Data Storage Rules*, first stage of the core's budget): the core keeps the rule in short form, with its reason; this section holds the rest.


### Rules

1. **No duplicates — one source of truth** — each fact, rule, threshold or number lives
   in exactly one file (its source of truth). Everywhere else — other context files
   **and skills** — references it (`see [file](path)`), so the agent reads the source to
   discover the value instead of finding it copied. Never restate or duplicate the
   value; if a skill already reads the source file in its workflow, point to it rather
   than repeating its rules. Copied values drift out of sync; references don't.
2. **Every new file carries front matter** — a YAML header on every Markdown file you
   create in the knowledge base. A kind of file with a header contract of its own (a
   task, a decision, a message, a confirmation) carries what that contract names; any
   other file carries at least `description:` — one sentence on what the file is and when
   to open it, written once, at creation, by the agent that has just written the file and
   knows it best. A context file that states current facts also carries its freshness:
   `updated:` (change the date when you change the content) and `review:` (its review
   cycle). Older files carry the same two facts as a `Last updated` / `Review cycle` line;
   the freshness check reads either form.
   A header is a contract a script can read, so every file becomes something a
   deterministic tool can list, filter and check without opening the body — a few lines
   per file buy that. Files whose format a tool dictates keep it: rules files
   (`AGENTS.md`, `CLAUDE.md`), generated files, and files whose header their tool defines
   (skills, commands, per-path rules). Existing files move over by a scripted migration,
   not one by one on their next edit — a retrofit on every edit turns each small change
   into a large diff.
3. **Subdirectories for detail** — if a root file grows too large, extract sections into
   `context/<domain>/` and add a cross-reference from the root file.
4. **Outputs ≠ context** — agent-generated analyses go to `outputs/`, not `context/`.
   Only promote an output to context if the user explicitly confirms it as a lasting
   fact.
5. **External references** — for data held in an external system, store a link and a
   brief description in the relevant context file. Do not duplicate the external
   document's contents unless the user asks for a local snapshot.
6. **Naming** — subdirectory files use descriptive slugs. Outputs use
   `YYYY-MM-DD-slug.md`.
7. **Markdown is written in sections** — content sits under headings; parts of a section that have no heading of their own are separated by a `---` line with a blank line before it; content that fits under no existing heading gets a heading of its own; no two headings of one file share a path — the titles of the headings above a heading and its own — so a title may repeat under different parents (`Summary` under `Sales` and under `Marketing`), never under one. A reader picks sections from the heading tree by their titles, or by their paths where a title repeats (see `Long Files — Read With a Script`), so text before the first heading, or one of two sections with the same path, is text nobody can pick — and a chunk of a vector store is one section, told apart from the others by its path. What a section is lives in the tree script, which also checks a file against this rule: `tools/py tools/sections/sections.py check <path>` ([`tools/sections/README.md`](../sections/README.md)).
8. **Measures** — there is no register of measures, at any level. When a question has no data behind it, say so and propose the measure you would take — what, why (the decision a reading changes), from what data, against what reference point — as a note in `data/` of the entity it concerns or as a task, once the person approves it.

Skills load root-level context files by exact path — never rename or move them without
updating the skills that read them.

*Exception path:* rule 2 — an older file with no front matter that you only edit stays
without one, since the scripted migration adds it; change its `Last updated` date if it
has one. A new file whose kind you cannot tell takes the header of a sibling of its kind;
with no sibling, the floor — `description:` — and you say so in your reply. Rule 7 — a file you edit that breaks it elsewhere: what you write keeps the rule, the rest stays as it is and you name it; a generated file keeps its generator's format, and a change goes to the generator.
