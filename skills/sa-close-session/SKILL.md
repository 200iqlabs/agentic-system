---
name: sa-close-session
description: "Session-closing ritual: decisions into status.md and data/, the session's tasks put to the user, indexes updated, lint, summary, one commit per scope. Triggers: '/sa-close-session', 'close the session', 'wrap up'. Sends no messages."
metadata:
  contract: "1"
  area: session-hygiene
  gates: "write-to-our-repository zamkniecie-po-commicie zgoda-na-akt"
license: PolyForm-Noncommercial-1.0.0
---

# /sa-close-session — the session-closing ritual

A deterministic order of steps — **the order matters**:
**scope → extraction → tasks → the three files → lint → sweep → summary → commit.**

The tasks come **before** the three files, because the board is written from the task
files: a closure recorded after the board has been written is a closure the board does
not show. Lint runs **after** the three files are updated, because it catches what the
agent missed. The sweep runs **after** `status.md`, because only then is it visible which
files contradict it.

The skill is **read-only towards the world**: it sends no messages, creates no new
deliverables, and modifies no files outside the detected scope (two exceptions: shared
`_index.md` files, and the links an archive move in Step 4 broke). Outside the repository it
changes only the person's calendar, where a deployment declares a reminders tool (Step 4a) —
one of the steps a deployment switches on by settings and contract keys (*Read first*, 3).

## Invocation

- `/sa-close-session` — detect the scope from git, run the full ritual.

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-close-session
```

2. The rules of session hygiene the ritual follows — the split between `/lint` and this skill, dead links in their fixed order, the scope of a correction, the commit convention in full — are in [`session-hygiene.md`](session-hygiene.md) beside this file; this file does not restate them.

3. The settings — the modes a deployment picks in its extension file, under `## Settings` (declared in [`settings.yaml`](settings.yaml) beside this file):

```bash
tools/py tools/extensions/extensions.py settings sa-close-session
```

Take every value from this output, never from an extension's prose. Exit 1 — a name the skill does not declare, a value outside its list, a block that cannot be read, in the company's file or a department's — stop and show the person its lines. Once Step 1 has the scope, a scope inside a department runs it again with `--department <the department's folder name>`, and that scope's steps take those values (until then a department's values sit under `unapplied`). Two keys a deployment declares elsewhere are read where they are used: `instance_tools` in the task contract (`tools/tasks/schema.yaml` — the deployment's own tools for session material and for reminders) and `enabled` in the close pass's settings (`tools/tasks/close.yaml`). No setting and no key → every step runs as written.

---

## The person's decisions go to the events ledger

The run stops for the person in three places: the scope (Step 1), each task the session moved (Step 3) and the scope's own closing skill (Step 7). Every answer there is a decision at a gate. Where the repository keeps an events ledger, write it there as one `decyzja` entry as soon as the answer comes, before what it decides is carried out — without the entry nothing tells a gate the person passed from one nobody stopped at. The person gets no extra question: the entry takes the answer they gave.

```bash
tools/py tools/events/append.py <<'EOF'
typ: decyzja
encja: <the entity the decision concerns, as a path from the repository root (departments/<DEPARTMENT>), never the scope's bare name; . when it covers several>
zadanie: <the task's id — Step 3 only>
co: <what the person decided, in one line>
przez: <the person who answered — the station's person, the `person:` line of CLAUDE.local.md>
EOF
```

- One entry per answer: the scope, every task answered in Step 3 — "Leave it" included — and the closing skill. The answers of one step go in one call, as a YAML list.
- None of the three releases an act the ledger records, so the entry carries no `zwalnia`. A decision that is consent to such an act — one with an intent written before it — carries `zwalnia` with the intent's id, or `odrzuca` for a no, in the order `tools/events/README.md` gives (*Intent → consent → result*).
- Only what the person said: a question left unanswered, or an answer you inferred, gets no entry.
- No ledger — the repository has no `tools/events/append.py` — say so in one sentence at the first stop, and go on.

---

## Step 1 — Detect the scope from git and confirm it

Goal: the list of touched entities is **derived**, not named by hand.

```bash
git status --porcelain          # working-tree changes (not yet committed)
git log --oneline -20           # recent commits
```

- **Scope = the entity folders** touched by (a) working-tree changes **and** (b) commits
  since the last close. Where entity folders sit is declared in the task contract
  (`tools/tasks/schema.yaml`: flat `entity_roots`, or departments with their projects
  and collections, and the company when the contract names it under `company`) —
  `tools/py tools/tasks/layout.py` prints the list. A path inside a department's project
  belongs to the **project**, not to the department: each is an entity with its own
  scope. A path inside the company folder belongs to the **company**, unless it lies in one of
  its projects or collections — then it belongs to that project or collection entity, as
  in a department.
- **File-shaped entities are files, not folders.** They have no `status.md` and no
  `catalog.md`; their state lives in a field inside the file. If the session touched
  them, treat them as one scope and skip steps 2–6 for them apart from the lint.
- Proxy for "the last close": the most recent commit that modified any `_index.md`
  (a close always updates an index). With the setting `last_close_trailer`, it is the most
  recent commit carrying that trailer instead (`git log -1 --format=%H --grep="^<name>: "`),
  and the commits of Step 8 carry it. When in doubt, show the user the `git log` range
  and ask which commit to count from.
- Map each path to its **canonical scope** per the `Commit Convention` table in
  `AGENTS.md` — `tools/py tools/commit-scope/commit_scope.py <paths>` reads the tables, where
  the repository has it. An entity's scope is its folder name unless a row says otherwise.
- **Put it to the user for confirmation**, e.g.:
  > "This session touched: **PROJECT_A**, **PROJECT_B** — close both?"

  Wait for confirmation before going further, and record it (*The person's decisions go to the events ledger*).
- **No changes** (clean working tree, no unclosed commits) → say there is nothing to
  close, and **stop**.

For each confirmed scope, run steps 2–6. The commits are split in step 8; a task closed in step 3 is committed at once.

---

## Step 2 — Extract the decisions

Sources: (a) files in the scope's correspondence folder — `communication_dir` in the
linter's config, `communication/` by default — with `extracted: false` or no
frontmatter, (b) decisions from the **current conversation** — commitments, dates,
amounts.

1. Find the unextracted messages:
   ```bash
   tools/py tools/context-lint/lint.py "<scope path>" --json
   ```
   (findings under the `extraction` check) — or read that folder directly.
2. For each, read the content and pull out what it settles:
   - changes of state and of who holds the ball → **`status.md`**
   - durable facts (amounts, scope, decisions) → **`data/`**
3. Set `extracted: true` in the message's frontmatter.
4. A message that settles nothing → `extracted: true` straight away, with no entries
   anywhere.

The content stays in `communication/` — nothing is deleted. Full convention:
`AGENTS.md` → `Communication Files`.

---

## Step 3 — Reconcile the tasks with what the session did

The session has just changed the world; the registry does not know it yet. This step asks
whether it should.

1. **Take the live tasks of the entities in scope from their task files** — the headers of the files directly in each entity's `tasks/`, never `tasks/_archive/`. The `AUTO` section of `status.md` is not that list: it gives a row only to tasks in progress and blocked and merely counts the rest, so a task nobody had picked up, which the session moved, would never reach this step from the board. One filter reads every header of an entity in one call:
   ```bash
   awk 'FNR==1{h=/^---\r?$/; next} /^---\r?$/{h=0} h && /^(id|title|status|start|due):/{printf "%s: ", FILENAME; print}' <entity>/tasks/*.md
   ```
   What is current or overdue is also in `/today <person|all>`, but it leaves out tasks with neither date, so it does not replace the files. Organisation-wide tasks: the same filter on the company's `tasks/` (`company` in the task contract).

   **With `instance_tools.session_material`** in the task contract, the deployment's tool gives the list instead, each task with its evidence: `tools/py <its path> --entity <the scope's entities> --since <the last close>`. Exit 1 — show its `errors` to the person and propose no state for a task without evidence; exit 2 — the tool did not start: say so in one sentence and take the headers as above. Its interface: `tools/tasks/SPEC.md` → *Instance tools*.
2. **Match them against what the session actually did** — the diff and the commits from
   Step 1, the decisions extracted in Step 2, and the conversation itself. For a task whose
   change entered through a pull request that was just merged, check before you propose
   anything whether the change is deployed (the page, the worker); put the result, and what
   you could not read, in the question.
3. **Propose only the ones you have a reason to touch, and give the reason as evidence** —
   a path, a commit or a quote from the conversation, named in the question; a proposal with
   no evidence is not made. One at a time, with
   **AskUserQuestion** and the options that fit the task's current state:
   `Closed` · `Picked up (start = today)` · `Blocked on <party>` · `Hand to <person>` · `Leave it`.
   Ask about `Hand to <person>` whenever the session leaves part of a task's work to another of our people — a note "for Alice" in the body reaches nobody — and never offer `Blocked on <party>` with one of our people as the party.
4. **Carry out only what the user accepted** — each answer recorded first (*The person's decisions go to the events ledger*) — **and commit a task you closed at once**, together with the work it closes and under the scope's commit rules — the close pass that the post-commit hook runs after that commit archives it (Step 4). Which field each answer writes — `status`,
   `closed`, `blocked_by`, `start`, `owner` — belongs to the `sa-tasks` skill (`State change`,
   `Pick up`, `Hand to a person`); this step does not restate it, and does not invent a `due` for a task it
   has just picked up.
5. **Leave the `AUTO` sections alone.** They are recomputed from the files you just
   changed.

**This step proposes; it never decides.** A commit naming an effect is evidence that
something shipped — not that a task is closed, because a task usually outlives the commit
that moved it. That is the `sa-tasks` skill's boundary ("you do not flip `status: done` on
the user's behalf"), applied at the moment the temptation is strongest: everything around
it in this ritual runs without asking, and the pull is to let this run too.

**Nothing to propose → skip the step silently.** Plenty of sessions move no task at all.

**No new tasks here.** Work that surfaced during the session and has no task does not get
one at close — name it in the summary (Step 8) and let the user open it deliberately. A
registry filling up with items nobody ordered stops being read, and closing time, when the
user wants to be finished, is the worst moment to ask them to triage.

**With the setting `new_tasks: propose`** the deployment asked for the opposite: an open
matter the session left — a commitment, a promise, a date, with its evidence — is proposed
as a new task in the same round of questions, and created only on the person's yes, by the
`sa-tasks` skill's *New task* mode. A matter with no evidence is still only named in the
summary.

The one task that does get opened at close is the **successor of a recurring one**, and it
is opened in Step 4 rather than here — because that is the step every closure passes
through, including the ones this session never proposed.

What this step leaves behind — a task marked `done` with a filled `closed` field, committed — is
exactly what the close pass after that commit consumes.

---

## Step 4 — Archive the closed tasks, then update the three index files

**Archiving is the hook's, not this step's.** After every commit the post-commit hook runs the close pass (`tools/tasks/close.py`) for the entities the commit touched: it opens the successor of each recurring task closed there, moves the `done` tasks into `_archive/`, repoints the links the move broke, writes the board's `🟢` row for a task closed recently when the board does not name it already, ages the oldest closed rows into `status_archive.md`, and commits exactly those paths. The tasks Step 3 closed were committed there, so the pass after that commit has archived them already; what a pass had to leave — a file with uncommitted changes at the time — is archived by the pass after the next commit touching the entity, the commits of Step 8 among them.

**Never archive by hand, and never run the pass before a commit.** The pass skips every file with uncommitted changes, so a run before the commit misses exactly the tasks the session has just closed.

**When the hook will not run the pass, the skill runs it.** First check whether it will: the pass may be switched off (`enabled: false` in `tools/tasks/close.yaml`), or the checkout may lack its post-commit starter (`tools/py tools/hooks/starters.py check --installer <hook_installer> --hooks <hook_names>`). Either way, run `tools/py tools/tasks/close.py entity <the scope's entity paths>` yourself after the commits of Step 3 and again after those of Step 8; a missing or foreign starter also puts the installer's command in the summary — the skill never runs the installer. The procedure and where each report goes: [`instance-steps.md`](instance-steps.md) → *Hook starters*.

Put the pass's lines in the summary — what it archived, which successor it opened (`ERROR` from the successor tool means a cadence it cannot compute: the task is archived all the same and the successor waits for the user), how many files it relinked, which rows it wrote and aged, and what it left; a file with somebody's uncommitted changes keeps its dead link, and the report names it.

**The knowledge check.** The report ends with a question about the archived tasks: does any of them carry knowledge for the knowledge layer — a fact, a finding, a way of working nobody should have to dig out of a closed task? Answer it; you do not have to check whether it was carried over already. When the answer is yes, open the task with the command the report prints (`close.py knowledge-task --source <id> --why "…"`) and name it in the summary.

**This step does not ask — not even about a successor.** The closure itself was decided
when the task was marked `done` — in Step 3, if this session closed it — so asking again is
an empty click. The successor was decided even earlier, when somebody declared the
recurrence: `repeat:` is that order, and a series the user wants to stop is stopped by
removing the field, not by answering a question at every closing. The user who wants a
series to end says so; the tool's line in the summary is where they see it continue.

Two reasons the successor sits here rather than in Step 3. A task closed by a session in **another
repository** arrives already `done` and is never proposed in Step 3 — so a recurrence
handled there would be skipped in exactly the case where the work was carried out
elsewhere, which is a normal week, not an edge case. And archiving is the moment the
previous task leaves every board: after it, nothing in the registry says the duty comes
back, and an occurrence that is never opened produces no overdue row, no warning and no
trace — the absence of a task is the one state no report can show.

**Only the entities in scope.** A task closed during this session is a changed file in its
own entity, so that entity is in scope by definition and the limit costs nothing day to
day. It bites only on closures left over from earlier sessions — and archiving those would
produce commits touching entities this session never opened, which is exactly what makes
`git log -- <path>` untrustworthy as a trace of what happened. Leftovers outside the scope
stay where they are; the index keeps them in its "closed, awaiting archiving" section, and
the session that touches those entities next will archive them.

Then the three roles, **never three copies of state**:

- **`status.md`** — the only source of truth. Flip rows according to what happened in
  the session: what shipped, what was sent, where the ball went. Legend: 🟢 DONE ·
  🟡 OPEN · 🔴 BLOCKED · ⚪ TODO. A 🟡/🔴 row **must name the party** being waited on.
- **`catalog.md`** — add new and moved files. It is a map of files, **not** status. A
  directory with its own `_index.md` is entered at folder level, not file by file.
- The scope's **`_index.md`** — one row per entity plus the date of last activity, which
  the pre-commit hook sets from the commit and you do not type. No
  state spelled out; that is what `status.md` is for. For a department's project that is
  the department's own `_index.md` (`AGENTS.md` → `Index Protocol`). The company has no
  row in any `_index.md` — for it this file is skipped.

Do not guess 🟡 vs 🔴 — when the material does not say whose side the ball is on, ask.

**Age the closed rows out** — the pass does it for every entity whose board was clean. A remaining row that is a paragraph rather than a headline — longer than `status_row_max_chars` (`tools/context-lint/config.yaml`), which lint check #17 flags — and a hand-written part still over `status_max_lines` are **not asked about here**: the linter reports them, and condensing one is decided with the user later. Name them in the summary; condense nothing unasked.

---

## Step 4a — The calendar of the tasks' reminders

Runs only with `instance_tools.reminders` in the task contract; without it, skip the step silently. The deployment's reminders tool lists the tasks changed since the last close and the tasks archived since then, in the scope's entities; the events of an archived task that is no longer live are removed without asking, every other removal and every anomaly is a question, and with no calendar connector the person gets the command and the list of actions instead. The procedure: [`instance-steps.md`](instance-steps.md) → *Calendar*; matching one task's events: the `sa-tasks` skill's *Reminders*.

---

## Step 5 — Lint and fix the ERRORs

```bash
tools/py tools/context-lint/lint.py "<scope path>" --config tools/context-lint/config.yaml
```

Run it with **Bash, not PowerShell** — PowerShell mangles the encoding of the output.

**Take the path and the `--config` from the repository's own `AGENTS.md` where it gives
them.** Where the tooling sits is a per-repository decision: a repository that keeps the
executables with the template and only its contracts under `tools/` needs a different path,
and there the line above fails outright — which is the harmless half, because it is loud.

The `--config` is the quiet half. The linter defaults to the `config.yaml` sitting **next
to the script**, so an invocation without it checks the repository against neutral template
thresholds instead of its own, and prints a clean, plausible report while doing it. The
thresholds it silently swaps out — closed-row length, `status.md` size, freshness windows —
are exactly the ones a repository tunes, so the run that skipped the flag is the run that
tells you everything is fine.

- **ERRORs inside the scope, in files this session changed → fix them** as part of the
  close: missing `catalog.md` entries, messages sitting in `deliverables/`, structural gaps.
  **Re-run the lint until there are zero ERRORs in this session's files.** An ERROR in a
  file this session did not change — one that carries another session's uncommitted
  changes, or one nobody here touched — is for its owner: leave it and name it in the
  summary (Step 8). When the owner's session no longer works (closed, archived, no movement
  for an hour), fix it yourself, committing only those files.
- **ERRORs outside the scope → report only.** That is a boundary, not laziness: fixing
  somebody else's entity in passing blurs the commit and ruins
  `git log -- <path>`.
- **WARNs → report without fixing** (freshness, an inbox inside an entity, a deliberate
  `extracted: false`, `status.md` size). Do not touch the `Last updated` date just to
  silence the freshness check.
- **Hundreds of ERRORs from one directory is a config signal**, not a repo signal.
  Raise it as a `config.yaml` problem; do not propose cataloguing a thousand files.

---

## Step 6 — Sweep stale data (decided later, with the user)

Review `data/` and `deliverables/` **in the scope folders only** for content that
contradicts the current `status.md`: expired proposals, plans superseded by newer ones,
assumptions that no longer hold.

- Build a list of **candidates**. Move nothing on your own, and do **not** ask about them now: the end of a chat is the moment such questions get skipped.
- Write the list as **one task** in the registry of the scope's entity (the `sa-tasks` skill, *Create*), owned by the person the station names, with no `start` and no `due` — one line per candidate: the file, why it looks stale, and the options `Move to archive/` · `Mark superseded-by:` · `Leave it`. Later, with the user, carry out only what they decided:
  - archive → `git mv <file> <scope>/archive/YYYY-MM-DD_<name>` plus a `catalog.md` update
  - superseded → add `superseded-by: <path>` to the frontmatter
  - leave → nothing
- Name the task in the summary. **Nothing disappears without the user's decision.** No candidates → skip the step silently.

**With the setting `sweep: ask`** the deployment wants the candidates settled now: one question per candidate, with the options `Move to archive/` · `Mark superseded-by:` · `Update from <source>` · `Leave it` — the update offered only when a file or message in the scope gives the new value, named in the option. Record each answer (*The person's decisions go to the events ledger*), carry out what was chosen — an update is an edit of the file, committed with its scope in Step 8 — and open no task.

---

## Step 7 — Conditional: the scope has its own closing skill

Some scopes carry domain knowledge this skill deliberately does not have — a CRM, a
billing system, an external register. When such a scope defines its own closing skill:

- **Propose** running it, wait for the decision and record it (*The person's decisions go to the events ledger*).
- **Do not perform its consistency checks yourself.** That skill knows the semantics of
  its external system; duplicating its checks here would push domain knowledge into a
  generic skill and produce two registers that drift apart.

Which scopes have one is recorded in `AGENTS.md` → `Session Hygiene`. No such scope in
play → skip this step **silently**.

---

## Step 8 — Summary and one commit per scope

1. **Draft the summary** — 3–5 sentences: what the session shipped, sent, or settled, and
   what was left open, the ERRORs left to their owners included (the file and whose
   session). This becomes the commit message.
2. **One commit per scope**, per the table in `AGENTS.md` → `Commit Convention`:
   ```bash
   git add <paths belonging to this scope only>
   git commit -m "<prefix>(<SCOPE>): <what was shipped/sent/settled>" -- <the same paths>
   ```
   - Name the paths in the commit too: without them git commits everything staged in the index, which parallel sessions share — another session's staged files included.
   - A file in the scope that carries another session's uncommitted changes (a scope's `catalog.md`): commit only your own fragment, never the other session's rows — build the commit from a temporary index (`GIT_INDEX_FILE=<tmp> git read-tree HEAD`, the file as `git show HEAD:<file>` plus your own rows at the moment of the commit), then `git reset -q -- <file>` in the shared index. The steps are the exception path of the foundation rule `po-commicie-sciezka-zdejmij-dolozone-przez-hook`.
   - A multi-scope session → **separate commits per scope**, each covering only its own
     scope's files. That is what keeps `git log -- <path>` a trustworthy trace of status.
   - A shared `_index.md`: when one scope's row changed, include it in that scope's
     commit. When several scopes touched the same file and it cannot be split cleanly,
     make a separate commit with a system scope.
   - The close pass has committed on its own after every commit; its commits are not repeated here. Where it does not run (Step 4), run it now, after these commits.
   - With the setting `last_close_trailer`, every commit here ends with the trailer `<name>: <today, YYYY-MM-DD>` — the mark Step 1 of the next close counts from.
   - The commit message **names the effect**; it does not enumerate files. "sent the API
     integration proposal to the client", not "update deliverables".
   - Changes to `tools/`, `skills/`, `AGENTS.md`, `CLAUDE.md` → a system scope.
3. **The ritual does not push, and does not ask the user to.** Synchronisation belongs to
   the commit, not to the close — a commit happens in every working session, a ritual does
   not. Where the
   repository synchronises after every commit, the commits above are already on their way.
   Where it does not, say in the summary that they are local and name the repository's own
   way to send them. Push, or open a PR, only when the user asks.

---

## Hard boundaries

- Does **NOT** send messages through any channel.
- Does **NOT** create new deliverables.
- Does **NOT** modify files outside the detected scope. Two exceptions: shared `_index.md` files, and the links the close pass repoints because an archive move broke them.
- Does **NOT** change `status: draft` to `sent` in `communication/` — a finished draft
  stays a draft until a human sends it.
- Does **NOT** archive 🔴 rows — they are live state, not closing history — and does
  **NOT** edit rows already sitting in `status_archive.md`.
- Does **NOT** archive `done` tasks belonging to entities outside the detected scope,
  even when it can see them waiting.
- Does **NOT** flip a task's `status` on its own judgement — Step 3 proposes, the user
  decides — and does **NOT** invent a `due` for a task it has just picked up.
- Does **NOT** open new tasks for work that surfaced during the session. It names them in the summary; opening them is the user's call. Four exceptions: the successor of a task carrying `repeat:` — that work was ordered when the recurrence was declared, so the close pass creates it without asking — the knowledge-transfer task, opened when the answer to Step 4's knowledge check is yes, the task of Step 6 listing the stale-data candidates for the user's decision, and, with `new_tasks: propose`, a task the person accepted in Step 3.
- Does **NOT** run the hook installer — it gives the person its command (Step 4).
- Does **NOT** change the person's calendar beyond the consequences of the task changes the person accepted and the reminders of the tasks archived since the last close (Step 4a).
- A problem in a folder outside the scope → report it, do not fix it.

## References

- Lint: `tools/context-lint/` (`README.md` = the check catalogue, `config.yaml` =
  thresholds and exceptions).
- Conventions: `AGENTS.md` → `Status Protocol` (the `status_archive.md` rule and the
  closed-row threshold live there), `Communication Files`, `Commit Convention`,
  `Session Hygiene`.
- The task model, and which field each state change writes: `AGENTS.md` → `Task Registry`
  and the `sa-tasks` skill (`State change`, `Pick up`).

## Output contract

A close leaves three things behind, and none of them is new work: the scope's files brought in line with what the session did, commits that name the effect, and a summary for the person.

| Result | Shape | How it is checked |
|---|---|---|
| the scope's files | the board, the catalog and the scope's index updated as Step 4 says; every message Step 2 handled carrying `extracted: true`; task fields changed only as the person answered in Step 3, each proposal with its evidence, and with `new_tasks: propose` the new tasks the person accepted; the stale-data candidates in one task for the person's decision, nothing moved — or with `sweep: ask` each one settled as the person answered (Step 6); where the repository keeps an event ledger, the person's answers at Steps 1, 3 and 7, one `decyzja` each | the linter, with the repository's own `--config` (Step 5): zero ERRORs inside the scope; ERRORs outside it and every WARN are reported, not fixed |
| the close pass's work | archived tasks, successors of recurring ones, repointed links, the board's closed rows and the aged ones — in the pass's own commits, run by the hook or, where it will not run, by the skill (Step 4); a knowledge-transfer task when Step 4's knowledge check answered yes | the pass's own report: one line per entity, and one per thing it left (Step 4) |
| the calendar, with a reminders tool | the events of the tasks changed and archived since the last close brought in line with the tasks; anomalies and other removals left for the person's answer (Step 4a) | the reminders tool's output against the events read with the calendar connector |
| the commits | one per confirmed scope, `<prefix>(<SCOPE>): <what was shipped/sent/settled>` per the repository's `Commit Convention` table, with the explicit paths of that scope only; a shared index committed as Step 8 says; nothing pushed | the message names the effect, not the files |
| the summary for the person | 3–5 sentences on what the session shipped, sent or settled and what was left open; then the close pass's lines; the stale-data task when Step 6 opened one, and the long rows the linter flags; the lint findings left for others; the work that surfaced and has no task; the installer's command when a hook starter is missing or foreign; the calendar's changes and the questions waiting; whether the commits are local, and the repository's way of sending them — and in the final message, the report of a pass the skill ran after Step 8 | the person reads it |

May not appear in the summary or a commit message: a list of touched files in place of the effect.

A close is finished when the person has confirmed the scope, the linter reports zero ERRORs inside it, every scope has its commit, and the summary has been given. No script checks the close as a whole: the linter checks the files, the close pass reports what it left, and the person reads the summary.

## Gates

| Act or rule | Where the run stops | Who judges | Registry row |
|---|---|---|---|
| writing the scope's files — the board, the catalog, the index, `data/`, a message's `extracted:` flag, a knowledge-transfer task — and one commit per scope | it does not stop for the write: a write to our own repository is traced by git | no gate, by design | `write-to-our-repository` |
| the close pass's commits — after every commit, by the hook, the commit of the tasks Step 3 closed among them | it does not: the pass commits only the paths it wrote, never touches a file with uncommitted changes, and does not push | no gate, by design; the pass's script holds those limits | `zamkniecie-po-commicie` |
| which entities the close covers | Step 1, until the person confirms the scope | the person | the skill's own stop — below |
| a task's state — closed, picked up, blocked, handed to a person | Step 3, one question per task; only what the person accepted is written | the person; the skill proposes and never decides | the skill's own stop — below |
| condensing a closed row that is a paragraph, or more of a board past its line backstop | not at the close: the linter flags the row (check #17) and the person decides it later (Step 4) | the person | — |
| moving a stale file to `archive/`, marking it superseded, or updating it | not at the close: Step 6 writes the candidates into one task, and nothing moves until the person decides — except with `sweep: ask`, where Step 6 asks one question per candidate and carries out only the answer | the person | — |
| a new task for an open matter, with `new_tasks: propose` | Step 3, one question per matter, with its evidence; created only on a yes | the person | the skill's own stop — below |
| changing the person's calendar | Step 4a: the consequences of a task change the person accepted, and the removal of an archived task's events, go without a separate question; every other removal and every anomaly waits for the person's answer | the person, through the task change or the question | `zgoda-na-akt` |
| installing the git hook starters | not in this skill: Step 4 gives the installer's command and never runs it | the person | `instalacja-hakow-gita` |
| running the scope's own closing skill | Step 7, until the person decides | the person; that skill's checks and gates are its own | — |
| pushing the commits, or opening a pull request | not in this skill: the ritual does not push (Step 8) | the person — only when they ask | `write-to-our-repository` |
| sending a message, or flipping a draft in `communication/` to `sent` | not in this skill: it sends nothing, and a finished draft stays a draft (*Hard boundaries*) | the person, with their consent recorded before the act | `zgoda-na-akt` |

The stops for the person in Steps 1 and 3 guard writes to our own repository, which have no gate by design (`write-to-our-repository`): they are this skill's own rule, held by the question put to the person, and no registry row records them. Each answer at Steps 1, 3 and 7 goes to the events ledger as a `decyzja`, where the repository keeps one (*The person's decisions go to the events ledger*). The other hard boundaries — no file outside the scope beyond the two exceptions, no new deliverable, no 🔴 row archived, no `done` task archived outside the scope — are held by the procedure and by the close pass, not by a gate: they guard no act beyond a write to our own repository.

## Edge cases

**Handled**

- *Nothing to close — a clean working tree and no commits since the last close.* Say so and stop (Step 1).
- *It is unclear which commit was the last close.* Show the `git log` range and ask which commit to count from (Step 1).
- *A file-shaped entity was touched.* It is one scope; Steps 2–6 are skipped for it apart from the lint (Step 1).
- *A path inside a department's project.* It belongs to the project, a scope of its own (Step 1).
- *A path inside the company folder.* It belongs to the company, a scope of its own with no index row (Steps 1, 4).
- *A message that settles nothing.* `extracted: true` straight away, with no entries anywhere (Step 2).
- *No task to propose, no stale candidate, no scope with its own closing skill, no proposal whose result the session settled.* The step is skipped silently (Steps 3, 6, 7, 8).
- *Work surfaced in the session and has no task.* It is named in the summary; no task is opened (Step 3).
- *A task closed in another repository arrives already `done`.* The close pass archives it and opens its successor all the same (Step 4).
- *The successor tool prints `ERROR` — a cadence it cannot compute.* The task is archived anyway, the successor waits for the person, and the line goes into the summary (Step 4).
- *A file with somebody else's uncommitted changes.* The close pass never touches it, it keeps its dead link, and the report names it (Step 4).
- *Closures left over from earlier sessions in entities outside the scope.* They stay where they are; the next session touching those entities archives them (Step 4).
- *The material does not say whose side the ball is on.* Ask; never guess 🟡 against 🔴 (Step 4).
- *A task closed in Step 3.* Committed at once with the work it closes; the close pass after that commit archives it — never by hand (Steps 3 and 4).
- *A closed row longer than the threshold, or a board past its line backstop.* Not asked about at the close: the linter flags it and the person decides it later; name it in the summary (Step 4).
- *Stale-data candidates.* One task listing them, for the person's decision; nothing moves now (Step 6).
- *The knowledge check answers yes.* Open the task with the command the report prints, and name it in the summary (Step 4).
- *ERRORs outside the scope, and every WARN.* Report them; do not fix them (Step 5).
- *An ERROR inside the scope, in a file this session did not change.* Left to its owner and named in the summary; fixed by this session only when the owner's session no longer works (Step 5).
- *Hundreds of ERRORs from one directory.* A configuration signal, raised as one (Step 5).
- *The repository keeps its tools elsewhere, or tunes its own lint thresholds.* Take the path and the `--config` from the repository's own `AGENTS.md` (Step 5).
- *The repository keeps no event ledger.* No decision is recorded — say so in one sentence at the first stop.
- *A shared `_index.md` touched by several scopes and impossible to split.* A separate commit with a system scope (Step 8).
- *The repository does not synchronise after every commit.* Say the commits are local, and name the repository's own way to send them (Step 8).
- *No settings, no `instance_tools`, the pass on, every starter in place.* Every step runs as written; only the evidence in each Step 3 proposal is new. The cases of the steps a deployment switches on: [`instance-steps.md`](instance-steps.md) → *Edge cases*.

**Deliberately not handled**

- *Sending a message, or turning a draft into a sent one.* A message leaving the repository is the person's act (*Hard boundaries*).
- *Creating a deliverable.* The skill is read-only towards the world: it records what the session did, it does not make new work.
- *Fixing anything outside the scope.* It blurs the commit and ruins `git log -- <path>` as a trace (Step 5).
- *Archiving `done` tasks of entities outside the scope.* Commits touching entities the session never opened would make `git log -- <path>` untrustworthy (Step 4).
- *Opening a task for work that surfaced, unasked.* A registry filling up with items nobody ordered stops being read, and closing time is the worst moment to triage; a deployment that wants it says `new_tasks: propose`, and even then each task waits for the person's yes (Step 3).
- *The consistency checks of a scope that has its own closing skill.* That skill knows its external system; duplicating its checks here produces two registers that drift apart (Step 7).
- *Pushing.* Synchronisation belongs to the commit, not to the close (Step 8).
- *Archiving 🔴 rows, or editing rows already in `status_archive.md`.* A 🔴 row is live state, not closing history (*Hard boundaries*).

**Unresolved — stop and ask**

- A touched path that no row of the repository's scope table covers — ask which scope it belongs to and propose the row; never invent or borrow a scope.
- The close pass or the linter fails, or prints something Step 4 or Step 5 does not describe — show the output as printed and ask whether to go on without it.
A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-close-session.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. Record a case there when the person rejected the scope, a proposed task state or the summary (`rejected`); when they corrected the summary, a commit message, or a row or a verdict the close wrote (`overridden`); when a file was written past one of the person's stops in Steps 1, 3, 4 or 6, a decision at a stop went unrecorded, or a scope was committed with ERRORs left inside it (`bypassed`); when the close pass, the linter, the settings script or a commit stopped the run (`failed`); when a step had to be worked around — a tool path or a `--config` that did not hold, a pass that had to be run again (`workaround`); or when a better order or way was found (`better_way`):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-close-session --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
