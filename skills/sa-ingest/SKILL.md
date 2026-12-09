---
name: sa-ingest
description: "Turns raw material (inbox/ files or pasted text) into an entity's knowledge: routes it, then on approval merges facts into data/, state into status.md, messages into communication/. Triggers: '/sa-ingest', 'process the inbox'. No task, no commit."
metadata:
  contract: "1"
  area: knowledge-intake
  gates: "write-to-our-repository"
---

# /sa-ingest — raw material into an entity's knowledge

Raw material — a file dropped into `inbox/` at the repository root, or text pasted into the
conversation — becomes knowledge the next session actually reads: durable facts in
`data/`, changes of state in `status.md`, a message with a party outside the organisation in `communication/`, and the
original kept as a reference the notes point to. The entity model, the folder table and the
reading rules this skill works inside belong to the core ([`AGENTS.md`](../../FOUNDATION.md):
**Entity Context Management**, **Status Protocol**, **Communication Files**, **Index
Protocol**, **Trust**). They are applied here, not restated.

Why the skill exists: material left in the inbox is knowledge no agent reads — the inbox is
a drop zone, not a source. And material ingested carelessly is worse than material left alone: a second file
on a topic that already had one, a task written as a row, an inferred claim stated as a
settled fact, an original nobody can find again.

## Invocation

```
/sa-ingest                  # every file waiting in inbox/ at the repository root
/sa-ingest NAME             # the same, with NAME as a hint for where the material belongs
/sa-ingest NAME <text>      # the pasted text, NAME as a hint
```

Argument: `$ARGUMENTS`.

Said in words — "process the inbox", "ingest this transcript", "add this to the knowledge
base" — it is the same skill. **A NAME is a hint, not the answer**: where each item goes
follows from what it says (Step 4), and a NAME that matches no entity still stops the run
(Step 2).

**Pasted text** is saved first, verbatim, through the inbox tool, with where it comes from
in the person's own words — the intake entry is the one home of that origin, so the saved
file does not repeat it — and from then on it is a file like any other:

```bash
tools/py tools/inbox/inbox.py paste --by <person> --source "<where it comes from, as the person put it>" [--sender <person>] < pasted.txt
```

**A file the person points at outside the repository** is **copied** into `inbox/`, never
moved — the original is not the knowledge base's to take — and taken in as pointed at:
`tools/py tools/inbox/inbox.py intake --file "inbox/<name>" --source wskazany`.

The commands below are written for a repository made from the template. **Take the path
and any `--schema` or `--config` from the repository's own `AGENTS.md` where it gives
them.** Where the template sits in a subdirectory, the bare command either fails — the
harmless half, because it is loud — or runs against the template's neutral contract
instead of the repository's, and answers plausibly while doing it.

---

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-ingest
```

2. Nothing else before Step 1. What is read about each entity depends on where the material goes, so Step 2 resolves the entities and Step 3 reads every one that will receive material, in the core's order.

## Step 1 — What waits, and how the person approves

Take the inbox in, then list what waits — from the tool, never from the folder:

```bash
tools/py tools/inbox/inbox.py intake
tools/py tools/inbox/inbox.py list --json
```

The intake writes one entry for every file not taken in yet — what came, when, its
checksum — and changes nothing that is already in; the session start has usually run it in
the background. The list gives every file waiting on this station with its intake entry,
the kinds of material the tool knows (`kinds`), and the intakes of other stations still
unsettled (`elsewhere`).

- **Nothing waits on this station**: say so — naming what waits on another station, which
  only that station can take in — and stop.
- A file whose intake carries `duplikat_ref` is a duplicate of material already taken in:
  plan it as one (Step 4), do not read it again.

Then **ask the person how they approve**, once, before anything is read: **one plan, one
yes** for the whole run, or **file by file** — each file's plan shown and approved on its
own. Nothing is written before the approval the person chose.

**No person in the conversation** — the ingest was ordered by a parent session, or the run has nobody to ask: an order that names the entity and the kind is not the approval of a plan. Prepare the plan (Step 4), write nothing, leave the raw material in `inbox/` and hand the plan over for approval. A person in the conversation who chose the approval mode themselves and approved the plan is the ordinary case above.

## Step 2 — Resolve the entities

Where the entities are is the layout module's answer, and nobody else's:

```bash
tools/py tools/tasks/layout.py
```

It prints `departments:` — the departments it found — then `containers:`, one line each
with the kind (`scope`, `departments`, `projects`, `collection`), the shape (`folder` or
`file`), the path and `index=`, then `company:` — the company's path, `—` when the
contract declares none, or the path with a note that its folder does not exist yet — and
last `folder entities: N`. The folder entities are:

- every department in the `departments:` list,
- every folder directly inside a container of shape `folder` whose kind is not
  `departments` — that container's folders are the departments already listed, and
- the company, when the `company:` line names a path with no note — one entity; its
  projects and collections are entities of their own, already found through the
  containers above.

A folder reached through two containers (a flat root that is also a department root,
mid-migration) is one entity. **Count what you collected against `folder entities: N`.** A
mismatch means the output was read wrong — look again before writing anything, rather than
ingest into a list the module does not recognise.

Each entity's **scope index** — the `_index.md` holding its row — is the `index=` of the
container it sits in; a department's is the `index=` of the `departments` container. The
company has none: it sits in no container, so no `_index.md` carries its row, and its
`catalog.md` is the only map to update. That is the core's "which `_index.md` is the
scope's", read off the module instead of worked out again.

**A NAME was given**: match it against the folder names, case-insensitively.

- **No match: write nothing.** Say that the name was not found and list the container
  paths you searched. If the material needs an entity that does not exist yet, say so: a
  project is opened deliberately,
  never as a side effect of ingesting.
- **Two matches**: that is the linter's `entity-name` ERROR, since folder names are unique
  across the repository. Name both and ask which one; never ingest into both.
- **The name is a file in a container of shape `file`**: a file-shaped entity has no
  `data/` or `archive/`. Say so, and ask whether the material belongs to the department or
  project that runs work on it.

**No NAME**: every item is routed by what it says (Step 4).

Material that concerns an entity marked inactive in its anchor file is named in the plan
and asked about; a NAME that targets it directly is processed (core: **Index Protocol**,
point 5).

## Step 3 — Read before you write

For every entity that will receive material, in this order — the order is the core's, and
it is not cosmetic:

1. its **scope index** — none for the company;
2. its **`status.md` in full**, including the `AUTO` section — the entity's tasks in progress and blocked. The section only counts the other live tasks, so a task the material may belong to is looked up in the headers of the entity's own `tasks/` files (never `tasks/_archive/`), read with one filter:
   ```bash
   awk 'FNR==1{h=/^---\r?$/; next} /^---\r?$/{h=0} h && /^(id|title|status|start|due):/{printf "%s: ", FILENAME; print}' <entity>/tasks/*.md
   ```
3. its **`catalog.md`**, as the map of what `data/` already holds. A catalog long enough to
   fall under the core's **Long Files** is searched for the topic, not read whole;
4. the **extensions for this skill**, when they exist — the company's,
   `company/extensions/sa-ingest.md`, then, for an entity in a department, the department's,
   `<department>/extensions/sa-ingest.md`, which wins where the two differ (core: **Foundation
   Skills and Company Content**) — on content they win, on procedure this skill does.

Then the `data/` files the catalog points to for the topics the material touches. Never
`archive/`, `output/`, `communication/`, `status_archive.md` or `tasks/_archive/`: they are
put down, and what mattered in them was extracted when they were. The one way in is an
original a `zrodla` link names, when the note does not answer what the material needs
(core: **Entity Context Management**).

Then the material itself. A document or a transcript is read **in full** — skimming is how
the one decision taken in the last ten minutes of a meeting gets lost. A large export is
read with a script, not row by row (core: **Long Files**), and a number it yields is copied
as the script prints it (core: **A Value a Script Gives Is Copied, Not Recomputed**). A
recording or a video is not read: it is kept as it is, and its transcript, once there is
one, is material of its own.

## Step 4 — The plan, and the approval

Material goes to **the most specific entity it concerns** — a project before its
department. It is the rule the core applies to tasks, for the same reason: the board
somebody opens to work on a project is the project's. A NAME given at invocation is a
hint, checked against what the material says:

- material about several entities: each fact goes to the entity it concerns, and the
  original is settled once (Step 6), in the entity that took most of it;
- unclear: **ask — about the effect, not the folder** ("should this go to the client's
  file?", not "which directory?"). A misrouted fact is missing exactly where somebody looks
  for it.

What kind of material it is decides what happens to it. **The kinds are the inbox tool's
list** (`kinds` in the output of Step 1): you name the kind, and the tool works out from it
and from the file's size where the original stays (Step 6). By meaning, a kind turns into
knowledge like this:

| Kind, by meaning | What it becomes |
|---|---|
| transcript of a meeting or a conversation | findings merged into `data/`; state changes into `status.md`; commitments with an owner become task proposals; the original kept beside the meeting's notes where the repository keeps them, else in `archive/` |
| message — email, chat, an exported conversation — with a party outside the organisation | a file in `communication/`; what it settles goes to `status.md` and `data/` |
| message between people of the organisation (the people registry) — an exported internal chat, a forwarded note | never a file in `communication/`; what it settles goes to `status.md` and `data/`, the original to `archive/` |
| document from outside, data export, image that carries information, a person's note | its key facts, or the analysis, go to `data/`; the original to `archive/` |
| image used as input of a piece of work | the original to the input folder of that work |
| recording, video | not read; the original to `archive/`, or the station's store where the repository has no Git LFS (Step 6); its transcript is taken in as material of its own |
| a kind the repository hands to a process of its own | what the repository's extension of this skill says (Step 3) |
| technical copy, duplicate | nothing to extract; removed when settled |
| something made for the recipient — a proposal, a report we sent | not raw material — ask where it belongs (core: the boundary between `deliverables/`, `communication/` and `output/`) |
| no kind on the list fits, or unreadable | ask what should happen to it; it waits in `inbox/` — there is no default kind |

**The plan**, per file, in the mode the person chose: the entity; the facts going to
`data/` — which file, merged or new; the rows for `status.md`; the task proposals; the kind,
and where the original will stay — a repository path, or the station's store; and which
files are duplicates. **Collect every question — routing, kind, whose side the ball is on —
into the plan, before writing anything.** A run that writes half and then asks leaves a
half-ingested inbox when the answer is "neither".

Then the approval: one yes for the whole plan, or a yes or a no for each file. A file the
person turns down stays in `inbox/`, unsettled, and nothing is written for it. A plan the
person changes is shown again before it is written.

Without a person in the conversation (Step 1) the approval does not exist yet: the plan is handed over as it stands, and nothing is written, settled or removed from `inbox/` until a person approves it.

## Step 5 — Extract

**Durable facts go to `data/`.**

1. **Update before you create.** A topic that already has a file gets the new facts merged
   into it — added, corrected, enriched — not a second file beside it. Two files on one
   topic are two answers, and nothing says which is current.
2. Only a topic with no file gets a new one: a descriptive kebab-case name, and the front
   matter the core requires of a new file (core: **Context Files & Data Storage Rules**,
   rule 2).
3. Write what the material says, with where it comes from — who said it, when, in which
   source. Your own reading of it is not a fact from the source: it belongs in the report,
   not in `data/`. An inferred claim written there is read by the next agent as a settled
   one (core: **Trust**).
4. **Name the original.** Every `data/` file that took facts from the material carries
   `zrodla:` in its front matter — a list, one link per original: its repository path once
   settled, or `przyjecie:<intake id>` when it stays in the station's store (Step 6 prints
   the link to write). An existing list grows; a link already in it is not repeated. That
   link is the one way back to the original (core: **Entity Context Management**).
5. Update the date in every file you change.
6. **Leave `verified` alone.** Never add an entry of any kind, and never remove one. A file
   you changed that carries a confirmation now holds content that confirmation predates —
   name it in the report, so the user can review it and confirm it again if they want to.

**Changes of state and of who holds the ball go to `status.md`**, by the Status Protocol:

- The hand-written part takes **only 🔴 and 🟢**. A 🔴 row names the outside party we are
  waiting on; a 🟢 row closes a thread that has no task. A row is a headline plus a link to
  the `data/` file that holds the detail.
- **Never hand-write a task row.** What the material puts on our side — work with an owner,
  often with a date — is a task, and a task is a file. Propose it, and create it only on the
  user's yes, through the [`sa-tasks`](../sa-tasks/SKILL.md) skill (**New task**).
- An event covered by a live task of the entity — one in progress or blocked on the `AUTO`
  section, or any other found in the task headers (Step 3): propose the state change (the
  `sa-tasks` skill, **State change**). Do not write a row for it and do not flip the task
  yourself.
- The material does not say whose side the ball is on: ask; do not pick.
- The `AUTO` section is never touched. Update the board's date.

## Step 6 — Settle every original out of the inbox

The original leaves `inbox/` only through the inbox tool, and only for a file the person
approved:

```bash
tools/py tools/inbox/inbox.py settle "<file in inbox/>" --kind <kind> --to <path in the repository> --entities <entity path> [<entity path> …] --by <person>
```

**Every kept original gets `--to`** — a recording, a video and a file above the size threshold included; only a duplicate and a technical copy, which are removed, go without it. The tool works out the fate from the kind and the size: a duplicate and a technical copy are removed; a large file — a recording or a video at any size, any file above the threshold — goes to the path `--to` names with its content in Git LFS, or, in a repository with no Git LFS rules, to the station's store of raw material under the name of its checksum, and the tool then ignores `--to` and says so (`tools/inbox/README.md` → *Large files*); every other original goes to the free repository path `--to` names. It writes the settlement into the events ledger and prints the `zrodla` link for Step 5. It refuses an unknown kind, a taken or missing `--to` where the original stays in the repository, a file with no intake, and a large file it cannot put into Git LFS — a target in a folder taken out of Git LFS or ignored by git, a station without git-lfs. The file then stays where it is: say so, with the reason the tool printed, and never move it by hand.

Where `--to` points — the place of the file's kind, whatever its size:

- **a message** with a party outside the organisation — `<entity>/communication/`, under the core's naming, dated by the message
  itself. An original in Markdown or plain text **becomes** that file: settle it there,
  then add the core's front matter — inbound: `status: received`, `from:` the sender, `to:`
  you; a message you sent: `status: sent`, and no `from:`; `extracted: true` once Step 5
  has taken what the message settles, or straight away when it settles nothing. An original
  in another format (an `.eml`, a chat export) is converted into that file, and the
  original is settled to `archive/` like any raw file, because a conversion can drop
  headers and attachments. Where the repository's own rules put received messages somewhere
  else — during a migration, say — follow them;
- **a message between people of the organisation** (the people registry) — never `communication/`. Settle the original like any raw file, with the message kind and `--to <entity>/archive/YYYY-MM-DD_<original-name>`; what it settles still goes to `status.md` and `data/` (Step 5);
- **a transcript** of a meeting whose notes the repository keeps — beside those notes, as
  the repository's rules name it; otherwise `archive/`;
- **an image used as input of a piece of work** — the input folder of that work;
- **anything else** — a recording and a video included — `<entity>/archive/YYYY-MM-DD_<original-name>`, dated today, the day it
  was processed; pasted text — `<entity>/archive/YYYY-MM-DD_inline-<type>.md`
  (`inline-meeting-notes`, `inline-brief`), and once settled it gets a front matter carrying
  one `description:` line — what the text is, never where it came from, which the intake
  already holds.

Check that the target name is free before settling — whether it exists, nothing more: do
not open what is already there.

**A kind the repository hands to a process of its own** — a repository's extension of this
skill may name one, with the command that takes the file and what to pass it: run it after
the approval and before the settlement, report what it answered, and settle the original as
the extension says, whatever the process answered — the original is kept as a reference
either way.

## Step 7 — Update the entity's catalog and its index row

- **`catalog.md`** — an entry for every new file, an original settled into the repository
  included, and a corrected entry where a file's content has outgrown its description.
  Directories listed under `catalog_exclude_dirs` in the linter's config are referenced as
  folders, not file by file; look the list up there instead of assuming it — a new message
  in `communication/` needs its entry unless that folder is on it. An entry says what the
  file is and why to open it. It is not a summary of the file, and it never carries status.
- **The scope index** (Step 2) — nothing to write for an existing entity: the pre-commit hook sets
  its date of last activity from the commit; a new entity gets its row; the company has no row to touch. No state spelled out, and no section, row or line saying
  what this run did — not in the index, and not in a `_changelog.md` beside it. An index is
  an inventory of what the scope contains, not a log of what happened to it; the linter's
  `index-log` check holds that as an ERROR.
- **No summary file of the run** — not in `data/`, not anywhere. The report in Step 9 is
  the summary; `git log` and the register of intakes are the trail.

## Step 8 — Lint what you wrote

```bash
tools/py tools/context-lint/lint.py "<entity path>" --config tools/context-lint/config.yaml
```

One run per entity you wrote to, path and `--config` taken from the repository's own
`AGENTS.md`. Without the right `--config` the linter checks against the template's neutral
thresholds and tends to report a clean run. Findings this run caused — a missing catalog
entry, an undated archive name, a row in the wrong part of the board — are fixed now.
Findings that were there before are reported, not fixed: they are outside what the user
asked for.

## Step 9 — Report in the conversation

Nothing of this goes to disk. Per entity:

- how many items were processed, and where they came from — the inbox, pasted, pointed at;
- the `data/` files updated and the ones created, each with the `zrodla` it carries;
- the rows added to `status.md`;
- where each original went, as the tool's settlement printed it — a repository path, the
  station's store, removed as a duplicate or a technical copy;
- the proposals waiting on the user: new tasks, state changes of existing tasks, a change to
  the entity's own status that the material suggests;
- the files you changed that carry a `verified` entry;
- what is left in `inbox/`, and why — turned down, waiting for an answer, refused by the
  tool — and what waits on another station;
- the lint result.

Close with the suggested commit — one per entity, its scope the entity's folder name, its
message naming what the material settled rather than listing files (core: **Commit
Convention**). For example:
`docs(EXAMPLE_PROJECT): kickoff notes ingested — export format agreed, sign-off waits on the reviewer`.
Name the paths this run touched, so that only they get staged: other sessions may be
working in the same repository. When a settlement wrote a line into `.gitattributes`, the suggested commits start with that file, under the scope the tool's output names, before the commit that carries the file it covers. The commit itself is the user's, or `/sa-close-session`'s.

## What /sa-ingest does NOT do

- Does not read `archive/`, `output/` or `communication/` beyond an original a `zrodla` link
  names — it settles originals into them.
- Does not move, rename or remove anything in `inbox/` by hand — only the inbox tool
  settles, and only a file the person approved.
- Does not delete an original. The tool removes only a duplicate of a file already kept and
  a technical copy.
- Does not write a summary file of the run, and never adds a log of changes to an index.
- Does not create a task, change a task's `status`, or change an entity's status on its own
  — it proposes, and the user decides.
- Does not open an entity. A missing project is named.
- Does not write `verified` entries, nor entries of the events ledger — the inbox tool
  writes the intake and the settlement.
- Does not produce deliverables, messages, PDFs or agendas — that is work done in the
  conversation — and does not write into `output/`.
- Does not commit, and does not push.

## Output contract

Two results: the files written into every entity that received material, with every approved original settled, and the report in the conversation. A run is finished when both are there and the linter reports nothing the run caused.

| Result | Shape | Step |
|---|---|---|
| the approval | the mode the person chose — one plan, or file by file — asked before anything was read; a plan per file naming the entity, the facts for `data/`, the board rows, the task proposals, the kind and where the original stays, the duplicates; nothing written before the yes | Steps 1, 4 |
| durable facts | merged into the `data/` file that already holds the topic; a new file only for a topic with none — a descriptive kebab-case name and the front matter the core requires of a new file; `zrodla` in the front matter naming every original the facts came from; the date updated in every file changed; every `verified` entry exactly as it was | Step 5 |
| state | hand-written rows on `status.md` in 🔴 or 🟢 only, each a headline with a link to the `data/` file that holds the detail, a 🔴 row naming the outside party; the `AUTO` section untouched; the board's date updated | Step 5 |
| the original | settled by the inbox tool, with a settlement in the events ledger, every kept original with `--to` given: at the free repository path `--to` named — a message with a party outside the organisation in `communication/` under the core's naming with its front matter and `extracted: true`, anything else — a message between people of the organisation, a recording and a video included — in `archive/YYYY-MM-DD_<original-name>` or where the kind's place says, a large file with its content in Git LFS — or, in a repository with no Git LFS rules, a large file in the station's store; or removed as a duplicate or a technical copy | Step 6 |
| the map | a `catalog.md` entry for every new file outside the folders the linter's config lists under `catalog_exclude_dirs`; a new entity's row in its scope index, the date left to the pre-commit hook, and nothing else in the index changed | Step 7 |
| the report | in the conversation, per entity, the parts Step 9 lists, in its order; closed by the suggested commit — one per entity, its scope the entity's folder name, its message naming what the material settled — and the paths the run touched | Step 9 |

The run leaves no file summarising it, no line about it in an index or a `_changelog.md`, no hand-written task row, no task created or changed without the person's yes, no file moved out of `inbox/` other than by a settlement, and no commit.

The files are checked by the linter, run in Step 8 on every entity written to, with the repository's own `--config`: a finding the run caused is fixed before the report, one that was there before is reported. The settlements are checked by the inbox tool and by the events ledger's validator, which refuses the removal of anything but a duplicate or a technical copy. No script checks the report, nor whether a fact went to the right entity and says only what its source says — the person reading the plan and the report does, against the parts of Steps 4 and 9.

## Gates

| Act or rule | Where the run stops | Who judges | Registry row |
|---|---|---|---|
| writing into the entities — `data/`, `status.md`, `communication/`, `archive/`, `catalog.md`, the row in the scope index — and settling the originals out of `inbox/` | Step 4 — nothing is written or settled before the person approves the plan, in the mode they chose in Step 1. The write itself does not stop: a write to our own repository is traced by git, and a settlement by the events ledger | the person, on the plan; the write itself has no gate, by design | `write-to-our-repository` |
| removing an original | never by hand; the inbox tool removes only a duplicate of a kept file or a technical copy, on a settlement after the approval | the person, on the plan; the tool and the ledger's validator, on the kind | none of its own — a rule of the tool, held by its refusal and by the validator |
| a new task, a change to a task's state, a change to the entity's own status | Step 9, as a proposal; made only on the person's yes, through the task skill (`sa-tasks`) | the person | none of its own — a rule of this skill, held by proposing instead of writing; the write that follows the yes falls under the first row |
| the commit | Step 9, as a suggestion that names the paths to stage | the person, or the session-closing skill (`sa-close-session`) | `write-to-our-repository` |
| a `verified` entry, added or removed | nowhere — the run never writes one | the person, through the repository's confirmation tool (the core's **Trust**) | none — a core rule this skill holds by not acting |

Nothing in this skill sends anything out of the repository. An original is settled, never deleted by hand: the inbox tool moves it into the repository or into the station's store, and removes only a duplicate of a file already kept or a technical copy; a converted message keeps its original; a file from outside the repository is copied in, and its original stays where it was.

## Edge cases

**Handled**

- *Nothing waits on this station, but intakes of another station are unsettled.* Name them and stop: only that station holds the files (Step 1).
- *A NAME matches no entity, matches two, or names a file-shaped entity.* Step 2: write nothing and list the containers searched; name both and ask which; say that a file-shaped entity has no `data/` or `archive/`, and ask where the material belongs.
- *What you collected does not add up to `folder entities: N`.* Read the module's output again before writing anything (Step 2).
- *Material concerns an inactive entity.* Name it in the plan and ask; a NAME that targets the entity directly is processed (Step 2).
- *Text pasted with no name.* Save it through the tool's `paste` with its origin in the person's words, route it by its content and confirm the entity in the plan (Invocation, Step 4).
- *A file the person points at outside the repository.* Copy it into `inbox/` and take it in as pointed at; never move it (Invocation).
- *The template sits in a subdirectory, or the repository has its own contract and config.* Take the paths, `--schema` and `--config` from the repository's own `AGENTS.md` (Invocation, Step 8).
- *Material about several entities.* Each fact goes to the entity it concerns; the original is settled once, in the entity that took most of it (Step 4).
- *A duplicate.* Plan it as one, read nothing; the tool removes it on settlement and its settlement points at the original kept (Steps 1, 6).
- *A recording or a video.* Not read; settled with `--to` into the entity's `archive/` like any kept original — the tool keeps its content in Git LFS, or puts it into the station's store where the repository has no Git LFS rules — and its transcript is taken in as material of its own (Steps 3, 6).
- *The person turns down a file, or changes the plan.* Nothing is written for a file turned down, and it stays in `inbox/`; a changed plan is shown again before it is written (Step 4).
- *Something made for the recipient, or material no kind on the list fits.* Ask; the file waits in `inbox/` (Step 4).
- *The material does not say whose side the ball is on.* Ask; do not pick (Step 5).
- *An event covered by a live task of the entity.* Propose the state change through `sa-tasks`; write no row and do not flip the task (Step 5).
- *A file you changed carries a `verified` entry.* Leave the entry as it is and name the file in the report (Step 5).
- *A message in a format other than Markdown or plain text.* Convert it, and settle the original to `archive/` (Step 6).
- *The repository's own rules put received messages somewhere else.* Follow them (Step 6).
- *A message between people of the organisation.* Never `communication/`: what it settles goes to `status.md` and `data/`, the original to `archive/` (Steps 4, 6).
- *The tool refuses a settlement* — an unknown kind, a file with no intake, a large file it cannot put into Git LFS. The file stays where it is; name the refusal in the report, and take the file in again or correct the kind before settling it — for a large file, the reason the tool printed says what is needed: another target, or git-lfs on the station (Step 6).
- *A kind the repository hands to a process of its own.* Run what its extension names after the approval, then settle the original as it says (Step 6).
- *A large export, or a catalog long enough for the core's Long Files.* Read the export with a script and copy its numbers as printed; search the catalog for the topic (Step 3).

**Deliberately not handled**

- *Opening an entity the material needs.* Say that it is missing: a project is opened deliberately — one opened as a side effect of ingesting is one nobody decided on (Step 2).
- *Writing deliverables, messages, PDFs or agendas, or anything into `output/`.* That is work done in the conversation; this skill turns what arrived into knowledge.
- *Creating or closing a task, or changing an entity's status, on its own.* The decision is the person's; the skill proposes (Step 5).
- *Committing or pushing.* Other sessions may be working in the same repository; the commit is the person's or the session-closing skill's (Step 9).
- *Reading `archive/`, `output/`, `communication/`, `status_archive.md` or `tasks/_archive/` for context.* They are put down, and what mattered in them was extracted when they were; the one way in is a `zrodla` link (Step 3).
- *Taking in a file that lies on another station.* Only that station holds it; the run names it (Step 1).
- *Lint findings that were there before the run.* They are outside what the person asked for — reported, not fixed (Step 8).
- *Confirming the facts it writes.* A `verified` entry is the person's, written by the confirmation tool on their own confirmation.

**Unresolved — stop and ask**

- The repository has no inbox tool (`tools/inbox/inbox.py` is missing). Say so, and ask how the material should come in; never fall back to moving files by hand.
- The target name in `archive/` or `communication/` is already taken — Step 6 says to check that it is free, not what to do when it is not. Ask which name to use, without opening the file that is there.
- A department holds `<department>/extensions/ingest.md` — the name this skill used before it took the core's naming — instead of, or beside, the `<department>/extensions/sa-ingest.md` that Step 3 names. Ask which file is this skill's extension before reading either as binding.
- The facts of one raw source went to several entities in equal measure, so none took most of it (Step 4). Ask which entity keeps the original.

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-ingest.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. Record a case there when the person turned down what the run wrote — facts sent to the wrong entity, a second `data/` file on a topic that already had one (`rejected`); when they kept it after correcting part of it — a fact moved to another entity, a row rewritten, the ball's side changed, an inferred claim taken out of `data/`, a kind or a place of the original changed in the plan (`overridden`); when the material went into the knowledge base by hand or another way instead of through this skill (`bypassed`); when the layout module, the inbox tool, a move or the linter stopped the run, or the run stopped on a case of *Unresolved* (`failed`); when a step reached its result another way than this file describes, because the described way did not work — a path or a `--config` the repository's rules did not give (`workaround`); or when a better way to route or extract a kind of material was found (`better_way`):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-ingest --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
