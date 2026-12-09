---
name: sa-night-work
description: "Plans and runs a night without the person: their tasks and questions in a short evening window, sessions in waves at night, morning report. Use for 'plan the night', 'take 5 tasks tonight', 'what did the night do'."
metadata:
  contract: "1"
  area: user-guidance
  gates: "write-to-our-repository decyzja-o-zadaniu-z-karty-osoby zgoda-na-akt"
---

# /sa-night-work — a night without the person

- [Invocation](#invocation) · [Read first](#read-first)
- [Steps](#steps): 1. Candidates · 2. Questions · 3. Record before the start · 4. Start · 5. Night · 6. Morning
- [Output contract](#output-contract) · [Gates](#gates) · [Edge cases](#edge-cases) · [After the run](#after-the-run)

In the evening the person has a dozen or so minutes of attention, and at night nobody will answer. So everything that needs the person is settled in that window, and in the morning only what can be undone is left to review. Child sessions do the tasks; this session leads, and after each one's report it checks the result, records the state in the task file and archives that session. In the morning nobody goes back to the night sessions: the person goes through the tasks with this session, and the state is read from the files.

## Invocation

```
/sa-night-work <number of tasks, attention window in minutes, wishes>
/sa-night-work rano | morning
```

With no number of tasks — five. With no window — fifteen minutes. `rano` or `morning` goes straight to step 6; the person's word "morning" (or „rano”) asks for the same step.

## Read first

1. The lessons that bind this run:

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-night-work
```

2. Who the person is: the `person:` line in `CLAUDE.local.md`.
3. The settings the deployment picks in its extension file, in the section `## Settings` (declarations: [`settings.yaml`](settings.yaml)): `tools/py tools/extensions/extensions.py settings sa-night-work`. You take the values from the script's output, not from the extension's prose; exit code 1 — you stop and show the person its lines. **The plan file** is `plan_path` with `{person}` and `{date}` (the evening's date) filled in; with no settings `state/sa-night-work/<person>/night-<YYYY-MM-DD>.md`.
4. The previous night's plan in the plan file's folder — a task that stands in it as `waiting` or `failed` enters a second time only with a new answer from the person.

## Steps

### 1. Candidates

At most five minutes of the window; the full daily report is sometimes too slow for this.

```bash
tools/py tools/tasks/index_query.py --owner <person> --status live
```

Pick about ten by their titles and read the **whole** file of each, especially the end, because the state is there. A task passes when no row stops it:

| Question | Stops it |
|---|---|
| Can it be moved forward without the person? | it waits for a human's answer, a sign-in, a meeting, a screen, a read of production, a send |
| Can the result be looked at and undone in the morning? | it ends in a merge, a deployment, a message, a payment, a deletion |
| Is nobody doing it already? | it has `executor`, a live session, an open pull request or a change already merged — check the repository where the work lies, not just the note |
| Is it known when it is done? | there is only a topic, and the question from step 2 will not settle it |
| Does it stay out of the files another task of the night touches? | one of the pair stays for the next night |

An outside deadline comes first, then `priority`, then a task that one answer from the person unblocks. A task in which only a decision remains is a card, not a task for the night.

### 2. Questions

At most two rounds of `AskUserQuestion` with at most four questions each, every card understandable without the conversation, the recommendation first. You gather the matters from all tasks **before** the first round:

1. **Line-up** — the tasks with one sentence about the result of each, and the substitutes. The option description says plainly that each task will get its own session and how many there will be, and that after the report this session will check the result, record the state in the task file and archive the session. Choosing the option is therefore a request for those sessions and consent to their archiving.
2. **Acts outside** — what is allowed without the person (pushing a branch, a pull request) and what is not (a merge, a deployment, a send). With no answer, nothing is allowed.
3. **Files that need consent to their content** — by default the patch waits for the person.
4. **Decisions from the tasks** — numbers, scope, approval of a finished list.
5. **Computer and pace** — it stays on; all sessions at once, or in waves of three when the station is loaded.

You read the person's own free-text answer literally; when it can be read two ways and the person is still there, you ask. When the window ends, you start with what got an answer and take the rest off the night.

### 3. Record before the start

In this order, before the first session starts:

1. A note `## <date> — decision for the night <DD/DD.MM>` in the file of each task: the person's words in quotation marks, the scope of the night, the limits.
2. The plan file (*Read first*, item 3) in the shape from *Output contract*, and the check: `tools/py skills/sa-night-work/scripts/check_night_plan.py <plan> --phase evening --name-pattern <last part of plan_path>`. The section `## Zgody` (consents) carries the consents for the night next to the event log (item 3): every act outside that is allowed stands in it as a separate item with the person's words, and the consent to archiving the night's sessions from the line-up card the same way.
3. A commit of your own paths per scope, without pushing.

### 4. Start

One task is one session. The first to start is the one that works in another repository or may need a click — while the person is at the screen — and you check that it works. The brief of each session carries:

- the files to read in full and the definition of done, with the task number;
- the person's decisions from this night in their words, and the list of what is **not** allowed;
- "the person is not here, ask no questions; record a block, do the rest and end the turn with a report";
- its own working copy for code; the shared folder only for a document, with a commit of its own paths;
- for code and skills: a branch, a pull request within the limits of the consent, a review by a second model when one is available, no merging;
- a ban on values and hashes of secrets in the result, a ban on bypassing hooks, longer time limits;
- who records the state: a task file in the shared folder is changed only by the session working in that folder; the report of a session from a working copy or from another repository is copied there by the leading session;
- the end of work, when the night's result stands (a pull request, a commit, a document) or a block stopped it: everything in commits, the branch pushed within the limits of the consent, nothing running in the background, then the state note and the end of the turn;
- the state note: the heading `## <date> — night <DD/DD.MM>: state`, and under it the branch, the working copy, the address of the result, tests, decisions taken on its own, what is unchecked, decisions for the person with a recommendation, and where to start if the work had to be finished. It must be enough in the morning without opening the session; every session gives it in full as its report;
- "You do not archive yourself and you do not run `/sa-close-session`": the leading session archives after checking the result, and `/sa-close-session` asks questions nobody will answer at night.

A task in another repository gets the handover contract from the skill `sa-tasks` (*Hand a task outside*). A harness with no child sessions: the same brief is carried out by a subagent or by this session, task after task.

### 5. Night

- Before it goes quiet, set a backup wake-up with the harness alarm for a time after the night's expected end, because a session that hangs at the start will never report, and the alarm's turn ends the night's starts. A session with no trace of work after ten minutes: check its state; when it is stuck — `failed` with the reason.
- After a report, in order:
  1. the report in full from the session transcript (`list_events`): the app's notification carries only the beginning, and the transcript can be read also after archiving;
  2. the result, not the word: a pull request, a commit, a file, and in the session's working copy `git status` with no uncommitted changes;
  3. the plan row and — for a session from a working copy or another repository — the state note from the report in the task file; a commit of your own paths;
  4. archiving: `archive_session` with the session id. The app may reject the first call with the input completed with a `session` field — retry once with exactly that input. A second refusal or uncommitted changes in the working copy: the session stays, and `Wynik` (result) says why, without working around the refusal. Archiving leaves the branch and the working copy.

  In `Wynik` after the address stands `archived` or `not archived: <reason>` (the check script does not enforce this). A session that ended with no result, on a block, goes through the same steps: a `waiting` row with the block, the state note, archiving.
- **The next wave starts only in a turn after an event of the child sessions** — a report or the end of a turn of a wave's session — when, after the four steps after a report, no session of the wave is working.
- **The backup wake-up starts no session** — the app accepts a start only in the person's turn and in the chain of event turns after it (trial of 5.12): a wave's session with no report — `waiting`, "no report by the backup wake-up", stays for the morning; tasks of the next waves — `waiting`, "not started: backup wake-up turn". A refusal to start in another turn — `waiting` with the refusal verbatim in `Wynik`.
- You take no new decision at night: it goes to the plan row as a move for the person. The evening consent covers only the acts in the plan.

### 6. Morning

0. This session leads, resumed, or a new one with `/sa-night-work morning` (or `rano`) — both work from the files. **You do not resume the night sessions**: their state stands in the notes in the task files, and work to be finished goes to a new session with a brief from the state note.
1. Read the plan, the state of each result and the task files; do not rely on the memory of the conversation. A night session that is still alive first goes through the four steps after a report (step 5).
2. Fill in `## Rano` (morning): a line per task — the result with its address, the person's move, whose side the ball is on. A failure stands as plainly as a finished task.
3. `check_night_plan.py <plan> --phase morning --name-pattern <last part of plan_path>`, `tools/py tools/tasks/regen.py`, a commit.
4. The report for the person: a table `task → result → your move`, first what waits for their word, with a recommendation at each decision. You do not close a task without their word.
5. A finding outside the scope is a task of its owner in the registry, not an addition to the report. With the setting `out_of_scope: proposal` it stands in the report as a task proposal — owner, reason, evidence — and the task file is made only after the person's yes, in the *New task* mode of the skill `sa-tasks`.
6. At the end no session of the night is alive: from this session `list_sessions` with `linked: true`, from a new one — by the task titles. You archive any that remains on the person's word. Then `/sa-close-session` for this session's own paths.

## Output contract

The plan file at the path `plan_path` — with no settings `state/sa-night-work/<person>/night-<YYYY-MM-DD>.md` — with the date of the evening in the name:

| Part | What must stand |
|---|---|
| header | `description` |
| `## Zgody` | at least one list item with the person's words in quotation marks |
| `## Zadania` | a table `ID`, `Zakres`, `Wykonawca`, `Fala`, `Stan`, `Wynik` (ID, scope, executor, wave, state, result); `Stan` is `planned`, `running`, `done`, `waiting` or `failed` |
| `## Rano` | in the morning: a line with the number of every task from the table |

In the morning no row is `planned` or `running`, and every one has a non-empty `Wynik` — an address or a reason. `scripts/check_night_plan.py` checks this (`--phase evening` or `morning`; test `scripts/test_check_night_plan.py`). The script does not assess whether a task was fit for the night or whether the result is good — that is the person, in the morning. A task's state lives in its file; when it differs from the plan, the file is right.

## Gates

| Act | Where the run stops | Who rules | Row |
|---|---|---|---|
| the night's line-up, notes and dates in the tasks | step 2, the line-up card; recorded in step 3 | the person, by the answer on the card | `decyzja-o-zadaniu-z-karty-osoby` |
| pushing a branch, a pull request in another repository, every act outside | step 2, the acts card; step 3, the plan's `## Zgody` section before the start | the person, recorded in the plan's `## Zgody` before the start | `zgoda-na-akt` |
| archiving the night's sessions | step 2, the line-up card; step 5, after checking the result and recording the state | the person, by the answer on the line-up card | `zgoda-na-akt` |
| the plan, notes and commits in our repository | does not stop | no gate, by design | `write-to-our-repository` |

A merge, a deployment, a message to people, a write to a system of record and closing a task are off at night, unless the person named that act separately.

## Edge cases

**Handled**

- *The person left before the second round.* The night starts with the answers from the first; tasks with no answer wait for the next one.
- *There are fewer candidates than the person asked for.* You say how many and why; you do not fill up with weak ones.
- *A permission refusal stopped a session.* `waiting`, the refusal verbatim in `Wynik`, in the morning a ready command for the person; a refusal is not worked around.
- *The plan does not pass the check before the start.* You fix the plan, not the script; without a green result no session starts.
- *Another session changed the same files.* You do not touch its changes; the collision is a move for the person in the plan.
- *Archiving was rejected a second time.* The session stays, the refusal in `Wynik`, in the morning the person archives it with a click or a word in this session.
- *The computer went to sleep.* Rows with no result are `failed` in the morning with that reason, not a guessed state.
- *The backup wake-up, and a wave's session with no report.* `waiting` with the reason, with no attempt to start (step 5).
- *`plan_path` with no `{person}`.* A shared folder of plans; the checker gets the name pattern (step 3).
- *The settings script ends with exit code 1.* The night does not start; its lines go to the person.

**Deliberately not handled**

- *A start from a schedule, with no person in the evening.* Without fresh answers the night has no consents.

**Unresolved — stop and ask**

- The task lies in another person's scope.
- Carrying it out costs money, and the card did not cover that.

A case outside these lists is unresolved: in the evening you ask, at night you write it into the plan and take the task off.

## After the run

Lesson bank: `lessons/sa-night-work.yaml` in the repository root. You record a case when the person rejected the line-up or the result of the night (`rejected`), corrected the scope, a consent or the report (`overridden`), when something was done without consent or bypassing the plan (`bypassed`), when a session hung or the state in the report turned out untrue (`failed`), when a step had to be worked around (`workaround`) or a better way turned up (`better_way`):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-night-work --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not a case. A change to the skill is proposed through `sa-skill-creator`, and the person decides it.
