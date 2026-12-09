---
description: The full rules of the task registry — where a task lives, the header, a task that comes back, the window a task is current in, a task a system carries out, what is generated, tasks handed to another repository, the /today report and the view — moved here from the rules core; open it when the skill's mode or a task file needs the detail
updated: 2026-11-15
review: when the task contract (tools/tasks/schema.yaml) or the registry tools change
---
# The task registry — the full rules

The rules core (`FOUNDATION.md` → *Task Registry*) keeps the short form of these rules, each with its reason; this file holds the procedures and the reasoning behind them, moved out in the first stage of the core's budget. The skill [`sa-tasks`](SKILL.md) reads it for every mode that needs the detail. Where this file and the core differ, the core's wording of the rule governs and this file is the one to correct.

## Task Registry

A task is a **file**, not a row in a table. The registry lives in the repository and is
the only place a task exists.

*Exception path:* work written down outside the registry — a checkbox in a `data/` file, a
promise in a message — becomes a task file with no `start` and no invented `due`, and you
say that you created it; whose it is unclear — ask for the owner first, since `owner` is
required and not yours to guess.

### Where a task lives

```
company/tasks/<slug>.md                                      ← the company as a whole (when the contract declares it)
departments/<DEPT>/tasks/<slug>.md                           ← the department as a whole
departments/<DEPT>/projects/<PROJECT>/tasks/<slug>.md        ← one of its projects
departments/<DEPT>/<COLLECTION>/<ENTITY>/tasks/<slug>.md     ← a folder-shaped collection entity
projects/<PROJECT>/tasks/<slug>.md                           ← flat layout: an entity under a scope root
```

Every entity owns exactly one `tasks/`, directly inside it; a `tasks/` anywhere else is
reported by the generator and not indexed. **A task goes to the most specific entity it
belongs to**: work on one project lives in that project, not in its department — each
board's `AUTO` section shows its own entity's tasks and no one else's, so a project task
filed with the department is missing from the board somebody opens to work on the
project.

**Choosing the home is yours, narrowest first**: the project or collection entity the work
is about, then its department, then the company — the last home. The foundation keeps no
tasks of its own; a repository whose contract declares no
company has no home for a task that fits no entity, so declare one first.

The generated index of the tasks is the file `index_path` in the contract names —
`registry/task-index.md` here; without the key, `_index.md` in the folder `registry_path`
names, as in the template. Nothing is wired to one folder name: a repository whose knowledge sits
under `departments/` can keep its index anywhere.

**The entity follows from the path.** The header has no field naming the entity — it
would be a second copy of what the file's location already says, and would drift on the
first `git mv`. Moving a task between entities is a `git mv`, with no edit to the
content.

File-shaped scopes have **no** `tasks/` directory — work concerning such an entity
belongs to the registry of whichever project runs it.

`tasks/_archive/` holds tasks that are closed and archived. **Do NOT read** — the same rule as for `archive/`, `output/` and `communication/`. Keep it **indefinitely** (it is plain text, and "what did we close in April" is a real question), but reach for it only when the user explicitly asks about closing history. Moving `done` tasks into `_archive/` happens **right after a commit, automatically and without asking**, for the entities that commit touched — the decision was made when the task was marked `done`, and asking again is an empty click. The close pass of the post-commit hook does it (`tools/tasks/close.py`), with the successor of a recurring task, the repointed links and the board's closed row, in a commit of its own; a task whose file has uncommitted changes waits for the next commit, and entities the commit did not touch are left alone. Whether an archived task carries knowledge for the knowledge layer is the one judgement in it: the pass asks the agent that made the commit, and `close.py knowledge-task` opens the task of carrying it.

**One way in without being asked: a link that leads nowhere.** A dead link to a task
almost always means the task was archived — open the same file name in `tasks/_archive/`
next to where the link points; when the archive also holds `<name>-<id>.md` (a task archived after its name was taken there), the plain name may be another task: resolve the id the link's sentence gives with `tools/py tools/tasks/index_query.py --id <id>`, and with no id there, tell the files apart by content. That is following one reference, not browsing the archive.
The link itself is a leftover, since archiving repoints links on its own; repair it the
way `Session Hygiene` describes.

The filename is a kebab-case slug of the title, with no date prefix and no number — except the successor of a recurring task, whose name ends in the cycle suffix `tools/tasks/successor.py` gives it (`SUFFIX_RE`), so that the occurrences of one series do not share a file name. In `_archive/` a name already taken by an older task becomes `<name>-<id>.md` (`tools/tasks/close.py`). The slug makes the file findable by a human; it does **not** identify the task.

**The identifier is the `id` field.** It is allocated once and never changes — not when
the title changes, not on a `git mv` between entities, not on archiving, and numbers are
never reused. The path cannot do that job: it changes the moment a task moves, and it
means nothing at all to a session working in a different repository. So the id is what
you quote when referring to a task — in a prompt, in a message, in a report.

How a new id is made is the task contract's `id_scheme`; both shapes stay valid
whatever it says, so an id already handed out never changes:

- `sequential` (the default, no key): `<id_prefix>-<number>`, the prefix differing per
  repository, which is what lets two registries hand work to each other without their
  numbers colliding. Allocation is `max(number) + 1` across every task of the series,
  `_archive/` included: `tools/py tools/tasks/regen.py --next-id`. There is no counter file —
  a counter would be a merge-conflict magnet in a repository worked on from several sessions
  at once.
- `entity-random`: `<entity prefix>-NNNN` — the prefix of the entity the task is born in (the
  company's `prefix` in its `company.yaml`, a department's in its `box.yaml` (`number_prefix` when it has one, else `prefix`), a project's or a
  collection entity's that of its department), NNNN drawn from 1000–9999 until no task holds
  it, live or archived, here or on the origin's main branch as last fetched:
  `tools/py tools/tasks/regen.py --next-id --entity <entity folder | company>`. An entity with no
  prefix is refused with the file to fill in. The prefix records where the task was born and
  stays when the task moves. A rare collision between stations is drawn again in the same
  prefix by the reservation or by synchronisation.

*Exception path:* work that belongs to two projects — one task per project, joined by the
group field, when the work splits; when it does not, file it once with the nearest entity
holding both (their department or the company). A dead link not found
in `tasks/_archive/` either goes to the relink check, not to a search of the archive.

### Header

```yaml
---
id: REPO-142            # allocated once, never changed
title: "Inventory the export — what the outgoing file carries"   # always quoted
owner: alice            # values come from schema.yaml
status: todo            # todo | open | blocked | done
priority: high          # urgent | high | normal | low
created: 2026-08-04
start: 2026-08-06       # optional — the day it was picked up
due: 2026-08-14         # optional
blocked_by:             # required when status: blocked — who or what
group: compliance-o1    # optional — groups tasks across entities
source:                 # optional — URL, file, meeting
repeat: monthly         # optional — the cadence of a recurring task
executor:               # optional — the system carrying the work out; values from schema.yaml
closed:                 # required when status: done
---
```

Required: `id`, `title`, `owner`, `status`, `priority`, `created`. The rest is optional,
with two conditions: `blocked` without `blocked_by`, and `done` without `closed`, are
lint errors.

*Exception path:* a value the contract does not list — an owner, a priority, a fifth
status — is neither written nor added to `tools/tasks/schema.yaml` on your own: ask, and
propose the schema change if the value is really needed. A priority nobody gave is
`normal`, and you say so.

### A task that comes back

`repeat` declares a cadence — `monthly`, `quarterly`, `yearly`. **The field schedules
nothing in time**; there is no timer behind it. What it does is survive to the moment the
task is archived, where **the successor is created on its own, without asking**:
`tools/tasks/successor.py` writes it next to the closed task — same title, owner, priority
and group, a fresh id, `status: todo`, empty `start`, the body carried over with its
checkboxes cleared — and the closed one stays closed. There is nothing to ask: the work
was ordered when the recurrence was declared, not discovered at closing.

Two limits keep the series honest. **The next occurrence never starts while the previous
one is open** — a successor is written only from a `done` task, and not at all while the
series already has a live occurrence. **A late closing gives exactly one successor**, due
in the first cycle that has not already passed at closing — never one task per missed
cycle; a missed occurrence that still matters is opened by hand. A cadence the tool does
not know is an error there, which is the only place a misspelt `repeat` is ever caught.

The field exists because the alternative does not work. A recurrence written as a sentence inside
the task ("monthly — on closing, open the next one") is read by whoever closes that task,
and only then; a session in another repository closes it without ever opening the body,
and the ritual here has no field to look at. What follows is not an error anybody sees:
the occurrence is simply never created, and **a task that does not exist appears in no
report** — not as overdue, not as blocked, not as silence. Recurrence therefore has to be
data on the task, not prose inside it.

`status` has a **closed list of four values** matching the `status.md` legend: `todo`
(⚪), `open` (🟡), `blocked` (🔴), `done` (🟢). There is no fifth state.

The title lives only in the `title` field — never repeated as an `# H1`, so the
generator reads one format. Everything after the header is free-form: context, the
definition of done, links.

The allowed values, the field names, and where task directories may live are **not
repeated in this file** — they live in `tools/tasks/schema.yaml`, which both the
generator and the linter read. Change them there.

*Exception path:* the series itself ends — the arrangement behind it is over, the user says
"this was the last one" — clear `repeat` before the task is archived, so no successor is
written. Unsure whether it ends — keep `repeat`, let the successor come, and ask: a spare
task is closed in one line, a missing one is seen by nobody.

### The window a task is current in

Whether a task is **current** is answered by two dates in the task's own header, and by
nothing else. There is no list of what is in play, so there is nothing to keep in step
with anything.

| `start` | `due` | What it means |
|---|---|---|
| set, not in the future | set, not in the past | current — you are inside the window |
| set, not in the future | empty | current, open-ended, until the task is `done` |
| **set, in the future** | any | **taken on, from that day** — not current yet, and shown nowhere until it arrives |
| empty | set | not picked up yet; it will still go overdue when the date passes |
| empty | empty | live and indexed, but current for nobody |

**Picking a task up is writing a date into `start`** — today's, if you are starting now.
That is the whole ritual, and it is deliberately not "and also invent a due date": a
deadline nobody will enforce makes every other deadline mean less, and the overdue
section stops being worth reading. A task with `start` and no `due` stays current until
it is closed.

**A `start` in the future is a plan, and plans are allowed.** Writing next Monday's date
says "I am taking this on from Monday"; until Monday the task appears in no section of
the report, and on Monday it appears without anybody having to remember. That is the
point — the alternative, leaving the field empty and filling it on the day, needs a human
to remember daily, which is the failure this whole model was built to remove. What a
future date must not become is a way to look busy: it is a commitment to start. If the day passes and the task is still `todo`, the check of tasks nobody picked up (`unpicked` in `tools/tasks/checks.py`, its threshold `start_days_default` in `tools/tasks/checks.yaml`) names it in `/today`; the pool review takes only tasks with no dates.

`start` later than `due` is a window nothing can ever be inside. The generator and the
linter both reject it.

**A task with neither date is not a backlog entry in some second file** — it is simply a
task nobody has picked up. The daily report leaves it out on purpose, so that the report
stays a plan for the day rather than a dump of the registry. What brings it back is the
**pool review** the user asks for (`/sa-tasks`, *Pool review*): proposals for every live task
without dates — take it up on this date, give it that deadline, or close it as no longer
relevant — and only what the user approves is written. Deciding what to take on is the one thing
in this process that cannot be derived from the data, and if an agent set `start` by
itself, the field would come to mean "an algorithm thought so" instead of "I decided".

Thematic grouping (epics, compliance packages) goes through the group field — the group
view is generated. There are no hand-maintained list files of tasks at all.

Conventions of the repository (priority, number reservation, collisions): the extension file for this skill, where there is one (`company/extensions/sa-tasks.md`).

*Exception path:* work on a task stops before it is done — waiting on somebody outside is
`blocked` with `blocked_by`; the rest belongs to one of our own people — hand it over
(*A task handed to another person*, below), never `blocked` on them; put aside by choice,
ask whether `start` moves to the day it resumes or is cleared back into the pool, and leave
no date claiming work nobody is doing.
A deadline given in words ("before the holidays") — ask for the date, do not pick one.

### A task handed to another person

The registry routes by `owner`: the daily report builds each person's plan from it, the
view narrows to one person by it. A note in the body —
"for Alice, from the 31st" — reaches nobody whose plan the task is not in, so handing work
over is a change of the header, not a sentence.

- **The rest of the task is theirs** — `owner` becomes that person, `start` the day it
  becomes theirs, `status` follows whose step is next (`open` when theirs is, `todo` when
  it waits for its day), in one commit; it reaches them in their own `/today` report once the change is with
  the team, and whatever else they need to know the user tells them directly (Basic
  carries no messages between colleagues).
- **One sub-item is a colleague's, the rest stays yours** — the owner stays; tell them
  about their sub-item by a message or a task of their own.
- **A colleague's step blocks your work** — the task moves to them; they do their step and
  hand it back the same way.
- **Never `blocked` on one of our own people.** `blocked` waits on a party outside the
  organisation. Written on a colleague, it puts their work on the shared list of outside
  blockers and into nobody's plan. A task already waiting on a colleague's own task names
  that task's id in `blocked_by`, which is how it reaches them. Where the repository runs
  the registry checks (`tools/tasks/checks.py`), the sixth reports any other such task to
  the person it waits on, and a commit hook may stop a commit that writes one.

*Exception path:* unsure whether you hand over the whole task or one step — ask the user in
one sentence; a person missing from the people registry is not written as owner — name the
gap and ask.

### A task a system carries out — `executor`

`executor` names the system the owner gave the doing of the task to — the software factory,
say. **The owner stays the person who answers for the result**: the report, the board and
the view keep the task as theirs, because what reaches a person follows `owner`, and a system
answers to nobody. The executor is no handover in the sense above; the index shows it after
the title, and the system finds its work with
`tools/py tools/tasks/index_query.py --executor <name>`, never by browsing `tasks/`.

The values live in the contract's `executors` list and nowhere else; a value not on it keeps
the task out of the index, and an empty list allows none. **An executor that needs the person
clears the field** and writes its question into the task — no new state, since waiting on one
of our own people is their work, not a blocker: the task is the owner's again, whole, and the
owner writes the executor back once they have answered.

*Exception path:* unsure whether a system or a person does the rest — ask; an executor the
contract does not list is neither written nor added on your own — ask, as for any value.

### What is generated

| File | Contents | When it is produced |
|---|---|---|
| the task index (`registry/task-index.md`, the file `index_path` names) | every live task from every entity, plus the `ID → path` table; a contract with the label `index_undated_line` leaves the `todo` tasks with no dates out of the first table and counts them under it, the `ID → path` table keeps every live task | pre-commit hook on changes to `**/tasks/*.md`, plus manually |
| the `AUTO` section of an entity's `status.md` | a full row for each of that entity's tasks in progress (`open`) or blocked; its other live tasks (`todo`) only counted, in one line under the table | same |

Generator: `tools/tasks/regen.py`. Content between the `AUTO` markers is never edited by
hand.

**A board gives a row only to work in play.** The board is read first and in full on every entry into the entity (`Index Protocol`), so a row for every task anybody wrote down made every read cost more, whether the task was picked up or not. The row goes by state, never by date: a section that changed with the day of the run would change with nothing changed in the tasks, and a board committed alone would carry an edit nobody made. The counted tasks are browsed in the task view (`tools/tasks/serve.py`), and what is current or overdue in `/today`; the line under the table says so in the words of the task contract (`labels.status_rest_line`). It names no address — the view's is a loopback address, dead on every other machine — and does not send the reader to the registry index, which costs more to read than the rows it replaces.

*Exception path:* the `AUTO` section or the registry index looks stale or wrong — run
`tools/tasks/regen.py`, not an edit; the generator fails or keeps producing the wrong
content — leave the section as it is and show the user the generator's output, since the
fix belongs in the task files or the generator, never between the markers.

### Tasks handed to a session in another repository

Work is often started here and carried out somewhere else — a session opened in the
product repository, a separate project, another machine. That session needs to report
back, and the id is what makes that possible.

**Outgoing content carries a contract block.** Whatever goes out — a prompt, a message, a
briefing file — states the task's id, the absolute path to this repository's root, and
the rules below. It has to stand on its own: the reader must not have to open this file
to update a task correctly. Verify the id is unique *before* it leaves — after that it
cannot be corrected without cost.

**The outside session resolves the id through the `ID → path` table** in
`registry/task-index.md`. It does not guess a path from the entity name and does not
search `tasks/` directories by content. An id absent from that table means: change
nothing, say so in the result.

**It may change `status`, `closed` and `blocked_by`, and append a report** under a
`## Reports from outside` heading — dated, naming the repository, linking the artefact on
its side. Existing reports are never overwritten. It may not touch `id`, `title`,
`owner`, `priority`, `created`, `due` or the group field: those belong to planning, which
happens here. `owner` additionally has a different set of allowed values in every
repository.

**It writes and stops — no `git add`, no `git commit`, no `git push`.** Several sessions
work in this repository at once and each stages only its own scope; a commit from a
process blind to the working directory would sweep up somebody else's. The change becomes
visible through the "touched from outside" section of the `/today` report and through
plain `git status`, and is committed by a session working here.

**The direction is asymmetric, deliberately.** A read-only rule on some other repository
("never write there") is not a rule against this channel: here it is *that* session
writing into *this* repository, which no rule forbids. Read the asymmetry as written, not
symmetrically — read symmetrically, it blocks the only way a result ever comes back.

*Exception path:* the outside session finds that a field it may not touch is wrong — the
due date, the owner, the task's own scope — it says so in its report and leaves the field
alone; planning here decides. A result no task in the table covers goes into its answer to
the user, never into a task file it creates here.

### Report — `/today`

`/today [owner|all]` prints a report into the session: overdue, due today, in play with
no due date, external blockers taken from `status.md`, tasks touched from outside
(uncommitted changes in task files), and entities quiet for longer than the threshold.
A task with `status: blocked` is left out of the two current sections — waiting on
somebody else is not work to do — but stays in the overdue one, because a missed deadline
on something you are waiting for is the signal to escalate.
The task sections are filtered to the named person plus every shared task; blockers,
outside changes and quiet entities are not filtered — a change written by another
repository has to be noticed by whoever is about to commit, not only by its owner.
Silence is measured per entity: a department's own activity leaves out its projects and
collections, because one busy project would otherwise keep a department nobody has
touched off the quiet list — and catching that is what the list is for.

**The report is personal and ephemeral.** It is not committed, not sent to anyone, and
reads the working directory — so a task created a minute ago is already in it. Everyone
generates their own.

**Without an argument, the report is the station's.** The task contract is shared, so its `default_owner` is one person for every station; who works at *this* machine is written in `CLAUDE.local.md` at the root of the main working tree — one line, `person: <id>`, with an id from the contract's owners — a file each station keeps for itself and git ignores. The report goes to that person, and to `default_owner` only where the station names nobody; a station naming an id the contract does not know stops the report with the file named, rather than quietly handing somebody another person's plan. The confirmation command takes its actor the same way (see `Trust`), and `tools/tasks/station_identity.py` is the one reader of the file. A place that keeps no station file — a session in the cloud on a fresh clone — names its person in the environment variable `STATION_PERSON`, which the same reader takes before the file; without it, whatever such a session does for a person goes, quietly, to `default_owner`.

*Exception path:* the report and a task file disagree — a task missing from a section you
expected, or in one you did not — trust the file: check its `status`, `start` and `due`
against the window table and name the cause, rather than editing the task to make it show. A report without an argument built for the wrong person — the station file names somebody else or nobody — say so and point to the file, rather than working around it with an argument every time.

### The view — every task at an address

`tools/tasks/serve.py` serves the registry as a page in the browser: overdue and this week's tasks expanded, the rest folded into entities, the list narrowed to one person by the address (`/?owner=<id>`; shared tasks go with every person), and every task at the address of its id (`/<ID>`), its body rendered as text, not as source. It reads the working directory live, so a task written a minute ago is already there; it writes nothing and binds the loopback address only, which is what makes it safe to ship with no login. A second start while one is running points to the first, and a view over another checkout refuses to start instead of showing somebody else's tasks.

**The agent raises the view itself, once per session.** At the first mention of a task, check the port with `tools/py tools/tasks/serve.py --probe`. It answers with one word: `ready <address>` — use it; `free` — start the view in the background with `tools/py tools/tasks/serve.py` and use it; `busy-other-root <root>` or `busy-foreign` — start nothing and print no addresses, so every mention in this session carries the path alone. `busy-other-root` means the port holds this same view over another checkout: it answers correctly and resolves every id, only to somebody else's tasks — the one failure that looks like success. The decision is made once per session, and a failed start is not retried: a dozen mentions would turn one failure into a dozen. Starting this read-only process on the person's own machine is the one thing here the agent does on its own initiative without asking.

**Mentioning a task in an answer, make its id a link to the view and give the path to its file beside it** — `[REPO-142](http://127.0.0.1:8765/REPO-142)` — `<entity>/tasks/<slug>.md`. This holds for every mention of a particular task: creating it, closing it, a change of its state, listing an entity's tasks, not only the `/today` report. Two links, because they lead to two different places: the address to where the task can be read, the path to where it can be corrected. **The identity stays the id.** In the repository's files a task is referred to by its id or by a Markdown link to its file — a link whose text is the id carries both — and never by the view's address or by a path written as plain text: archiving repoints links on its own, while a plain-text path drifts unnoticed on the first `git mv`, and a loopback address on another station is dead while looking alive.

Content going to a session in another repository carries neither — that reader stands in another working directory, where a relative path resolves to the wrong place or nowhere and a loopback address to its own process or nowhere, in both cases without a sign that it shows somebody else's data. It carries the contract block from `Tasks handed to a session in another repository`.

*Exception path:* `--probe` answers with anything outside its four words, or fails — treat it as `busy-foreign` for the rest of the session. The person asks you not to start the view — mention tasks by id and path alone, and do not start it in later turns of the session.
