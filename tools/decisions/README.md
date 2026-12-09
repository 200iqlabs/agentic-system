---
description: One decision, one file — the decision file's format, the two shapes of its id (the series D<n> or a drawn <entity prefix>-D<NNNN>, `id_scheme`), where a decision came from (incident, measurement, direction) and the event it rests on, the register table as a view generated from the files and where each entity's view lies, the commands (migrate, view, check, new, accept, where, adopt, series, carry, decided-by, stage, verify), the guard against hand-written lists of decisions outside decisions/ (registers.py, its baseline, the linter's checks and the hook's warning), where a new decision's number comes from, how a decision is written after a register's migration what a file still in the old (Polish) shape reports and the script that moves it to the new one, what a migration verifies, and which other tools read decisions. Open it before writing a decision into a migrated register, migrating one, merging decisions written on a station still on the old code, or changing a tool that reads decisions.
updated: 2026-10-29
review: after the migration of the architecture register (window of 12.10) and its first week of new decisions on both stations
---

# tools/decisions — one decision, one file; the register as a view

## Why it exists

Since 27.09.2026 a decision has one home — its file, as the core's *Decisions* section has it — and a register table becomes a view generated from the files; consent to an irreversible act is not a decision but an event in the events ledger. Until then the architecture register of one project was one Markdown table of 483 rows and 548 kB that nearly every chat appended to: every new decision a merge-conflict candidate, every read of one decision a filter over half a megabyte.

The tool lives in the root `tools/` and is written against the core's format.

## The decision file

One file per decision in `<entity>/decisions/`, named by a slug of its title — **without the number**, as with tasks: the number is the `id` field, so renumbering a decision that collided between stations never renames its file.

```markdown
---
id: D7
title: "Decyzja ma jeden dom: plik na decyzję (jak w rdzeniu szablonu), a tabela rejestru staje się widokiem…"
status: accepted          # accepted | proposed | superseded | withdrawn — the core's four
date: 2026-09-27
owner: alice              # who is to decide it (an owner id of the task contract); required when proposed, kept after acceptance
decided_by: bob           # only when accepted: who decided it — written by `new` and `accept` from the station's person
origin: incident          # where it came from: incident | measurement | direction — written by `new --origin`
source_event: "REPO-810"  # the event it rests on: an entry of the events ledger, a task's id or a file — `new --origin-event`
implementation: "REPO-822"   # only when accepted: the tasks that carry it out, or why it needs none — written by `carry`
superseded_by: <stem>     # only when superseded: the replacing decision's file name without .md (same folder) or its number (any entity's folder), or a list of both
withdrawn_on: 2026-10-14  # only when withdrawn: the day it stopped holding, YYYY-MM-DD
---

## Decision

**Decyzja ma jeden dom …** (the decision, stated so it can be followed)

## Reason

## Author

## Source
```

Header keys, kinds of origin and section names are English (decision of the third round of English names, 22.10.2026); the text under the headings stays in its own language. The tool reads and writes these names alone — *A file in the old shape*, below, says what it does with a file that still has the Polish ones.

The header carries the core's fields (`title`, `status`, `date`, `superseded_by`, `withdrawn_on`) plus six of ours: `id`, the number every reference uses; `owner`, the person who is to decide it — the field `tools/tasks/checks.py` reads to know whose a finding is, kept after acceptance; `decided_by`, who decided it, which `new --status accepted` and `accept` write from the station's person (`person:` in the station file, or `--decided-by`), so `decided-by` can count the decisions somebody other than the `owner` decided; `origin` and `source_event`, where the decision came from and the event it rests on (*Where a decision came from*, below); and `implementation`, what carries an accepted decision (next section). Two of the core's fields read wider here: `superseded_by` names a successor by its file name, which must lie in the same folder, or by its number, which may lie in any entity's folder — the series of numbers is one for the whole repository, so a department's decision can replace one of another entity; and `withdrawn_on` is the day a `withdrawn` decision stopped holding, the core's fourth status for a decision that stopped holding with no decision to replace it. The sections are Decision, Reason, Author and Source, in the order of `sections` in [`config.yaml`](config.yaml) (the columns of the old register table after the date, which `columns` still names for `migrate`, `adopt` and `view --full`); each is free Markdown, links relative to the file. The template's decisions bridge reads these files as they are.

## The view

The register's file stays where it was and becomes a view: a hand-written intro, then the generated part between `<!-- AUTO:START -->` and `<!-- AUTO:END -->` — one table per id prefix (`D` decisions, `R` the rules written into the register before rules had stores), a row per decision with its number, date, status and title linking to its file — then whatever stood under the old table. Links that tasks and notes already have (`[D7](…/rejestr-decyzji.md)`) keep resolving, and `checks.py` still counts them as carrying the decision.

**The view shows the accepted decisions that bind today's work** — however old: an older decision is not an outdated one. It leaves out, each by its own setting in [`config.yaml`](config.yaml): the decisions that no longer hold (superseded, withdrawn — `closed_rows_in_view`), the open ones (`open_rows_in_view` — nobody accepted them, so they go to a person's list: `list --status open`, the tasks that carry them, the help with tasks) and the accepted ones already carried out (`carried_rows_in_view` — see below). Each table ends with one line saying how many rows it leaves out and how to list them. Nothing is lost: the decision's file keeps everything, and the series register keeps a row for every decision (the git synchronisation needs every number). A settings file without a key keeps those rows, as before.

**Carried out.** A decision whose `implementation` names tasks is carried out when every one of them is done or archived; the mechanism that carries it out says it from then on, so the view stops repeating it. `carried` lists such decisions that `implemented_on` does not mark yet, `carried --apply` writes `implemented_on: <day the last task was closed>` into each header — one line, a pure function of the files, so the view stays a pure function too. `check` names an `implemented_on` that a task no longer agrees with (remove the line to show the decision again). What the tool cannot recognise: a decision whose `implementation` is a reason (a standing rule — it binds) and one without `implementation` at all (older ones: classify them with `carry --by` or `--none`, in portions with the person; a task named only in the decision's text is the task it came from as often as the one that carried it out, so no script decides that).

The view is still long — it holds hundreds of decisions that bind — so an agent does not read it whole: `list` prints the decisions through a filter (`--match`, `--since`, `--status`), and `--lead N` adds the first sentence of each decision's Decision section, so that nobody opens the file to learn what was settled.

**Rows of the view are never written by hand.** A row no decision file backs stops `view` — regenerating would delete it — and `check` reports it. A row in the old table's six-column shape is moved into a file by `adopt`, with the same status reading as the migration; any other unbacked row is turned into a file by hand. One generated row counts as backed although no file holds its number: a row whose title links to an existing decision file — that file was renumbered (the git synchronisation rewrites its `id` and leaves the generated rows alone), and the row comes back regenerated under the new number.

**Where a view lies.** A command naming one register takes its path in `--registry`. The commands that find the views themselves — `view --all`, `check --all`, `stage` and `verify` — take each entity's decisions folder `<entity>/decisions/` and look for its view at `<entity>/<view>`, `view` in [`config.yaml`](config.yaml) (`data/rejestr-decyzji.md`); a decisions folder with no file there (a tool's folder named `decisions`, the template's example entity) has no view and is left alone, and a register not migrated yet, with no AUTO markers, is not a view either. An entity whose decisions get a view — the company and the departments — keeps it in that place.

## Where a decision came from

Where a decision came from (13.10): a decision says where it came from, so that "has its reason passed?" can be asked of it at all. Until then its origin was guessed from words — in the 2026Q3 run audit 269 of 399 decisions came out as a direction by keyword heuristics, and 28 of 31 "incidents" rested on a single word (recommendation Ś5-A).

| Field | What it holds | Written by |
|---|---|---|
| `origin` | one of `origin.kinds` in [`config.yaml`](config.yaml): `incident` — something went wrong; `measurement` — a reading of a measure; `direction` — a direction a person chose | `new --origin` |
| `source_event` | the event it rests on: an entry of the events ledger (`EV-…`), a task's id, or a file of the repository from its root (a measure's file, a note) | `new --origin-event` |

An incident and a measurement name their event (`origin.event_required`); a direction names one only when there is one — a direction has no event, and a made-up reference would be a false one. **`new` asks**: without `--origin` it refuses with the question and the alphabet (exit 2), an incident or a measurement without `--origin-event` likewise, and an event that names nothing — no such ledger entry, no task live or archived with that id, no such file (a task's path resolves on either side of its archiving) — is refused before anything is written (exit 1). **`check` checks**: a decision numbered from `origin.required_from` on in that series (the first number after the synchronisation of 14.10 — the decisions of one station before it were written before the field reached it, and are not filled in backwards; the number lives in [`config.yaml`](config.yaml)) with no origin, a kind outside the alphabet, an incident or a measurement with no event, and an event that names nothing — on every file, older ones too when they carry the field. A missing origin is the check's finding only: `view`, `stage` and the next `new` go on, so the pre-commit hook never stops on it. Where the ledger lies comes from its contract (`events_dir` in `tools/events/schema.yaml`), not from a copy here.

Older decisions are not filled in backwards — a guess on hundreds of files would look certain. The fields live in our format only. What the field cannot do: it does not check that the kind is true — an author can call a direction a measurement — and it does not say whether the reason still holds; that needs a detector over the events ledger.

## An accepted decision nothing carries

What carries an accepted decision is its header's `implementation` field and nothing else: the ids of the tasks that carry it out — `carry <id> --by REPO-822`, which refuses an id no task holds, live or archived — or why it needs none — `carry <id> --none "<reason>"`. Each writes the one header line, replacing what it held, and changes nothing else. A decision is carried from the moment the field names its work, not once that work is done. A link to an accepted decision carries nothing, so a report, a note or a task's progress links decisions freely without hiding one. An accepted decision numbered from `decision_unborne_from` (`tools/tasks/checks.yaml`) on with an empty field, or with a field naming a task nobody has, is a finding of `tools/tasks/checks.py` — in `/today`, for the person in its `owner` field. The finding names the ways to clear it, and the tasks that link the decision, or that it links, as the likely carriers. An open (proposed) decision is still carried by a link from a live task — the core's rule, unchanged.

## The series register

One series of numbers covers the whole repository — the company, its departments and projects. Every decision of every folder whose view lies at `view` (from the settings) is listed in one generated file, `series_register` (`registry/decisions/_index.md`): a row per decision with its number, date, entity, status and title linking to its file. The git synchronisation reads its rows as the register of the `D` and `R` counters (`tools/sync-git/config.yaml`), and the company's tool of decision numbers counts them, so a decision of the company and one of a department never take the same number unnoticed. `new` brings it in step before it counts and again after it writes; `view --all` regenerates it, `check --all` and `series --check` say when it is behind; one number in two decision files stops it. Nobody edits it by hand. The pre-commit hook (`stage`) regenerates it with the views whenever a commit touches a view's decision files or the register itself — from every view and decision file the index holds, so a decision file committed without `new` still lands in it — and `verify`, which the check of indexes left unrecomputed runs, names it when a commit left it behind or without it.

## Commands

```bash
tools/py tools/decisions/decisions.py migrate --registry <view> [--dry-run]   # a table register → files + view
tools/py tools/decisions/decisions.py view    --registry <view>               # regenerate the tables
tools/py tools/decisions/decisions.py view    --registry <view> --full --stdout   # the old table's shape, from the files
tools/py tools/decisions/decisions.py view    --all                           # every view, in place
tools/py tools/decisions/decisions.py check   --registry <view>               # malformed files, stale view, unbacked rows, successors no decision holds
tools/py tools/decisions/decisions.py check   --all                           # the same for every view
tools/py tools/decisions/decisions.py new     --registry <view> --title "…" --origin incident|measurement|direction [--origin-event EV-…|REPO-…|<path>] [--status proposed --owner ID] [--section NAME=TEXT]… [--prefix R]
tools/py tools/decisions/decisions.py where   --registry <view> D7          # the file of an id
tools/py tools/decisions/decisions.py list    --registry <view> [--status binding|carried|open|closed|live|all|accepted|proposed|superseded|withdrawn] [--match "words"] [--since YYYY-MM-DD] [--limit N] [--count] [--lead N]   # decisions through a filter, one line each; `binding` (default) is what the view shows
tools/py tools/decisions/decisions.py list    --all --match "words"            # the same over every view (the entity before the title)
tools/py tools/decisions/decisions.py carried [--apply]                           # accepted decisions whose tasks are all done → `implemented_on`
tools/py tools/decisions/decisions.py adopt   --registry <view> [--dry-run]   # hand-written old-shape rows → files
tools/py tools/decisions/decisions.py series  [--check]                        # regenerate the series register (or say whether it is behind)
tools/py tools/decisions/decisions.py carry   D7 --by REPO-822       # the tasks that carry an accepted decision out, into its header
tools/py tools/decisions/decisions.py carry   D7 --none "<reason>"           # an accepted decision needs no task to carry it — the reason into its header
tools/py tools/decisions/decisions.py accept  --registry <view> D9 [--decided-by ID]   # a proposed decision becomes accepted; who decided it into its header
tools/py tools/decisions/decisions.py decided-by [--since YYYY-MM-DD] [--json] # accepted decisions somebody other than their owner decided, per owner
tools/py tools/decisions/decisions.py stage                                   # the pre-commit hook's mode
tools/py tools/decisions/decisions.py verify  [--ref HEAD]                    # the views a commit left unrecomputed
```

`--registry` is the view's path from the root, because the project carrying a register can move (projects move into departments on 12.10); `--decisions` overrides the default folder, `decisions/` beside the register's folder. `new` refuses on a register that is not a view yet: until the migration a decision is a row of the table, written as before.

`stage` regenerates, from what the commit holds (the git index), the view of every decisions folder the commit touches — by a decision file or by the view itself — and stages the views that changed, with the series register. Both come from one snapshot of every view and decision file the index holds, not only the folders the commit touches: the series counts them all, and a successor named by number may lie in another entity's folder, so a view comes out of the snapshot exactly as it does from the same files in the working tree; `verify` reads the same full snapshot of its commit. Then it regenerates the same files in the working tree for the eye and stages nothing of that, so a decision file another session has not committed shows in the working tree's view and goes into the commit with that session's file. It never blocks the commit: a view it cannot regenerate (a malformed file, a row no file backs) is named on stderr and left as the commit holds it. `verify` regenerates the views of a commit from what that commit holds, writes nothing, and prints the views that would change, and the series register when it is behind them or missing — exit 0 none, 1 some, 2 the commit could not be read. Both borrow the task registry generator's git helpers (`template/tools/tasks/regen.py`), as the catalogs' hook does.

**The number comes from the tool of decision numbers** — [`tools/decision-number/`](../decision-number/decision_number.py). One count for everybody (09.10): the largest number of the series in the view in the working tree, in HEAD and on `origin/main` as last fetched, and in the decision files of the folder — a file the view does not show yet still holds its number — plus one. It fetches nothing; a number another station took after the last fetch is renumbered by the git synchronisation. `new` prints the tool's warning when a source could not be read. To see the number without writing a decision: `tools/py tools/decision-number/decision_number.py` (`--series reguly-rejestru-decyzji` for R). Until 09.10 this tool had a `next` command of its own, counting the same places a second time. Under `id_scheme: entity-random` the same tool draws the id instead (*Two shapes of an id*, below).

## Two shapes of an id — the series or a drawn id

Drawn ids (25.10): a repository whose settings say `id_scheme: entity-random` ([`config.yaml`](config.yaml)) gives a new decision `<entity prefix>-D<NNNN>` — the company's `org-` or a department's own prefix, then `D` and four digits — instead of the next number of one series. `sequential`, the default when the key is absent, is the series `D<n>`: this repository keeps it; a repository made from the foundation starts with `entity-random` (its starting configuration `tools/_client/tools/decisions/config.yaml`, on the update's `keep` list, so an update never switches it back).

- **The prefix** is the one a task born in the same entity carries — the entity is the folder that holds the `decisions/` the decision goes to: the company's `prefix` in its `company.yaml`, a department's in its `box.yaml`, a project's and a collection entity's from its department, `registry` (decisions of no entity, `registry/decisions/`) from the task contract's `foundation_prefix`. The answer is [`tools/tasks/id_alloc.py`](../tasks/id_alloc.py) `entity_prefix`, one for tasks and decisions; an entity with no prefix is refused with the file to fill in, and nothing is written. The prefix says where the decision was born and never changes when the decision moves.
- **The number** NNNN is drawn from 1000–9999 (id_alloc's range and generator) by `decision_number.py --entity <entity folder>` — `new` passes its folder's entity through `draw_for` — and taken only when no copy of the series register (working tree, HEAD, origin as last fetched — the rows the sync declaration's `drawn_entry` reads) and no `id:` of a decision file in any `decisions/` folder holds it; a taken one is drawn again. Nothing is fetched: an id another station took after the last fetch meets ours at the sync, which keeps origin's and gives ours a new draw in the same prefix ([`tools/sync-git/counters.py`](../sync-git/counters.py), `drawn_entry` and `drawn_reference` in its declaration). Only the `D` series is drawn; `--prefix R` is refused.
- **Both shapes are read whatever the scheme**: `id_re` takes `D<n>`, `R<n>` and `<prefix>-D<NNNN>` (group 1 the series letter, group 2 the number); `superseded_by`, `carry`, `accept`, `where` take either; a view lists the series by number, then the drawn ids by date and id, since a drawn number says nothing of when the decision was taken; every drawn decision carries its `origin`, whatever `required_from` says. The tools that read a decision id without this module carry the drawn shape as a copy of `DRAWN_DECISION_SHAPE` — the copies' list and the test that holds them to it are in `tests/test_decisions.py` (`test_the_copies_of_the_drawn_shape_keep_to_it`).
- **The command line of the tool of decision numbers** follows the scheme: under `entity-random` it refuses to print a `D<n>` without `--entity` (that number would be wrong there), and under `sequential` it refuses `--entity`. `new` draws by itself.

| Exit code | Meaning |
|---|---|
| 0 | done; for `check`, nothing to report |
| 1 | refused (the message says why), or `check` found something |
| 2 | the command or the settings cannot be used |

## Writing a decision after the migration

1. Right before the commit: `new --registry <view> --title "…" --origin <kind>` (an incident or a measurement adds `--origin-event`) — it takes the next number from the tool of decision numbers (`tools/decision-number/`), or under `id_scheme: entity-random` a drawn id, writes the file and regenerates the view, and prints the file's path, then `<id> written to <path>`.
2. Fill the sections Decision, Reason, Author and Source in that file. An accepted decision gets what carries it: `carry <id> --by <task>` once the task exists, or `carry <id> --none "<reason>"`.
3. Commit the decision file. Block 20 of the pre-commit hook regenerates the view and the series register from what the commit holds and puts them into the same commit (`stage`), so a forgotten `view` costs nothing; `view --registry <view>` still regenerates it by hand where the hook does not run — a commit with `--no-verify`, a station without the hook, the sync's worktree.


A decision that changes an earlier one is a new file; the earlier one gets `status: superseded` and `superseded_by` (the core's *Decisions*) — the new file's name when both lie in one folder, or the new decision's number, which is how a decision is superseded across entities: the view links the successor's file wherever it lies, the series register shows its number, and `check` reports a number no decision file of the series holds. A decision that stops holding with no decision to replace it gets `status: withdrawn` and `withdrawn_on`, the day it stopped holding, and its text says why and who withdrew it (the core's *Decisions*); the view and the series register show it as „wycofana” with that day, and `carry` no longer takes it. A collision of numbers between stations is settled by the git synchronisation as before — the view's rows are the register its counter reads — after which `check` says whether `view` has to run again.

## Migrating a register

`migrate` reads the table under the header row named by `columns`, settles each row's status, writes one file per row and rewrites the register as the view. Statuses: a row is `accepted` unless the migration settings (a YAML file passed as `--migration`, written for the register being migrated; keys `proposed`, `superseded`, `partial` and `intro`, the hand-written part of the view above the table) list it as `proposed` (the owner read from the row the way `checks.py` reads it), `superseded` (with the replacing ids) or `partial` (replaced in part, so it stays accepted). The script flags every row whose author column says it waits for a decision and every row that says it was replaced, and **refuses while a flagged row is listed nowhere or a listed row is not flagged** — a row written after the settings were made stops the migration until somebody classifies it.

Nothing is written before every file has been rendered, read back and turned into a row identical to the one it came from; relative links are rewritten for the new folder and back. The run on a copy of the architecture register on 08.10: 483 files (473 accepted, 5 proposed, 5 superseded), every row reproduced, 531 links all resolving, the view 548 kB → 115 kB; `checks.py` reports the same open decisions from the files as from the table; the linter, with `decisions` added to `catalog_exclude_dirs`, reports exactly what it reported before. The steps and the checklist of the window: the task file, *Migracja 12.10*.

## Hand-written lists of decisions — the guard

Since 15.10 a decision exists only as a file: the lists of decisions kept by hand elsewhere — a meeting note's section, a table of settlements in a `data/` note, a month's comment — stay as history and move to files one decision at a time, when work rests on one (the company's rule `decyzja-ze-starego-spisu-do-pliku-przy-okazji`), and no new one is started. `registers.py` beside this file finds such lists and guards the line:

```bash
tools/py tools/decisions/registers.py lint                      # the linter's external check `decision-registers`
tools/py tools/decisions/registers.py staged                    # what the staged commit adds — block 22 of the pre-commit hook
tools/py tools/decisions/registers.py scan [--zones all] [--json FILE]
tools/py tools/decisions/registers.py baseline [--write] [--accept PATH …]
```

- **What counts** is in the module's docstring: a table with a decision column beside a date or an author, a section whose heading names a register of decisions, with at least two entries that link no decision file. An entry that links its file (`[D<n>](…/decisions/<file>.md)`) or a number of the series is a reference, and a list of references is an index, not a register — so a meeting note whose entries link their files passes.
- **The baseline** — `known-registers.yaml`, generated — lists the paths that held such lists on 15.10 with the number of their entries. The linter reports a list in a path the baseline does not name, and a listed one that grew past its number, as an ERROR: the sync stops the push of the session that wrote it, and nobody else's. A listed path where no list stands any more is a WARN until `baseline --write` drops it.
- **`baseline --write`** lowers numbers and drops what is gone, and takes a new path or a higher number only for the paths named with `--accept` — an old list moved with `git mv`, a list a person decided to keep. Accepting is that person's decision, never a side effect of regenerating the file.
- **The hook** (`staged`, block 22) compares each Markdown file of the commit with its version in HEAD, renames followed, and warns about every list that gained entries; it never halts the commit — the list of checks that may halt is unchanged, and whether it should halt is decided after two weeks of the measure in the department's measures register.
- **Scope of the first phase**: `tasks/` and `outputs/` stay out (`scan --zones all` shows them); so do the files that describe the mechanism (`tools/`, `skills/`, `extensions/`, `template/`), templates and files of questions, laid-aside and generated material, and the decision folders themselves.

`check --all --lint` prints the problems of every view and of the series register as the linter's findings — the external check `decision-views`, at zero problems on 15.10; before, only the sync ran `check --all` after a renumbering. Both external checks enter the linter's configuration (`tools/context-lint/config.yaml`).

## Who reads decisions

| Reader | What it reads | At the migration |
|---|---|---|
| the pre-commit hook, block 20 (`tools/hooks/pre-commit`) | a staged `decisions/*.md` file triggers `stage`, which finds the folder's view itself | nothing: since 12.10 |
| `tools/tasks/checks.py` — open decisions no task carries, and accepted ones whose `implementation` names no work | decision files in every entity's `decisions/`; registers declared in `tools/tasks/checks.yaml` | the register's entry goes (`decision_registers: []`); a link whose text is the file's `id` carries an open decision, as it carried the row; an accepted one is carried by its header's `implementation` alone |
| `tools/sync-git/` — renumbering after a collision | `^\| D<n> \|` rows of the series register (`registry/decisions/_index.md`; before, the architecture register), and `^\| <prefix>-D<NNNN> \|` rows of drawn ids (`drawn_entry`) — a collided drawn id gets a new draw in its prefix | the view keeps such rows; a renumbering rewrites the decision file's `id` like any other reference and leaves the view's generated rows alone, so after it run `check --all`, and `view --all` when it asks — the old row links to the renumbered file, so `view` regenerates it instead of refusing |
| the tool of decision numbers (`tools/decision-number/`) | rows of the register in the working tree, HEAD and origin; decision files beside it; under `entity-random` the drawn ids of both, and `id_scheme` from this tool's settings | nothing: the files are read since 09.10, and the register's path comes from the sync tool's declaration |
| the template's decisions bridge | `status: accepted` files of the folders a target names | no target names the architecture project, so nothing is carried |
| the linter | `catalog_exclude_dirs` — `decisions/` is mapped as a folder (the core) | add `decisions` to the list in `tools/context-lint/config.yaml` |
| the linter's external checks `decision-registers` and `decision-views` (since 15.10) | hand-written lists of decisions outside `decisions/` against `known-registers.yaml` (`registers.py lint`); every view and the series register (`check --all --lint`) | nothing: both came after the migration |
| the pre-commit hook, block 22 (`tools/hooks/pre-commit`) | the staged Markdown files against HEAD (`registers.py staged`) — a warning, never a halt | nothing: since 15.10 |

## Tests

```bash
tools/py -m unittest tools/decisions/tests/test_decisions.py
tools/py -m unittest tools/decisions/tests/test_sync_collision.py   # two stations, one number, the sync
tools/py -m unittest tools/decisions/tests/test_registers.py        # the guard against hand-written lists
```

`test_registers.py` (15.10) checks the detector on a meeting note with plain entries and with links, a dated table, a verdict column, a section of questions, a code block and a generated view; the scope of the first phase; the hook's comparison — a new list and an added entry reported, a reworded entry and an entry turned into a link passing; and, in a throwaway repository, that the first baseline takes everything and the linter is clean, that a new and a grown list are ERRORs and a gone one a WARN, that `baseline --write` takes a new path only with `--accept`, and that `staged` passes a rename and warns about an added entry. The hook's block itself: `tools/hooks/test_decision_registers_block.py`.

`test_sync_collision.py` simulates a collision between stations end to end: one origin and two clones in a throwaway folder, the real tools of decisions, decision numbers and the git synchronisation. Both stations write a decision with `new` before seeing each other's, so both take D4; the second station then runs the mechanical steps of the sync skill — the forecast of collisions, the merge, the view's conflict resolved from origin's side (`resolve.py auto`), `counters.py plan` and `rewrite --apply`, `view --all`, the final checks — and the test checks that origin's decision keeps D4, ours becomes D5 in its file and in the note that cites it, the view shows both, and the first station, pulling the result, finds the views in step and D6 as the next number. Its second case runs the same steps on a repository with `id_scheme: entity-random`: both stations write the same drawn id in the company, origin's keeps it, ours gets a new draw `org-D<NNNN>` — the same in `plan` and in `rewrite --apply` — in its file and its note, the view and the series register show both, and the first station's `decision_number.py --entity company` draws an id neither holds. Not covered: two decisions with the same title (their files would collide by name — an add/add conflict a person resolves by renaming one) and the sync's worktree and merge drivers, which change nothing for the view.

Since 14.10 the origin too: `new` without `--origin`, with a kind outside the alphabet, and an incident or a measurement without its event are refused and write nothing; an event that names nothing — a task no file holds, a ledger entry nobody wrote, a missing file, a path outside the root, a decision's number — is refused before anything is written; an event in the ledger, a task's id, a measure's file and a task's path from before its archiving are written into the header and `check` is clean; `check` names a decision from `required_from` on with no origin, a kind outside the alphabet, an incident with no event, an event that names nothing and an event with no origin, and checks a value below the threshold too; and a missing origin stops neither `view` nor the next `new`. On Windows the six tests of `stage` and `verify` end in an error when their throwaway git repository is removed (git's objects are read-only there); the tests themselves pass.

Each test builds a throwaway root with a small register in the architecture register's shape and checks what a person relies on: the files reproduce the table row for row, statuses and owners come out as classified, links move and come back, a row nobody classified stops the migration, a hand-written row stops `view` and `adopt` moves it into a file, and `new` refuses before the migration. Since 12.10 also: `--all` finds a renumbered decision and regenerates its view, and leaves a folder with no view alone; and, in a git repository, `stage` regenerates the view from the index only — another session's decision file and its edit of the intro stay out of the commit — never blocks the commit nor drops a hand-written row, while `verify` names the view a commit without the hook left stale and is clean after `stage`. Since 14.10 also: a decision superseded by a list mixing a file name of its folder and a number of another entity links both in the view and shows both numbers in the series register; a number no decision of the series holds is reported by `check --all` and `check --registry` while the view still regenerates; a file name not in the folder is still reported; a withdrawn decision shows „wycofana” with its `withdrawn_on`, is not carried, and is a problem without that day or with a day not in YYYY-MM-DD; and `stage` gives a view whose successor lies in another entity the same link in the commit as in the working tree, after which `verify` is clean. Since 25.10 also (`DrawnIdTest`): `id_re` takes both shapes and nothing else; under `entity-random` `new` draws `org-D…` in the company, `alpha-D…` in a department and its project (drawn again when the department holds the number), `sa-D…` in `registry/decisions/`; an id a file holds is drawn again; an entity with no prefix is refused and nothing is written; only the D series is drawn; an unknown scheme is unusable; the view lists the series, then drawn ids by date; a drawn decision without `origin` is reported; a successor named by another entity's drawn id links to its file; under `sequential` a drawn id does not move the series to the number after it; and every copy of the drawn shape matches `DRAWN_DECISION_SHAPE`.
