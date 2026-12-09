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
    box.yaml           # the marker: what makes this folder a department, and what it holds
    status.md          # state of the department as a whole — not of its projects
    status_archive.md  # closed rows aged out of status.md — do NOT read unless asked
    catalog.md         # map of the department's own files — projects/ is not in it
    _index.md          # one row per project in projects/
    data/  deliverables/  output/  archive/  communication/  tasks/  decisions/
                       # the same as in any entity, for the department's own work
    skills/            # optional — <prefix>-<name>/SKILL.md: the department's own skills, one
                       # folder each — see "The department's skills" below
    extensions/        # optional — <skill-name>.md: the department's content for a
                       # foundation skill (AGENTS.md → "Foundation Skills and Company Content")
    tools/             # optional — the department's own scripts, one folder per tool
    projects/
      <PROJECT>/       # a project — see "Project" below
    <COLLECTION>/      # only if box.yaml declares it — see "Collections" below
      _index.md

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
# processes:              # optional — the department's processes, kebab-case, one per process
#   - outreach
#   - closing
# collections:            # only what the department keeps as entities besides projects
#   customers:
#     shape: folder       # one directory per entity, the full entity layout
#     anchor: customer.md # the anchor file each such entity carries
#   prospects:
#     shape: file         # one Markdown file per entity
```

**Projects are never listed here.** They are always at `projects/<PROJECT>/`, the same
in every department, so the folders already are the list — a second one in the marker
would drift with the first new project. What the marker declares is only what a tool
could not know otherwise: which other directories hold entities, and in what shape.

**`processes` names the department's processes** — sequences of work it runs as one, with several skills taking part, such as the stages of a sales funnel. The names shape the names of its skills: a skill of a process is called `<prefix>-<process>-<work>` and takes the process as its area of responsibility, so a script can tell a process word in a skill's name from a work word. The standard, and the warning the skill validator gives when a skill's name and area disagree with this list, are in the skill creator's contract (`skills/sa-skill-creator/contract.md`, part 2). A department that lists no processes simply has none for the check.

A marker the tools cannot use is a lint ERROR (`layout`), never a silent skip: an
unreadable file, a collection with a shape other than `folder` or `file`, or a `name`
different from the folder name. A skipped department would hide every entity in it.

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
root (`context/projects/<PROJECT>/` and the like).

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
