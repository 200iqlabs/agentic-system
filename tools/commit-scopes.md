---
description: The commit scopes every repository made from this template shares — the foundation's system scopes, one row each, with the paths each covers. Open it to choose the scope of a change outside every entity; a repository's own entities and its own system scopes are in its own rules.
updated: 2026-11-01
review: when the template starts or stops shipping a folder, and when a scope here changes meaning
---

# Commit scopes of the foundation

The rules core (`AGENTS.md` → *Commit Convention*) sets the format of a commit message and the rule that an entity's scope is its folder name. This file holds what every repository made from the template shares besides: the **system scopes** — the scopes of changes outside every entity — of the things the template ships.

It lives apart from the core on purpose. The table changes only when what the template ships changes, while the core changes often; a tool that derives a scope from paths reads this table, and with the table inside the core every edit of the core would be an edit of that tool's input. It lives under `tools/` so that every update of the template brings the current table, the same way it brings the tools the table describes.

## The table

Paths are relative to the root of the repository made from the template. A path takes the scope of the row whose folder or file is the longest prefix of it, so the narrower row wins — an entity's own `tasks/` takes the entity's scope, not `tasks`.

| Scope | Covers |
|---|---|
| `tools` | `tools/` — the foundation's tools and their configuration; every update of the template writes there |
| `skills` | `skills/` — the foundation's skills; every update of the template writes there. A skill of a department or of the company lies in that layer's folder and takes its scope |
| `tasks` | `registry/task-index.md` — the generated index of all tasks, the file `index_path` names in the task contract, which the pre-commit hook rewrites in every commit that changes a task anywhere. **A task takes its entity's scope**, not `tasks` — a task of the company (`company/tasks/`) takes the company's. The foundation keeps no tasks of its own |
| `registry` | `registry/` — the foundation's records besides the task index: the series register of decisions (`registry/decisions/`) |
| `repo` | `.gitignore`, `.gitattributes`, `.mcp.json`, `.github/`, `.claude/`, `.cursor/`, `.agents/`, `AGENTS.md`, `CLAUDE.md`, `FOUNDATION.md`, `IDENTITY.md`, `README.md` — the repository's configuration: ignored files, line endings, MCP servers, CI, the settings of the harness and of the editors, and the root files carrying the main rules file and the rules core it imports |
| `fundament` | `rules.yaml`, `rules.archive.yaml`, `placement.yaml`, `.foundation/` — the foundation's own data at the root, which a deployment does not change in its ordinary work: the foundation's store of rules and its archive of refused and withdrawn rules, its placement rules, and the record of the installed release an update of the template writes (`.foundation/manifest.yaml`). The name is the same in Polish and in English. The boundary with `repo` is one question: does a deployment change the file in its ordinary work? No — `fundament`; yes — `repo`. The company's and a department's own stores of rules and placement rules lie in their folders and take their scopes |
| `state` | `state/` — the state of runs of skills and processes kept in the repository, one file per run (`state/<process>/…`), written through the state tool (`tools/state/`); the tool itself takes `tools` |
| `outputs` | `outputs/` — analyses and working documents of advisory agents (the core's *Outputs*). **The scope has two members: the scope the analysis comes from, and the word `outputs`** — `docs(<SCOPE>,outputs): …`; an analysis that comes from no scope of these tables has `outputs` alone. A filter on the scope of origin then shows an entity together with its analyses, and `git log --grep='outputs)'` shows every analysis. The name of a domain subfolder (`business`, `legal` …) is not a scope |
| `lessons` | a skill's lesson bank, when a commit changes the bank alone. Where the bank lies depends on whose skill it is: a **foundation skill** keeps its bank in `lessons/<skill>.yaml` at the repository root, because every update of the template overwrites the files of its folder; any other skill — a department's, the company's, the repository's own — keeps its bank in `lessons.yaml` beside its `SKILL.md`, so the bank travels with the skill. **The scope has two members: the scope in whose work the lesson arose, and the word `lessons`** — `docs(<SCOPE>,lessons): …`; a lesson that arose in the work of no scope of these tables has `lessons` alone, and `git log --grep='lessons)'` shows everything the skills learned. A commit that changes a skill together with its bank (a lesson folded into the skill's text) takes the skill's scope |
| `apps` | an entity's app — a page a person comes back to, usually written by a generator. Every entity keeps its apps in `apps/` directly in its own folder, a department, a project, a collection entity and the company alike: the page `index.html` and its `README.md`. **The scope has two members: the scope of the entity the app lies in, and the word `apps`** — `docs(<SCOPE>,apps): …`; `git log --grep='apps)'` shows every app, and `git log --grep='(<SCOPE>'` the entity together with its apps. The row holds for an entity that has no app yet, so no table lists the folders one by one. The generator that writes a page is committed with the scope of the folder the generator lies in, not `apps` |

## A repository's own scopes

A repository made from the template keeps in its own rules — its `AGENTS.md`, or the part of its rules that file imports — a table of its entities, one row each, the folder name being the scope, and a table of the system scopes only it has. It does not repeat a row of this table. The company's projects and collection entities (`company/projects/<PROJECT>/`, `company/<COLLECTION>/<ENTITY>/`) are entities like a department's: each gets a row of its own, written when the entity is created and before the scope tool is asked. Without it the tool asks for the row of a project; the first entity of a collection it cannot tell from the company's own files, since it reads only the tables, so that row comes first too. A row of its own may name a scope of this table only to add paths of its own to it — a submodule of skills to `skills`, say — and never takes a path away from a row here or gives it another scope.

Some paths have no row, because their scope depends on the work: the department root's index (`departments/_index.md`) is committed with the scope of the department whose row it changes.

A thing the template does not ship yet keeps its scope in the repository's own rules; its row moves here in the same change that brings the thing into the template.

*Exception path:* a path that a row here and a row of the repository's own cover equally with different scopes — ask which scope it takes and propose the change that removes the overlap; do not pick one. A path no row of either table covers gets no invented or borrowed scope — ask, and propose the row that would cover it.
