---
description: The glossary of the system's own words — one short definition per term with a link to the file and section that hold its rule. Open it when a word the agent, a skill or the rules use is unclear, or when sa-help is asked what a term means.
updated: 2026-10-14
review: when the rules core, the identity file or a tool's README adds, renames or redefines a term
---

# Glossary — the words this system uses

One entry per term, in alphabetical order. Each says what the word means and why it matters to you, then names its **home** — the file and section that hold the rule. The rule is read there: no entry restates a threshold, a value or a procedure. Links are relative to this file. A term a deployment adds, and its own working names for these, are in the company's extension file (`company/extensions/sa-help.md`).

## AUTO section

The generated part of an entity's state board, between the `AUTO:START` and `AUTO:END` markers: a row for each of the entity's tasks in progress or blocked, and one line counting the rest. Nobody edits it by hand — when it looks wrong, the task files or the generator are corrected and the generator rewrites it.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *What is generated*

## Catalog

`catalog.md`, the map of an entity's files — what exists and where. It never carries state, so it is read as a map after the state board, never instead of it.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Status Protocol* → *Separation of roles — never three copies of state*; *Index Protocol*

## Close pass

The script that runs after every commit for the entities the commit touched: it archives `done` tasks, writes the successor of a recurring task, repoints the links the move broke, writes the board's closed row and ages old closed rows — in a commit of its own. It is why closing a task needs no ritual: marking it `done` and committing is enough.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *Where a task lives*

## Closing ritual

`/sa-close-session`, the end-of-session pass somebody runs on purpose, in a fixed order: scope from git, extraction, tasks, the three index files, the linter, the sweep of stale data, a summary and one commit per scope. Unlike the linter it fixes and commits; it never sends a message or touches files outside the scope it detected.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Session Hygiene (`/lint`, `/sa-close-session`)*; [sa-close-session](../sa-close-session/SKILL.md)

## Collection

A kind of entity a department or the company keeps besides projects — customers, prospects — declared in its `box.yaml` (the company's: `company.yaml`) as folder-shaped (the full entity layout) or file-shaped (one Markdown file each). A file-shaped entity has no board and no tasks, so its state lives in a field of the file.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Entity Context Management*; [departments/_template.md](../../departments/_template.md) → *Collections*

## Communication file

The text of a message sent to or received from a party outside the organisation, kept in an entity's `communication/` folder with a header saying its channel, whether it was sent, drafted or received, and whether it was `extracted`. The folder is not read by default, so what a message settled has to be extracted into `status.md` and `data/` first — otherwise it never reaches the agent. A message between people of the organisation is not one.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Communication Files (do NOT read)*

## Company

The organisation as a whole, when the task contract declares it (`company: <path>`): one entity in one fixed place, with a board, a catalog, tasks, and projects and collections of its own, listed in its `_index.md`, but no row in any scope index and no departments. Work of the whole company that no department runs belongs there, and so does a project no department carries.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Entity Context Management*

## Contract block

What every piece of work handed to a session in another repository carries — the task's id, the absolute path of this repository and the rules for reporting back — so that session can update the task without reading these rules. It may change only `status`, `closed` and `blocked_by` and append a report; it never commits here.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *Tasks handed to a session in another repository*; [sa-tasks](../sa-tasks/SKILL.md) → *Hand a task outside*

## Decision

Something settled that later work must follow, kept as one file in the `decisions/` folder of the entity it belongs to — a project, a department, or the company for what fits no department — with a state: `proposed`, `accepted`, `superseded` or `withdrawn` — the last for one that stopped holding with no decision taking its place. It changes only by a new decision, never by an edit.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Decisions*

## Department

A folder directly under a department root that carries the marker file `box.yaml`: an entity itself, holding projects and, if it declares them, collections. Tool documentation also calls it a *box*, after its marker; a folder there without the marker is a linter error, not a folder the tools skip.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Entity Context Management*; [departments/_template.md](../../departments/_template.md) → *Department*

## Entity

Anything you track over time that has state of its own — a project, a department, a customer, the company. Every folder-shaped entity has the same inside (`status.md`, `catalog.md`, `data/`, `tasks/` and the rest); where entities live — flat scope roots, departments, or both while a repository moves between them — is declared in the task contract and resolved by one module, `tools/tasks/layout.py`.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Entity Context Management*

## Exception path

The paragraph that closes nearly every rule of the rules core, starting *Exception path:* — what to do when the case in hand does not fit the rule. It is how a rule gets bent correctly instead of by improvisation, and it often ends in asking you.

Home: [FOUNDATION.md](../../FOUNDATION.md) — the *Exception path:* paragraph at the end of each section

## Foundation skill

A skill that ships with the foundation (its name starts with `sa-`): the same file in every repository built from it, replaced by every update of the foundation (`/update-tools`). It is never edited to carry company content — that goes to an extension file — and a different procedure means a skill clone.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Foundation Skills and Company Content*; [template-update](../../tools/template-update/README.md)

## Front matter

The YAML header every new Markdown file carries: at least `description:` — what the file is and when to open it — and, for a file stating current facts, `updated:` and `review:`, by which the agent knows to warn you that data may be stale. A file whose header a tool defines (a task, a decision, a skill) carries that tool's fields instead.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Context Files & Data Storage Rules* → *Rules* (rule 2); *Data Freshness*

## Gate

A place in a procedure where the run stops until a judgement is made — before an irreversible act, or where a rule must hold. It is judged by a script or by a person, chosen in that order.

Home: [skill contract](../sa-skill-creator/contract.md) → *4. Gates*

## Handover

A written hand-off for a successor who cannot see the conversation, made when work moves to a new chat or before compaction — the way out of a full context window, where clearing the chat is never proposed. Where a process keeps a state file, that file is the standing handover: when the person asks for a handover and such a file already holds the state, they get a short block to paste into a new chat that continues from it, and a full handover only if they ask again. In Basic no command writes one: the agent writes it in its answer — the goal, what is done and where, what comes next — for the person to paste into the new chat.


## Layer

One of the three places a skill, a role or a tool belongs to — the foundation, the company or a department — each with its own folders and its own name prefix. Tool documentation calls the same three *homes*; what a company writes for itself never goes into the foundation's folders, which every update overwrites.

Home: [skill contract](../sa-skill-creator/contract.md) → *2. The header*

## Lesson bank

Where a skill keeps what its overruled runs taught it: *cases* — runs rejected, overridden, worked around — as evidence, and *lessons* — conclusions drawn from them — which bind every later run only once a person accepts them. It is how a skill stops repeating a mistake; it is written only through its script, never by hand.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Every Skill Has a Lesson Bank*; [lesson-bank.md](../sa-skill-creator/lesson-bank.md)

## Link graph

`tools/context-graph/`, which reads every link and path between files back: what points at a file (`links`), what nothing points at (`orphans`), which entities are entangled (`bridges`), where the mass sits (`map`). It is asked before a move or a rename, because the inbound list is the blast radius; it is never committed and rebuilds itself.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *The link graph — what connects to this file*; [context-graph README](../../tools/context-graph/README.md)

## Linter

`/lint` — a deterministic, read-only check that states facts about files as errors and warnings and fixes nothing, so a clean run never means something was swept away. Dead links it reports are repaired with `tools/tasks/relink.py` and the `sa-relink` skill; fixing in general is the closing ritual's job.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Session Hygiene (`/lint`, `/sa-close-session`)*; [context-lint README](../../tools/context-lint/README.md)

## Long file

A file that grows with every event, run or task — a log, a register, the task registry's index — or any file past the size threshold. It is never read in full: the agent filters it, takes its tail or runs the script that answers the question, because one row should not cost the whole file. A Markdown file you need only parts of is read the same way: the heading tree (`tools/sections/sections.py tree`) lists its sections with their lines, and only the sections you need are read.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Long Files — Read With a Script* → *How to read a file — the defaults*; [sections README](../../tools/sections/README.md)

## Main agent

The agent every conversation becomes, because the harness loads the rules core and the identity file (`IDENTITY.md`) — who it is, which goal wins when goals collide, how it thinks. A conversation the harness starts with the rules is the main agent: a chat a person opens — in a window, a terminal or the cloud. A subagent the main agent hands work to is not. A person approves every change to the identity file, and each change raises its version.

Home: [IDENTITY.md](../../IDENTITY.md); [FOUNDATION.md](../../FOUNDATION.md) → *Who works here*

## Output and outputs

Three folders that are easy to confuse: an entity's `deliverables/` holds work made for the recipient, in Markdown; its `output/` holds sealed generated artefacts (PDFs, scripts) and is not read; `outputs/` at the root holds analyses by advisory agents that belong to no entity. An analysis becomes knowledge in `data/` only when you confirm it.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Outputs — analyses and working documents*; *Communication Files (do NOT read)* → *The boundary: `deliverables/` vs `communication/` vs `output/`*

## Pool

In the task registry, the live tasks with neither `start` nor `due`, which a pool review brings back as proposals.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *The window a task is current in*

## Project

A temporary unit of work with state of its own — it exists to be done and closed, so a standing part of the organisation is not a project: in the department layout always at `<DEPARTMENT>/projects/<PROJECT>/`, listed in the department's `_index.md`; in the company at `<company>/projects/<PROJECT>/`, listed in its `_index.md`; in a flat layout, a folder under a scope root. Projects do not nest — one that outgrows itself splits into sibling projects or becomes a department.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Entity Context Management*; [departments/_template.md](../../departments/_template.md) → *Project*

## Recurring task

A task whose header carries `repeat` with a cadence. The field schedules nothing in time; when the closed task is archived, its successor — a fresh id, `todo`, the body with checkboxes cleared — is created without asking, and a late closing gives one successor, never one per missed cycle.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *A task that comes back*

## Rules core

`AGENTS.md` of the foundation: how the knowledge base is organised and how an agent works in it, every rule with its reason and an exception path. It enters every conversation together with the identity file, and skills cite it as *the core*.

Home: [FOUNDATION.md](../../FOUNDATION.md)

## Scope

Used in two senses. A *commit scope* is the bracketed part of a commit message — for an entity, its folder name, literally, which is why every entity folder name must be unique in the repository; a *scope* of entities is a group indexed together — a flat scope root, or a department for its projects — whose `_index.md` lists them.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Commit Convention*; *Entity Context Management*

## Scope index

`_index.md` of a scope — an inventory, one row per entity with the date of its last activity, read before entering any entity of the scope. A department's `_index.md` lists its projects, and the company's lists the company's projects. It never holds an entity's state, nor a log of its own changes.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Index Protocol*

## Section

A heading of a Markdown file with everything under it down to the next heading of the same or a higher level. Files are written in sections with unique paths — a title may repeat under different headings, the titles above it and its own may not — because a reader picks sections by title or by path from the heading tree (`tools/sections/sections.py tree`) and reads only their lines; the script is the one home of the definition.

Home: [sections README](../../tools/sections/README.md) → *What a section is*; [FOUNDATION.md](../../FOUNDATION.md) → *Context Files & Data Storage Rules* → *Rules* (rule 7)

## Skill clone

A department's own copy of a foundation skill, made when it needs a different procedure rather than different content: it gets the department's prefix and a new name, comes under the skill contract, and no longer receives updates of the foundation. Content alone goes into an extension file instead.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Foundation Skills and Company Content*

## Skill contract

What every skill built by `sa-skill-creator` carries and a validator checks: a header with `contract`, `area` and `gates`, and the sections *Output contract*, *Gates*, *Edge cases* and *After the run*. It covers the skill's shape; whether the content is right is a person's judgement.

Home: [skill contract](../sa-skill-creator/contract.md)

## Skill's extension file

A file holding a company's or a department's content for a foundation skill — `company/extensions/<skill>.md` or `<department>/extensions/<skill>.md` — read before the skill runs and never overwritten by an update. The department's file wins over the company's; an extension wins over the skill on content, the skill wins on procedure.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Foundation Skills and Company Content*

## Start/due window

The two dates in a task's header that alone decide whether it is current: a `start` that has arrived means it is picked up (a future `start` is a plan), `due` is the deadline. Picking a task up is writing today's date into `start`, without inventing a `due`; a task with neither is in the pool.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *The window a task is current in*

## State board

`status.md` of an entity — the only source of truth about the state of its work, read in full and first. Its hand-written rows carry 🔴 (blocked, naming whose side the ball is on) and 🟢 (done), the generated AUTO section ⚪ and 🟡; old closed rows age out to `status_archive.md`.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Status Protocol*

## Station file

Used in two senses. In the rules core it is `CLAUDE.local.md` at the root, ignored by git, naming the person who works at this machine (`person:`) for the task report and for confirmations; in the conventions for tools it is a station's `.env` beside a tool, holding secrets and values that differ from station to station.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *Report — `/today`*; [tools/README.md](../../tools/README.md) → *Where a value lives*

## Task

One file in an entity's `tasks/` — the only place a task exists — with an owner, a priority and a state from a closed list of four (`todo`, `open`, `blocked`, `done`); it lives in the most specific entity it belongs to. A task is not state: the board shows it only through its AUTO section.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry*; [sa-tasks](../sa-tasks/SKILL.md)

## Task id

The `id` field of a task — the repository's prefix and a number — allocated once and never changed or reused, unlike the file's path. It is what gets quoted in prompts, messages and reports; in an answer it is a link to the task view (`tools/tasks/serve.py`, a read-only page on your own machine), with the file's path beside it.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *Where a task lives*; *The view — every task at an address*

## Task registry

All the task files of the repository together, each in the `tasks/` folder of the entity it belongs to, with a generated index (the file `index_path` names in the task contract) listing every live task and an `ID → path` table. Closed tasks move to `tasks/_archive/` beside them, which is not read unless you ask about closing history.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry*

## Task report

`/today [owner|all]` — a personal report printed into the session: overdue, due today, in play with no due date, external blockers, tasks changed from outside, quiet entities. It is never committed or sent; without an argument it is for the person the station file names.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Task Registry* → *Report — `/today`*

## Trust level

How confirmed a file is, derived from its `verified` header field: no entries — unconfirmed, the ordinary default; only machine entries — machine-confirmed; at least one `human:` entry — reviewed by a person. A `human:` entry is written only by the confirmation tool on your explicit confirmation of that file, and it means somebody looked, not that the content is true.

Home: [FOUNDATION.md](../../FOUNDATION.md) → *Trust — a settled fact and an agent's claim look identical*
