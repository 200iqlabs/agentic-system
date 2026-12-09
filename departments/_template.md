# Entity template — departments and their projects

Copy these shapes when you start a new department or a new project inside one. The
department layout has two levels and no more: a **department** — a folder directly under
`departments/` carrying the marker `box.yaml` — and its **projects**, always under
`<DEPARTMENT>/projects/`. A department holds no departments and a project holds no
projects; a project that outgrows itself splits into sibling projects or becomes a
department. Why, and how this sits beside flat scope roots: `AGENTS.md` →
`Entity Context Management`. The company holds projects and collections the same way, but no
departments — see "The company's projects and collections" below.

The linter requires three files of each kind — for a department `box.yaml`, `status.md`
and `catalog.md`; for a project `project.md`, `status.md` and `catalog.md` (the `layout`
setting in `tools/context-lint/config.yaml`). The directories are created only when you
actually have something to put in them.

**Every folder name is a commit scope, so it must be unique across the whole
repository** — no project may share its name with a department or with another project
anywhere (lint check #24).

```
departments/
  _index.md            # one row per department
  _template.md         # this file
  <DEPARTMENT>/
    box.yaml           # the marker: what makes this folder a department, and what it holds — every key in "The keys of the marker" below
    status.md          # state of the department as a whole — not of its projects
    status_archive.md  # closed rows aged out of status.md — do NOT read unless asked; the close pass (tools/tasks/close.py) creates it with the first row it ages out
    catalog.md         # map of the department's own files — projects/ is not in it
    department.md      # the department's card: what it is for, its scope and borders, its brand, its people and roles, processes and outside systems, where its decisions lie — never state
    AGENTS.md          # the department's rules file, binding while the agent works in this folder
    CLAUDE.md          # one line, `@AGENTS.md` — how Claude Code loads the rules file; tools/rules/autoload.py writes the files other tools read
    placement.yaml     # the narrowest level of the placement rules: only the department's own kinds and its narrowings of the foundation's rows (tools/placement/README.md); `kinds: []` is a valid file
    rules.yaml         # the department's rule store, its home named after the folder (tools/rules/README.md); `rules: []` is a valid store
    data/rejestr-decyzji.md  # the view of the department's decisions, generated from decisions/ by tools/decisions/ — never written by hand
    _index.md          # one row per project in projects/
    data/  deliverables/  output/  archive/  communication/  tasks/  decisions/
                       # the same as in any entity, for the department's own work
    skills/            # optional — <prefix>-<name>/SKILL.md: the department's own skills, one
                       # folder each — see "The department's skills" below; the skill's lesson bank `lessons.yaml`, and the `state.schema.yaml` of a skill that keeps a process's state, lie beside its SKILL.md
    extensions/        # optional — <skill-name>.md: the department's content for a
                       # foundation skill (AGENTS.md → "Foundation Skills and Company Content")
    tools/             # optional — the department's own scripts, one folder per tool
    onboarding/        # optional — <block>.yaml, one check file per onboarding block of the department (`onboarding-checks/1`, tools/onboarding/)
    state/             # written only by the state organ — <process>/<person>/<run>.yaml, one file per live run (tools/state/README.md)
    apps/              # optional — <slug>/ with index.html and README.md: a page a person comes back to
    projects/
      <PROJECT>/       # a project — see "Project" below
    <COLLECTION>/      # only if box.yaml declares it — see "Collections" below
      _index.md
      _template.md     # optional — the shape of one entity of the collection

company/               # the company, one entity in a fixed place (`company:` in the task contract) — it holds projects and collections like a department, but no departments; see "The company's projects and collections" below
  company.yaml         # its declaration file, where a department has box.yaml — `collections` is declared here
  _index.md            # one row per project in projects/ — owed from the first project on
  projects/
    <PROJECT>/         # a project — see "Project" below
  <COLLECTION>/        # only if company.yaml declares it — see "Collections" below
    _index.md
```

## Department

### `box.yaml`

```yaml
name: <DEPARTMENT>        # the folder name; if the two differ, the folder wins
prefix: <prefix>          # the start of every skill name in the department's skills/
# processes:              # optional — the department's processes, kebab-case, one per process, each id starting with the prefix
#   - <prefix>-outreach
#   - <prefix>-closing
# collections:            # only what the department keeps as entities besides projects
#   customers:
#     shape: folder       # one directory per entity, the full entity layout
#     anchor: customer.md # the anchor file each such entity carries
#   prospects:
#     shape: file         # one Markdown file per entity
# uses: [<tool or server>@<OTHER_DEPARTMENT>]   # optional — what of another department's this one works with
# ledger:                 # optional — the department's part of the one events ledger
#   writers:              # its own components that write to the ledger
#     - {name: <prefix>-<skill>, kind: skill, types: [<entry type>]}
#   counted_failures:     # tools from outside the department whose failures count in its work
#     - cmd:<program>
```

**Projects are never listed here.** They are always at `projects/<PROJECT>/`, the same
in every department, so the folders already are the list — a second one in the marker
would drift with the first new project. What the marker declares is only what a tool
could not know otherwise: which other directories hold entities, and in what shape.

**`processes` names the department's processes** — sequences of work it runs as one, with several skills taking part, such as the stages of a sales funnel. **Each process id starts with the department's prefix** (`<prefix>-outreach`), so two departments never share a process id. The names shape the names of its skills: a skill of a process is called `<prefix>-<process>-<work>` and takes the process as its area of responsibility, so a script can tell a process word in a skill's name from a work word. The standard, and the warning the skill validator gives when a skill's name and area disagree with this list, are in the skill creator's contract (`skills/sa-skill-creator/contract.md`, part 2). A department that lists no processes simply has none for the check.

A marker the tools cannot use is a lint ERROR (`layout`), never a silent skip: an
unreadable file, a collection with a shape other than `folder` or `file`, or a `name`
different from the folder name. A skipped department would hide every entity in it.

### The keys of the marker

Every key a tool reads from `box.yaml`, found by the tools' own reading of the file. "When absent" is what the tools do without the key; where the answer is a value of the foundation, the table names the file that holds it rather than copying it, so that a change of the default reaches every department at once.

| Key | What it says | Required | When absent | Read by |
|---|---|---|---|---|
| `name` | the department's name — the folder name, which is also its commit scope | written in every marker | the folder name stands in; a different value is a lint ERROR, and the folder wins | `tools/tasks/layout.py` |
| `prefix` | the start of every skill name in `skills/`; the `<prefix>-*` pattern by which the ledger counts the department's skills | yes, from the first skill on | a skill of the department fails the skill validator, and the department's skills count in no department's work | `tools/tasks/layout.py`, `skills/sa-skill-creator/scripts/validate.py`, `tools/events/box_ledger.py` |
| `number_prefix` | the prefix of the department's task and decision numbers, when it should differ from the prefix of its skills and roles — a task born in the department (or in one of its projects and collections) is `<number_prefix>-NNNN`, a decision `<number_prefix>-D<NNNN>`, under `id_scheme: entity-random`; same shape as `prefix` (a lowercase word, words joined by `-`, each starting with a letter), anything else is refused | no | the numbers take `prefix` | `tools/tasks/layout.py`, `tools/tasks/id_alloc.py` (through it the task generator, the reservation and the seed, and the decision numbers: `tools/decision-number/decision_number.py` under `id_scheme: entity-random` of the decision tool, `tools/decisions/decisions.py` through it) |
| `processes` | the department's processes, kebab-case, each id starting with the prefix (`<prefix>-<process word>`) — the start of `<process id>-<work>` skill names; ids listed before 06.11.2026 stay bare | no | no processes, so no check of skill names against them | `skills/sa-skill-creator/scripts/validate.py`, `skills/sa-help/scripts/capabilities.py` |
| `collections` | the other directories that hold entities: a name mapped to its `shape` (`folder` or `file`) and, for a folder, the `anchor` each entity carries | no | the department holds projects only | `tools/tasks/layout.py`, and through it the task generator, the daily report, the linter and the link graph |
| `uses` | tools and MCP servers of another department this one works with, written `<name>@<DEPARTMENT>` | no | the department uses nothing of another's | no tool yet: people read it when the department moves or retires |
| `ledger` | the department's part of the one events ledger: `writers` (`name`, `kind` — `skill` or `script` — and the entry `types` it writes) and `counted_failures` (`mcp:<server>`, `cmd:<program>`, `py:<module>`, `skill:<name>`, or a repository path) | no | no writer listed; the department's folder, its MCP servers and its `<prefix>-*` skills count in its work all the same | `tools/events/box_ledger.py`, `tools/events/validate.py` |

A key this table does not list is read by no tool. Each section is checked by its reader — a `ledger` row breaking its contract — and the marker as a whole by the layout module, as the paragraph above says.

### The department's skills

A skill that does the department's work lies in `skills/<prefix>-<name>/`, one folder per skill with its `SKILL.md`, and its name starts with the `prefix` from `box.yaml`. The prefix stays although the folder already says which department the skill belongs to: linking the skill into the editors' skill directories keeps only the folder name, so where the agent picks a skill, the prefix is all that names its department. The skill creator (`sa-skill-creator`) builds a new skill under the skill contract and puts it here; the linking tool (`tools/skill-links/`) makes it visible to the agent; an update from the template never writes anything under `departments/`, so the department's skills stay as they are.

A foundation skill the department wants to work its own way is cloned here under the department's prefix and developed as the department's skill; content the department only adds to a foundation skill goes into `extensions/<skill-name>.md` instead, and content of the whole company into `company/extensions/<skill-name>.md`. A skill for work the whole company does and no department runs lies in `company/skills/`, with the company's prefix from `company/company.yaml`. The repository's root `skills/` belongs to the foundation and is replaced by every update — no own skill goes there. Where each skill belongs: `AGENTS.md` → "Foundation Skills and Company Content".

### `status.md`

The same format as a project's (below), holding the department's own state — what the
department as a whole shipped and waits on. Each project keeps its own board; the
department's `AUTO` section lists only the department's own tasks.

### `catalog.md`

```markdown
# <DEPARTMENT> — file catalog

> **Last updated:** YYYY-MM-DD

A map of the department's own files. **No status column** — status lives in `status.md`.

`projects/` is not catalogued here: every project is an entity of its own, with its own
`catalog.md`, and the department's projects are listed in `_index.md`.

## data/
| File | What is in it |
|---|---|
```

### `_index.md` — the department's projects

```markdown
# <DEPARTMENT> — projects

> **Last updated:** YYYY-MM-DD
> **Review cycle:** whenever a project is added or closed

One row per project. State is **not** spelled out here — that is what
each project's `status.md` is for.

| Project | Status | Last activity | What it is |
|---|---|---|---|
| [<PROJECT>](projects/<PROJECT>/status.md) | Active | YYYY-MM-DD | One line |
```

There is no `projects/_index.md`: the department is the scope its projects belong to, and
its own index is the one a reader on the way to a project reads first. Owed from the
first project on. Add the department itself as a row in `departments/_index.md`.

### Collections

Declared in `box.yaml`, each with its own `_index.md` listing its entities, one row
each.

- **`shape: folder`** — every entity is a folder with the same inside as a project,
  with the declared `anchor` (`customer.md`, say) in place of `project.md`. The linter
  requires `status.md`, `catalog.md` and the anchor.
- **`shape: file`** — every entity is one Markdown file. It has no `status.md`, no
  `catalog.md` and no `tasks/`, so its state lives in a field inside the file, and work
  concerning it belongs to the `tasks/` of whichever project or department runs it.

## Project

A project is temporary: it exists to get something done and closed. A standing part of the
organisation is not a project — it stays in the `data/` of its entity, or gets a department of
its own when it grows.

The same shape serves a project inside a department and an entity under a flat scope
root (`projects/<PROJECT>/` and the like).

```
<DEPARTMENT>/projects/<PROJECT>/
  project.md         # the anchor: what this is, who is involved, current phase
  status.md          # state of play — the only source of truth about state
  status_archive.md  # closed rows aged out of status.md — do NOT read unless asked
  catalog.md         # map of this entity's files
  data/              # processed, durable knowledge
  deliverables/      # work made FOR the recipient, in Markdown
  output/            # sealed generated artefacts — do NOT read
  archive/           # processed raw material — do NOT read unless asked
  communication/     # messages exchanged with parties outside the organisation — do NOT read
  tasks/             # one file per task
  decisions/         # one file per decision — see AGENTS.md -> Decisions
```

Add the project as a row in its department's `_index.md`.

### `project.md`

```markdown
# <PROJECT NAME>

> **Last updated:** YYYY-MM-DD
> **Review cycle:** monthly

| | |
|---|---|
| **Started** | YYYY-MM-DD |
| **Owner** | <owner id from tools/tasks/schema.yaml> |

## What this is

One paragraph. What the project is for, and how you will know it worked.

## Who is involved

## Current phase
```

### `status.md`

```markdown
# <PROJECT NAME> — status

> **Last updated:** YYYY-MM-DD

| Stan | Item | Waiting on |
|:---:|---|---|
| 🟢 | What has been delivered | — |
| 🔴 | What we are waiting for | **Name the party** |

<!-- AUTO:START -->
<!-- AUTO:END -->
```

The `AUTO` region is written by `tools/tasks/regen.py` from the files in `tasks/`.
Never edit between the markers. Hand-written rows use only 🟢 and 🔴 — ⚪ and 🟡 belong
to the generated section. See `AGENTS.md` → `Status Protocol`.

### `catalog.md`

```markdown
# <PROJECT NAME> — file catalog

> **Last updated:** YYYY-MM-DD

## data/
<!-- AUTO-CATALOG:START data -->
<!-- AUTO-CATALOG:END -->

## deliverables/
<!-- AUTO-CATALOG:START deliverables -->
<!-- AUTO-CATALOG:END -->
```

A map of files, with **no status column**. Status lives in `status.md`, and only there.

## The company's projects and collections

The company is a holder of entities like a department: it keeps **projects** and
**collections**, in the shapes of "Project" and "Collections" above, unchanged. It keeps no
**departments** — the departments of the company are the ones under the department roots, and
a contract that puts a declared root inside `company/` is reported by the layout module, which
then leaves the company out of that run. Company → project is the whole of the nesting, as
department → project is.

- **Projects** lie at `company/projects/<PROJECT>/` — the same `projects/` as in every
  department, so `company.yaml` never lists them. Add each as a row in `company/_index.md`,
  which has the shape of a department's `_index.md` (above) and is owed from the first
  project on. The folder name is the project's commit scope and, as for any project, must be
  unique across the whole repository (lint check #24).
- **Collections** are declared in `company.yaml` under `collections`, with the keys of the
  same section of `box.yaml` (`shape`, and for a folder the `anchor`), and each has its own
  `_index.md`. `company.yaml` is the company's declaration file — where a department has the
  marker `box.yaml` — and without it, or without the key, the company holds projects only. A
  declaration the tools cannot read is reported as a layout problem, and the company's
  collections stay invisible until it is fixed.
- **The company's own files are about the company as a whole**, as a department's are about
  the department: its projects and collections have their own `status.md` and `catalog.md`.
  The company still has no row in any `_index.md`.

## The entity layouts in full

Moved here from the rules core (`FOUNDATION.md` → *Entity Context Management*, first stage of the core's budget): the core keeps the definition, the two layouts in one sentence each and the reading rules; this section holds how each layout is declared and where it ends.

An **entity** is anything you track over time and want state for: a project, a client,
a customer, a partnership, a department. Entities live in one of two layouts, both
declared in the task contract (`tools/tasks/schema.yaml`):

- **Flat scope roots** (`entity_roots`) — every folder directly under a root is an
  entity: `projects/<PROJECT>/`, and whatever other scopes you add, each laid
  out per that scope's `_template.md`. The simplest shape, and a fine one while there is
  one kind of work.
- **Departments** (`departments`) — a department is a folder directly under a department
  root (`departments/` by default) that carries the marker file `box.yaml`. The contract
  says only where to look and what the marker is called; the marker says what the
  department holds. The department is an entity itself, with its own board, catalog and
  tasks, and it holds entities of two more kinds:
  - **projects**, always at `<DEPARTMENT>/projects/<PROJECT>/` — the same path in every
    department, so `box.yaml` never lists them. The folders are the list; a second one
    would drift with the first new project.
  - **collections** — any other kind the department keeps as entities (customers,
    prospects), declared in `box.yaml` under `collections` with the shape of one entity:
    `folder` (optionally naming the anchor file each one carries) or `file` (one Markdown
    file per entity, like the file-shaped scopes below).

  The template's example is laid out this way —
  `departments/EXAMPLE_DEPARTMENT/projects/EXAMPLE_PROJECT/` — and
  `departments/_template.md` describes both levels.

**Nesting stops at department → project.** A department holds no departments and a
project holds no projects; a project that outgrows itself splits into sibling projects
or becomes a department. The limit is what keeps the paths inside a department the same
in every department — a project is always `<DEPARTMENT>/projects/<PROJECT>/`, so a script
that copies a department to another repository, or a tool that looks for a project, needs
no knowledge of what that particular department happens to contain. Let projects nest,
and "where is this project" starts depending on the tree it grew in.

**A folder under a department root without `box.yaml` is a lint ERROR**, not a folder
the tools skip — unless that root is also declared flat, mid-migration (below). Skipped,
it would be a department nobody can see: its tasks unindexed, its board unchecked, and
nothing saying so.

**Both layouts can be declared at once** — that is how a repository moves from the
first to the second. The old root stays in `entity_roots` until its last folder has
moved, a folder reached both ways is one entity, and the move ends by deleting the old
root from the contract. Every tool — the task generator, the daily report, the linter,
the link graph — asks one module where the entities are (`tools/tasks/layout.py`), so
none of them can keep a stale copy of the answer; `tools/py tools/tasks/layout.py` prints
what the contract resolves to. Which files each kind of entity must carry is the
linter's `layout` setting ([`tools/context-lint/README.md`](../tools/context-lint/README.md)).

**One more kind sits outside both layouts: the company.** When the contract names it
(`company: <path>`), that folder is one entity in one fixed place — the organisation as a
whole — with a board, a catalog and tasks like any entity; it is nobody's child, so no
`_index.md` carries its row. It holds projects and collections like a department, but no
departments (see "The company's projects and collections" above). Without the key there is none.

**A department's own files are about the department as a whole.** Its projects and
collections are entities of their own, each with its own `status.md` and `catalog.md`,
so the department's board does not report their state and its catalog does not map
`projects/`. Read the department when the question is about the department; read the
project when it is about the project.

Some scopes are file-shaped rather than folder-shaped: one Markdown file per entity, no
folder, no `status.md`. That is a legitimate shape for a lightweight scope — but such an
entity has no task directory and no state board, so its state has to live in a field
inside the file.
