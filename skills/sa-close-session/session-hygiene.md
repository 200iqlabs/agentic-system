---
description: The full rules of session hygiene (the split between /lint and /sa-close-session, dead links in a fixed order) and of the scope of a correction (a fix touches the items the user named, nothing else) — moved here from the rules core; open it when closing a session or repairing links
updated: 2026-10-16
review: when the close ritual or the link repair tool changes
---
# Session hygiene and the scope of a correction — the full rules

Moved here from the rules core (`FOUNDATION.md` → *Session Hygiene*, first stage of the core's budget): the core keeps the rule in short form, with its reason; this section holds the rest.

## Session Hygiene (`/lint`, `/sa-close-session`)

Two tools with disjoint roles. The split is deliberate: the linter is meant to be a
**trustworthy signal**, not to become one more place that quietly tidies up after
itself.

| | `/lint` | `/sa-close-session` |
|---|---|---|
| What it does | states **facts about files** | **fixes and commits** |
| Edits files | **never** | yes, within the detected scope |
| Semantic decisions | none | yes, with a human in the loop |
| When | on demand, any time | at the end of a session |

**`/lint`** — `tools/context-lint/`, deterministic and read-only. The same repo state
gives the same result. Exit 0 with only WARNs, 1 with any ERROR. Check catalogue and
thresholds: [`tools/context-lint/README.md`](../../tools/context-lint/README.md).

Zero auto-fixes — on purpose. A linter that edits files stops answering the question
"is the repo in order", because a clean run then means either "it was fine" or "the tool
swept it away". Hundreds of ERRORs from a single directory are a signal about
`config.yaml`, not about the repo.

**Dead links** have a tool of their own, `tools/tasks/relink.py`, and a fixed order:

1. **Check** — the default run writes nothing and sorts every dead link into what a move
   explains and what needs a decision.
2. **Repair what a move explains** — `--apply`. Above all an archived task: links to it
   get `_archive/` before the file name, links inside it one more `../`. Only what the
   file system proves is written; nothing is created, moved or deleted.
3. **Decide the rest by size** — which file an author meant is judgement, never the
   script's. One pattern or a couple of links: decide and carry it out yourself, with
   `--retarget OLD NEW` (it rewrites only dead links, and only where NEW exists) or one
   direct edit. More than that: hand the batch to a subagent on a mid-tier model working
   from the `sa-relink` skill; it reports what it repaired, what it could not and why, and
   what should change in the skill. Verify, commit per scope, and record that last part
   as a case in the skill's lesson bank — a person decides what enters the procedure, so it
   improves with every run instead of with every mistake.

The linter's check #19 reports what is left as an **ERROR** and still fixes nothing — the level followed the backlog being paid, not the other way round. Check #20 reports the opposite failure, a file nothing points at, as a WARN: a dead link misdirects, an orphan is merely unreachable.

**`/sa-close-session`** — `skills/sa-close-session/`. Fixed order:
**scope → extraction → tasks → the three files → lint → sweep → summary → one commit per
scope**. The tasks come before the three files, because the board is written from the
task files. Lint runs after the three files are updated, because it catches what the agent
missed. The sweep runs after `status.md`, because only then is it visible what
contradicts it.

Hard boundaries: it does not send messages, does not create deliverables, does not touch
files outside the detected scope (exceptions: shared `_index.md` files, and the links an
archive move broke), and does not flip `status: draft` to `sent`.

*Exception path:* a fix the session needs outside its detected scope, beyond the shared
`_index.md` files and the links an archive move broke, is not made: name the file and what
it needs in the summary. A dead link no move explains and no author's intent settles stays
dead and listed — a guessed repair looks exactly like a real one.

Moved here from the rules core (`FOUNDATION.md` → *The scope of a correction is the scope the user named*, first stage of the core's budget): the core keeps the rule in short form, with its reason; this section holds the rest.

## The scope of a correction is the scope the user named

When the user points at specific items and asks for a fix, **the fix touches those items
and nothing else.** Named three files out of twelve? Three change. Named a group ("the
overdue ones", "everything for Bob")? That group changes, in full, and the rest is left
alone.

This holds even when the same flaw plainly affects the untouched items too. Say so — one
sentence, naming what else looks affected and why you left it — and let the user decide.
Widening the fix yourself is not thoroughness, for two reasons that outlast any single
task:

1. **It destroys the review the user already did.** A user who names three of twelve has
   usually read all twelve and approved nine. Rewriting the nine discards that judgement
   silently, and the next review has to start from zero because nothing distinguishes
   "approved" from "regenerated behind your back".
2. **It hides the fix inside the noise.** The user asked for a small diff so they could
   check it. A large one cannot be checked at the same cost, so it gets waved through —
   which is the opposite of what asking for the correction was for.

Volume is not the test — **provenance is**. Changing a shared rule that the user did name
is in scope even when it touches many files. Regenerating one file they did not name is
out of scope even though it is smaller.

**Example.** The user reviews six draft summaries and writes: *"the ones for Alice repeat
the opening paragraph — redo those."* In scope: every summary owned by Alice. Out of
scope: the other summaries, their opening paragraphs, and the template that generated all
six. If the template is the real cause, the correct move is to fix Alice's summaries and
say that the template looks like the source — not to regenerate all six from a changed
template.

The rule has one exception, and it is narrow: a change **mechanically required** to make
the requested one coherent — a rule elsewhere in the repository that would now contradict
it. Make that change as small as it can be, and report it in the same breath as the work,
never silently.

*Exception path:* unsure where the named group ends — a borderline item, a file you cannot
tell was meant — leave it out, fix the rest, and name the borderline items in one sentence
so the user can add them. Unsure whether a change is mechanically required — treat it as
not required, leave it, and report it.

## Commit convention in full

Moved here from the rules core (`FOUNDATION.md` → *Commit Convention*, first stage of the core's budget): the core keeps the rule in short form, with its reason; this section holds the rest.


Format: `<prefix>(<scope>): <what was shipped>`.

**An entity's scope is its folder name, literally.** One canonical scope per entity, no
exceptions. The reason: `git log -- <path>` filters by path and always works, but
`git log --grep=<scope>` — the cheap way to review "what happened with this entity" —
falls apart once a name has five variants. The prefix (`feat`/`fix`/`docs`/…) stays
free; its drift does no harm.

**This holds for departments and projects alike.** A project's scope is its own folder
name — `EXPORT_REVAMP`, never `SALES/EXPORT_REVAMP` — and a department's is its own.
That is why **an entity folder name must be unique across the whole repository**, at
every level and in every layout: a scope is only a filter while it names one thing, and
two `ONBOARDING` folders in two departments would make `git log --grep=ONBOARDING` answer
for both. The linter holds this (check #24, `entity-name`, compared case-insensitively,
because on the file systems it runs on two spellings differing only in case are one
directory waiting to happen).

Keep a table of canonical scopes in your own `AGENTS.md`, with one row per entity plus
the system scopes only your repository has; the system scopes every repository made from
the template shares — tooling, skills, the task registry, repo configuration, analyses,
lesson banks — are in [`tools/commit-scopes.md`](../../tools/commit-scopes.md), which your
table does not repeat.
**When you create a new entity, add its scope row in the same commit.** A table missing
a row for an existing folder is as much an error as a missing `catalog.md`.

*Exception path:* a change that spans two entities is split into one commit per scope, each
naming its own effect. A path no row of the scope table covers gets no invented or borrowed
scope — ask, and propose the row that would cover it.

### A commit message names the effect, not the files

The message says **what was shipped, sent, or settled** — it does not enumerate the
files touched. "sent the API integration proposal to the client", not "update
deliverables".

The reason is operational, not aesthetic: `git log --oneline -10 -- <entity path>` is an
**independent trace of status**, reconciled against `status.md` (see `Status Protocol`).
That trace works only if the commit message lets you tell whether the event was recorded
on the board. "update files" tells you nothing.

*Exception path:* only part of the effect has happened — a draft written, not sent; a fix
made, not deployed — name the part that did ("drafted", not "sent"), since the log is read
as a trace of status. A change with no effect outside the repository — a rename, a typo —
names what a reader can now find or do.
