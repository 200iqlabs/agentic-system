---
name: sa-tasks
description: "Manage the task registry: create a task in its entity, \"what do I have today\" by owner, change state, pick up a task by dating it, hand a task to another person or repository, review the undated pool. Use when asked about or writing down tasks."
metadata:
  contract: "1"
  area: task-registry
  gates: "write-to-our-repository zamkniecie-po-commicie"
---

# /sa-tasks — the task registry

The task model (where files live, the fields, the `status` values, the "entity follows
from the path" rule, the `start`/`due` window) is described in the rules core
(`FOUNDATION.md` → *Task Registry*, the short form) and in full in
[`task-registry.md`](task-registry.md) beside this file. The conventions of the repository
(priority, number reservation, collisions): the extension file for this skill, where there is
one (`company/extensions/sa-tasks.md`). The machine contract:
[`tools/tasks/schema.yaml`](../../tools/tasks/schema.yaml).
**Do not repeat those rules here — read them from there.**

The mode follows from what the user asks for. Argument: `$ARGUMENTS`.

| Request | Mode |
|---|---|
| "write this down", "add a to-do" | **New task** |
| "what do I have today", "what are my tasks", "what is Alice on" | **Review** |
| "done", "blocked on X" | **State change** |
| "I'm picking this up", "starting on this", "I'll take it" | **Pick up** |
| "give the rest to Alice", "Alice takes this over", "we wait on Alice for this" | **Hand to a person** |
| "what has fallen off the radar", "go through the pool with me" | **Pool review** |
| "sort this out for me", "where do I start" | **Prioritisation** |
| "what did we close in April", "have we done X already" | **History** |
| "hand this to the other repo", "run this in the product repo" | **Hand a task outside** |

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-tasks
```

2. The task model, the conventions and the machine contract named at the top of this file, read from their own files — this file does not restate them. Each mode below names what else it reads.

3. The settings a deployment picks in its extension file, under `## Settings` (declared in [`settings.yaml`](settings.yaml)) — read by *New task*, with `--department <folder>` when the task's entity lies in a department: `tools/py tools/extensions/extensions.py settings sa-tasks`. Exit 1 — stop and show the person its lines; a value is never guessed from an extension's prose.

## New task

1. **Establish the entity — the narrowest home, chosen by you**: the project or
   collection entity the work is about, then its department, then the company when the
   contract declares one (`company`) — the last home: the foundation keeps no tasks of its
   own. Settle it from
   the conversation and the work and name the home you chose; ask only when two homes fit
   equally and nothing tells them apart. A file-shaped entity owns no tasks — work
   concerning one goes into the `tasks/` of the project that runs it.
2. **Collect the required fields.** Fill the gaps like this:
   - `owner` — **ask** if it does not follow from context. An owner is not decoration.
     With the setting `new_task_owner: station`, the station's person instead, without asking.
   - `priority` — propose a value and name the reason; the user confirms.
   - `due` — only when a deadline actually exists. An empty due date beats an invented one.
   - `start` — leave it empty. A new task is not automatically a task being worked on;
     dating it is a separate decision the user makes when they take it on. With the setting
     `new_task_start: tomorrow`, tomorrow's date — a plan, the task shows from that day.
   - `created` — today's date.
   - `repeat` — only for work that genuinely comes back on a cadence (`monthly`,
     `quarterly`, `yearly`), and only when the user says it does. It schedules nothing
     in time: it is what makes the close pass after the commit create the next occurrence,
     without asking, when this one is archived. A recurring duty recorded as prose in the body instead is a duty that
     stops happening the first time somebody closes the task without reading it.
   - `id` — **ask the generator**: `tools/py tools/tasks/regen.py --next-id`, and where the task contract says `id_scheme: entity-random`, with the entity the task is born in — `--next-id --entity <entity folder>` (`company` for the company) — which draws `<entity prefix>-NNNN` ([task-registry.md](task-registry.md) → *Where a task lives*). Never invent one and never count rows in the index; the generator knows about `_archive/`, where numbers stay spoken for forever. **Where the repository's rules name a tool that reserves task numbers, ask that tool instead** (with the same `--entity` under `entity-random`): it counts the remote's main branch as well, so another station's new task is no longer invisible, and its number is a proposal until step 4 reserves it.
3. **Write the file** `<entity>/tasks/<slug>.md`. Slug from the title, kebab-case, no
   date and no id. Check that the file does not already exist — a duplicated task is
   worse than a missing one. Write no reference to the new task anywhere else yet.
4. **Reserve the number — only where the repository's rules name a reservation tool.** Run it on the new file right after writing it and before any commit of it, as those rules say. A reservation that went through has committed and pushed the file, and the index and the board catch up at the next commit carrying a task — go to step 6; when it renumbered the task, the number it returned is the task's id from now on. This is the one push a session that must not push without a command still makes: the tool pushes only the new task file. Never replace it with an ordinary commit carrying a number the tool only suggested — the number is taken at synchronisation, not here. A refusal names what to fix: fix it and run the step again. A failure of the system — attempts used up, the remote refusing — leaves the number provisional: go on with step 5 and tell the user that synchronisation may still change it. Without such a tool, go straight to step 5.
5. **Run the generator** (`tools/py tools/tasks/regen.py`) **and commit** with the entity's scope (a task of the whole organisation → the company's scope). The commit message names the task, not the file.
6. **Write references** to the new task only now, with its final number.

## Review

Read **only** the task index — the generated section of the file `index_path` names in the
task contract ([`registry/task-index.md`](../../registry/task-index.md) here). Do not scan
`tasks/` directories: the index exists so that a review costs one read. (A contract with the
label `index_undated_line` leaves the `todo` tasks with no dates out of the table and counts
them under it; `tools/py tools/tasks/index_query.py --undated` lists them.)

Apply filters to the table rows: owner, due date (`overdue` / `today` / `this week`),
whether the task has been picked up (the Start column), group (the Groups section).

When the index is empty and the user expects tasks, check whether the generator has run
since the last change (`tools/py tools/tasks/regen.py`) before answering "you have
nothing".

## State change

You change **only the `status` field** in the task file, plus:
- `blocked` → fill `blocked_by` with a concrete party outside the organisation (person, company, authority); when the party is one of our own people, this is not a state change — go to **Hand to a person**,
- `done` → fill `closed` with today's date.

What you do **not** do on a state change: you do not add a row to `status.md` — the
generated section is recomputed by the generator, and the `🟢` row is written in the
archiving step. You also do not touch `start`: whether a task is current is a separate
question from what state it is in.

Then: generator, then commit. The commit is the archiving step: right after it, the close pass of the post-commit hook moves a `done` task into `_archive/`, opens its successor when it carries `repeat`, repoints the links and writes the board's row — in a commit of its own (`tools/tasks/close.py`, the repository's `AGENTS.md` names its settings). Its report ends with a question for you: does the archived task carry knowledge for the knowledge layer? Answer it in that turn — you do not have to check whether the knowledge was carried over already; when the answer is yes, open the task with the command the report prints, and say so.

## Pick up

Write **today's date** into `start`, and nothing else.

Do not add a `due` at the same time unless the user names a real deadline. A task with
`start` and no `due` is current until it is closed, which is exactly what "I am on this"
means; a deadline invented to fill the field devalues every deadline that was meant.

Dropping a task is the reverse: clear `start`. Do not change `status` — a task put down
is not a task that failed, and it stays live in the registry.

Then: generator, then commit with the entity's scope.

## Hand to a person

The rules for it — why the header and not a note, the three cases, never `blocked` on one of
ours — are in [`task-registry.md`](task-registry.md) → *A task handed to another person*.

1. **Settle which case it is**, from the conversation and the task's definition of done:
   the rest is theirs; one sub-item is theirs and the rest stays with the owner; or their
   step blocks the owner's work. Two of them fit — ask in one sentence.
2. **The rest is theirs, or their step blocks the owner** — write `owner` (an id from the
   task contract; a person it does not list — stop and ask), `start` (the day it becomes
   theirs) and `status` (`open` when their step is next and its day has come, `todo` when
   it waits for its day). Clear `blocked_by` if it named them. A task that comes back
   after their step says so in its body: who gets it back and after what.
3. **One sub-item is theirs** — change no header field; tell them about their sub-item by
   a message or a task of their own, as the user chooses.
4. **Tell them where it reaches them** — Basic carries no messages between
   colleagues: the task reaches them in their own `/today` report once the change is with
   the team; whatever else they need to know, the user tells them directly.
5. Then: generator, then commit with the entity's scope.

## Pool review

The tasks with no `start` and no `due` — the ones the daily report deliberately leaves
out. The user asks for this review on the spot.

1. Take the live tasks with neither date: `tools/py tools/tasks/index_query.py --undated`
   (the index table leaves the `todo` ones among them out).
2. Group them **by entity** and go entity by entity. Twenty batches of decisions beat one
   list of two hundred, and the user can stop after any batch without losing work.
3. For each task propose exactly one of three: a start date, a deadline, or closing it as
   no longer relevant. Say which and why in one line.
4. Skip tasks with `status: blocked` — something waiting on an outside party is not
   something to take up. Say how many you skipped and why.
5. Write only what the user approves, batch by batch. Run the generator after each batch,
   so an interrupted review leaves the registry consistent.
6. **Report the review when it ends** — after the last batch, and also when the user stops partway, with what was settled up to then: give in your reply the counts of the tasks given a start date, given a deadline, closed as no longer relevant, and skipped as blocked (step 4).

## Prioritisation

Input: the live pool from `_index.md` **plus** the `🔴` rows from the `status.md` of the
entities that appear in that pool. A task can be formally `todo` while actually blocked
by an outside party recorded in `status.md` — without that second source the ordering
comes out false.

Order by: hard external deadline → `due` → `priority` → blocked status (blocked items
sink, because the work will not move anyway). **Say what not to do this week** — a list
with no rejections is not prioritisation.

The result is a proposal. You change files only after the user accepts it.

## History

Closed tasks live in `<entity>/tasks/_archive/`, kept
indefinitely. That directory is in the **"do NOT read"** class — you read it **only**
when the user explicitly asks about closings: what we did in a given period, whether
something has been done before, what a particular stretch of work looked like.

Filter on the `closed` field in the headers, not on file dates. When answering, give the
entity and the closing date — without those, a list of titles says nothing about context.

Do not look there during ordinary work on an entity: after a year that would mean
reading a hundred closed matters to reach five open ones.

## Hand a task outside

When a task from this registry is going to be carried out by a session working in a
different repository, the outgoing content — a prompt, a briefing file, a message — has
to carry everything that session needs to report back. It will not have this repository's
rules loaded, and it must not have to go looking for them.

1. **Verify the id is unique.** `tools/py tools/tasks/regen.py --check` reports a collision
   with both paths. Do it *before* the id leaves: once it is out, correcting it means
   chasing it through content you no longer control.
2. **Establish the absolute path** to this repository's root — the reader is in a
   different working directory, so a relative path resolves to the wrong place or to
   nothing.
3. **Paste the contract block** into the outgoing content, filled in:

   ```markdown
   ## Task update contract

   Task: <ID> — <Title>
   Registry: <absolute path to this repo's root>

   When you are done (or blocked), update the task in that repository:

   1. Open `registry/task-index.md` there and find <ID> in the `ID → path` table.
      Open the file it points at. If <ID> is not in the table, change nothing and say so
      in your result — do not create a file and do not add the id anywhere.
   2. Change only these header fields:
      - `status:` → `done` (then fill `closed:` with today's date, YYYY-MM-DD)
                  → `blocked` (then fill `blocked_by:` with who or what blocks it)
      Leave `id`, `title`, `owner`, `priority`, `created`, `due` and the group field
      exactly as they are.
   3. Append a report at the end of the file, under a `## Reports from outside` heading
      — that exact heading, so a second report has somewhere to go. Create it if it is
      not there; never overwrite an existing entry:

      ### <YYYY-MM-DD> · <repository name>
      <what was done, in two or three sentences>
      Artefact: <link to the PR, commit, or change on your side>

   4. Do NOT run that repository's generators or linters. Its boards are rebuilt by a
      session working there, which knows how to invoke them. Your job ends at the task
      file.

   5. Do NOT run `git add`, `git commit` or `git push` in that repository. Leave the
      change in the working directory — somebody working there will commit it with the
      rest of that entity's scope.

   6. If the header carries `repeat:`, do NOT open the next occurrence — ids are
      allocated in this registry and a guessed number collides. Say in your report that
      the task recurs, so that the session closing it here opens the successor.
   ```

   Step 4 is not tidiness. Those generators take a contract as an argument and ship a
   neutral default beside themselves; invoked without it, they judge every real task
   invalid. A session that reaches for one because it seems helpful is reaching for a
   tool it has no way to invoke correctly.

4. **Check the direction of any access rule you are about to quote.** A repository this
   one may only read is still allowed to write back here; that rule constrains outgoing
   writes, not incoming ones. Quoting it symmetrically would shut the channel.

## Reminders

Runs only where the task contract names a reminders tool (`instance_tools.reminders`); without it, skip it and do not mention it. After every mode that changed and committed a task with reminders, the tool says what the person's calendar should hold, the calendar connector says what it holds, and you bring the second in line with the first: equal — nothing, another title or description — update, missing — create (an unmarked event at that minute is a question first), a marked event the task no longer has — remove. Only the events of the tasks changed in the session are removed; every anomaly is a question; with no calendar connector, give the person the command and the list of actions. The procedure: [`reminders.md`](reminders.md).

## Boundaries

- You do not create tasks "while you are at it" during other work without the user's
  agreement. A registry stuffed with items nobody ordered stops being read.
- You do not flip `status: done` on the user's behalf because you assume something got
  finished. A closing is confirmed by a human, or by a commit that names it.
- You do not edit content between the `AUTO` markers — not in `status.md`, not in
  `_index.md`.
- You do not create a `tasks/` directory for a file-shaped entity.

## Output contract

| Mode | Result | How it is checked |
|---|---|---|
| new task | one file `<entity>/tasks/<slug>.md` — the company's for an organisation-wide task — whose header carries the fields `tools/tasks/schema.yaml` requires, the `id` the generator gave — or, where the repository's rules name a reservation tool, the one the reservation returned, an empty `start` (tomorrow's date with `new_task_start: tomorrow`), and no title repeated as `# H1`; the index regenerated, and for an entity's task its `AUTO` section; one commit with the entity's scope — the company's for an organisation-wide task — whose message names the task | the generator, invoked as the repository's rules give it, with `--check --report-for <task file>` prints no problem for the file — no header the contract refuses, no id another file uses, no `tasks/` directory the contract does not allow |
| state change | `status` changed in the task file, with `blocked_by` for `blocked` and `closed` for `done`, and no other field; generator; commit; then the close pass's own commit, and the answer to its question about knowledge in the same turn | the same check; the close pass's report |
| pick up, put down | `start` set to today's date, or cleared, and no other field; generator; commit with the entity's scope | the same check |
| hand to a person | the rest theirs, or their step blocking the owner: `owner`, `start` and `status` written in one commit, `blocked_by` cleared when it named them, and the note the repository's rules ask for; one sub-item theirs: no header field changed, a message or a task of theirs as the user chose | the same check; where the repository runs the registry checks, the sixth (`waiting`) reports no task blocked on one of our people |
| pool review | batches by entity, one proposal per task — a start date, a deadline, or closing it — with a one-line reason, and the number of blocked tasks skipped; only what the user approved written, the generator run after every batch | the same check after every batch; the user approves each batch |
| review, prioritisation, history | a message for the user: review — rows of the index under the filters asked for; prioritisation — an order and what not to do this week, as a proposal, with no file changed until it is accepted; history — every item with its entity and its closing date | no script checks a reply; the user reading it does |
| hand a task outside | outgoing content carrying the *Task update contract* block of step 3, every placeholder filled — the id, the title, the absolute path to this repository's root | `regen.py --check` before the id leaves (step 1); no script checks the block — the person who carries the content reads it |
| reminders, with a reminders tool | the calendar's events of the changed tasks in line with what the tool prints; one line per task saying what changed; anomalies left as questions | the tool's output against the events the calendar connector reads |

## Gates

| Act or rule | Where the run stops | Who judges | Registry row |
|---|---|---|---|
| writing or changing a task file, regenerating the index and the boards, committing — in every mode that changes a file | — it does not: a write to our own repository is traced by git | no gate, by design | `write-to-our-repository` |
| the close pass after the commit — a `done` task moved to `_archive/`, its successor opened, links repointed, the board's row written, in a commit of its own | — it does not: the post-commit hook runs it, and its script holds its bounds | no gate, by design; whether the archived task carries knowledge is the agent's to answer, in the same turn (*State change*) | `zamkniecie-po-commicie` |
| the reservation of a new task's number, where the repository's rules name a reservation tool — the tool commits the new task file and pushes it to the remote's main branch (*New task*, step 4) | — it does not: the tool holds its own bounds — only the new task file, its header checked against the task contract, no force, a limit of attempts | no gate in this skill, by design | — the tool's row, named by the repository's rules |
| changing the person's calendar — the reminders of a changed task (*Reminders*) | at every anomaly and every removal beyond the tasks changed in the session: a question, nothing changed until the answer; the consequences of a change the person accepted go without a separate question | the person, through the task change or the question | `zgoda-na-akt` |
| the outgoing content of *Hand a task outside* reaching a session in another repository — a prompt, a briefing file, a message | not in this skill: it names no step that delivers the content, and the run ends with the block pasted and the direction of access rules checked (steps 3–4) | the person who carries the content there — their own act, which needs no consent recorded by the agent (the skill contract, part 4) | — the person's own act |

The rules this skill holds on the way are kept by its steps and by the generator, not by a gate — they guard no act of their own, and a task file or an outgoing block that breaks them is unfinished: an id only from the generator, checked unique before it leaves; nothing written between the `AUTO` markers; no `tasks/` directory for a file-shaped entity. Two rules of *Boundaries* are the user's to judge: a task is created during other work only with their agreement, and `done` is written only on a person's word or a commit that names the closing.

## Edge cases

**Handled**

- *The conversation does not settle the entity or the owner.* Ask (*New task*, steps 1–2); neither is guessed.
- *Work concerning a file-shaped entity.* It goes into the `tasks/` of the project that runs it (*New task*, step 1); the entity gets no `tasks/` directory.
- *The reservation renumbered the task.* Use the number it returned everywhere; the old one never left the station (*New task*, step 4).
- *The reservation failed.* The task is committed the ordinary way with a provisional number, and the user hears that synchronisation may change it (*New task*, steps 4–5).
- *No real deadline.* `due` stays empty — when the task is written and when it is picked up; an invented deadline devalues the ones that were meant.
- *Work that comes back on a cadence.* `repeat`, only when the user says it does; the close pass opens the next occurrence (*New task*, step 2).
- *The index is empty and the user expects tasks.* Run the generator before answering that there is nothing (*Review*).
- *A task is put down.* Clear `start` and leave `status` (*Pick up*).
- *"We wait on Alice", Alice being one of ours.* Not `blocked`: the rest is hers, or her step blocks the owner — she becomes the owner; one sub-item is hers — the owner stays (*Hand to a person*).
- *A blocked task in the pool.* Skip it, and say how many were skipped and why (*Pool review*, step 4).
- *A pool review stops between batches.* The registry is already consistent — the generator ran after every batch (*Pool review*, step 5).
- *A task is `todo` while a `🔴` row on its entity's board shows it blocked.* Prioritisation reads the board as well, and the task sinks.
- *The task handed outside carries `repeat`.* The contract block tells the other session not to open the next occurrence (item 6); it is opened here.
- *An access rule of the other repository is about to be quoted.* Check its direction first (*Hand a task outside*, step 4) — a repository this one may only read may still write back here.
- *The close pass asks whether an archived task carries knowledge.* Answer it in that turn; on yes, open the task with the command its report prints, and say so (*State change*).
- *No `## Settings` and no reminders tool.* The owner is asked, `start` stays empty, and the calendar is not mentioned (*New task*, *Reminders*).
- *The settings script exits 1.* Stop and show its lines (*Read first*).
- *A reminders tool, and no calendar connector in the session.* Nothing in the calendar changes; the person gets the command and the list of actions (*Reminders*).
- *An unmarked event at the minute of a new reminder.* A question; nothing is created until the answer (*Reminders*).

**Deliberately not handled**

- *Creating tasks during other work without the user's agreement.* A registry stuffed with items nobody ordered stops being read (*Boundaries*).
- *Closing a task on the assumption that it got finished.* A closing is confirmed by a human, or by a commit that names it (*Boundaries*).
- *Editing between the `AUTO` markers, or writing the board's `🟢` row on a state change.* Both are generated — the section by the generator, the closed row by the close pass after the commit.
- *Reading `_archive/` during ordinary work.* After a year it would mean reading a hundred closed matters to reach five open ones; history is read only when the user asks about closings (*History*).
- *Scheduling a recurring task in time.* `repeat` schedules nothing; the next occurrence appears when this one is archived.
- *Doing the handed task, or committing its report.* The session in the other repository does the work and leaves its report uncommitted (contract block, items 4–5); this skill only prepares what it needs.

**Unresolved — stop and ask**

- A task file with the slug you are about to write already exists — ask whether it is the same task; write no second file meanwhile.
- The uniqueness check reports a collision on the id about to leave — ask which of the two files keeps it, and let nothing out until it is settled.
- The user asks you to deliver the outgoing content yourself — send it as a message, write it into the other repository — this skill names no step that delivers it: ask through which channel, and for their consent to that one act.
- A task file carries an uncommitted report from outside — this skill names no step for taking one in: ask whether to commit it now with its entity's scope.

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-tasks.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. Record a case there on one of these signals:

- `rejected` — the user turned down what the skill proposed: a priority, a pool-review proposal, an order of work;
- `overridden` — the user kept the result but corrected part of it: the entity, the owner, a date, a field, a place in the order;
- `bypassed` — a task was written, moved or closed by hand around the skill, or a step was skipped — an id not from the generator, an id sent out unchecked;
- `failed` — the generator, the uniqueness check, the close pass, the settings script or the reminders tool refused the run or stopped it;
- `workaround` — the result was reached by a way this file does not describe, because the described way did not work;
- `better_way` — the result stood, and a better way to reach it was found.

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-tasks --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
