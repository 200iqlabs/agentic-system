# The lesson bank — format and rules

One file per skill. It holds what the skill's runs taught it, in two layers, and it is read and written only through `scripts/lesson_bank.py`: every command takes the skill's folder and finds the file itself, and `lesson_bank.py where <skill folder>` prints its path.

## Where the file lies

| The skill is | Its bank |
|---|---|
| a department's skill, or the repository's own | `lessons.yaml` beside its `SKILL.md` |
| a foundation skill (`sa-`, in the foundation's source) | `lessons/<name>.yaml` at the repository root |

A foundation skill's folder is not the deployment's: it holds the files the template ships, which every update overwrites, and in the repository that builds the template it lies in the folder that is published — so a bank inside it would sit among files the deployment does not own, and carry the deployment's cases into the public template. At the root it lies outside every path an update writes, and the template never carries it. No file there is an empty bank; the file is created with its first record.

A bank left inside a foundation skill's folder, under this name or the old one (`experience.yaml`), is never read. The validator reports it: an error when it holds records — move them with `git mv` to the path above — and a warning when it is empty.

## Why two layers, and why these

| Layer | Holds | Read by |
|---|---|---|
| **cases** | one short record per run that went wrong or was overruled, with a pointer to its trace | a person at review; the agent when distilling |
| **lessons** | what was distilled from the cases — rules, anti-patterns, exclusions — each with its state | a run of the skill, through `view`: the accepted ones, and only those |

The case is not the run's trajectory. The trajectory stays where it already is — the session transcript, the events ledger, the commit — and the case points at it. A bank that stored every run would be a second journal, and handing raw past runs to the agent that is doing the work makes its work worse, not better. What the case adds is the one thing the traces do not say by themselves: that this run was a failure of this skill, and in what way.

The file is named for its lessons: they are what a run is shown and what binds it, and the cases are the evidence under them — a run never sees a case. The lesson layer keeps what did **not** work beside what did. A refused lesson stays in the bank as the trace of the refusal, and an anti-pattern is a lesson in its own right — a skill that only ever records what succeeded learns the shortcuts.

## A light file, and only lessons worth having

The bank is not a record of what happened to the skill. It holds the two things that change the next run: **what to avoid**, because it leads nowhere or breaks something, and **what to do, and how**, to reach the goal. An event that teaches neither leaves no lesson — its case is closed with `no_lesson` and one line of why.

Prose is kept to a minimum, and the script holds the line: every text field has a limit in characters, and a record that goes over it is refused.

| Field | Limit |
|---|---|
| case: `what` | 300 |
| case: `no_lesson`, each `evidence` pointer | 200 |
| lesson: `observed` | 300 |
| lesson: `lesson`, `reason` | 200 |
| lesson: `applies_to`, `does_not_apply_to`, `loosens` | 150 |
| `words` — the sentence of the person's message that decides | 300 |

A lesson is one sentence a run can act on. What does not fit is not a longer lesson: it is a second lesson, or a change to the skill's own text, or material for a file beside the skill. What a run is shown (`view`) is lighter still — one line a lesson, without cases and without history.

## The file

```yaml
schema: lesson-bank/1
skill: sales-followup            # the skill's folder name
reviewed: '2026-03-11'           # the last time a person went through what was pending; optional
cases:
- id: 2026-03-04-alice-1         # <date>-<station's person>-<number>, given by the script
  date: '2026-03-04'
  signal: rejected
  what: The draft quoted last quarter's price; the person rewrote the paragraph by hand.
  evidence:
  - session:6f1c…
  recorded_by: agent
lessons:
- id: quote-the-price-list       # kebab-case, never reused
  # for: person:alice            # whom it is for — absent is everyone (see "Whom a lesson is for")
  kind: rule
  observed: Two drafts quoted a price that the price list no longer holds.
  lesson: Take every price from the current price list file, never from an earlier message.
  applies_to: Every draft that names a price.
  does_not_apply_to: A price the customer quoted to us — it is repeated as they wrote it.
  loosens: nothing
  cases:
  - 2026-03-04-alice-1
  state: accepted
  proposed_on: '2026-03-04'
  decided_by: human:alice
  decided_on: '2026-03-05'
  words: yes, always from the list
```

An unknown key is an error, in the header and in a record: a field added for completeness is how a format drifts without anyone deciding it.

## Signals — what makes a run a case

| Signal | The run |
|---|---|
| `rejected` | produced a result the person turned down |
| `overridden` | produced a result the person kept, after correcting or overwriting part of it |
| `bypassed` | did not happen — the work was done around the skill, by hand or another way |
| `failed` | did not reach its result: a gate stopped it, a check refused it, a step broke |
| `workaround` | reached its result by a way the skill does not describe, because the described way did not work |
| `better_way` | reached its result, and a better way to reach it was found |

Success is not on the list, on purpose. A run can go through because a check was skipped; a skill that learns from that run learns to skip the check. The bank therefore never grows because something worked.

A case carries: `date`, `signal`, `what` — one to three sentences: what was asked, what the skill did, what happened instead — `evidence` — at least one pointer: `session:<id>`, `event:<id>`, `commit:<sha>`, a path, a URL — and `recorded_by`: `agent`, `human:<id>`, or the process that wrote it. Where the repository's events ledger records workarounds, the ledger entry is the evidence of a `workaround` case.

The signal is a word of this table and no other — a person's correction of a result they kept is `overridden`, never `correction` — and every text field has a length limit the script refuses past. `lesson_bank.py case --help` prints the signals with their meaning and the limits of `--what` and `--evidence`, read from the script itself: look there before the call, whichever skill's *After the run* sends you.

A case that teaches nothing is closed with `no_lesson` and the reason. A case cited by a lesson is distilled. A case that is neither is **open**, and open cases are what the review goes through.

## Lessons

| Field | Holds |
|---|---|
| `for` | whom it is for: `everyone` — the default, written as no field at all — `person:<id>` or `station:<name>`; the section below says which and who decides |
| `kind` | `rule` — do this; `anti_pattern` — do not do this, and why it looked right; `exclusion` — this skill does not handle the case |
| `observed` | what was seen, in the cases — the fact, not the conclusion |
| `lesson` | the conclusion, in one imperative sentence |
| `applies_to` | where it holds |
| `does_not_apply_to` | where it does not hold, although it looks as if it should |
| `loosens` | what the skill would now skip or stop checking — a step, a check, a gate — or `nothing` |
| `reason` | an exclusion only, and required there: why the case is deliberately left out |
| `cases` | the cases it was distilled from — at least one |
| `state`, `proposed_on`, `decided_by`, `decided_on`, `words`, `folded_on` | where it stands, and who decided |
| `stays_unfolded` | an accepted lesson only: the id of the recorded decision that keeps it in force from the bank instead of folding it, written by `keep` — it goes on binding every run, and the listing of lessons to fold leaves it out and names the decision; `fold` and a withdrawal remove it |
| `rescoped` | every change of `for`, oldest first — `from`, `to`, `by`, `on`, `words`; absent while the scope never changed |

`applies_to` and `does_not_apply_to` may read `undetermined` when the cases do not say — that is honest, and the validator notes it; a guessed scope reads exactly like a known one.

`loosens` is the field that carries the warning of the whole mechanism. A lesson that makes the skill do more — one more check, a stricter rule — loosens nothing. A lesson that makes it do less — "skip the confirmation when…", "no need to verify…" — is how a learned shortcut enters a skill, and it is shown to the person marked as such. It may still be right; it may not be waved through.

## States

| State | Means | Binds a run |
|---|---|---|
| `proposed` | distilled, shown to a person, not decided | no |
| `accepted` | a person accepted it — `decided_by: human:<id>`, `decided_on`, and `words`, what they said | **yes** |
| `rejected` | a person refused it, or withdrew it later | never — it stays as the trace of the refusal |
| `folded` | its text now lives in the skill itself | through the skill's text, no longer from the bank |

Moves: `proposed` → `accepted` or `rejected`; `accepted` → `folded` or `rejected`; `folded` → `rejected`. Between two commits a lesson may make two of them — accepted and folded in one turn reaches the commit as `proposed` → `folded`, and the check at commit lets it through, because the folded record still carries who decided, when, and their words. A refusal is final: the same lesson is not proposed again as new, and a new case does not reopen it — the agent tells the person it came up again, and they decide. **No record is ever deleted**; the history of every move is git.

The agent never writes `accepted` or `rejected` on its own reading of the conversation. The entry is written for a decision the person gave, in their own message, about this lesson — and `words` carries that message as it was written.

## Whom a lesson is for

One file holds every lesson of the skill, and each lesson says whom it binds. A run is shown the lessons for everyone, for the person of its station and for the station itself; the rest is counted, not shown.

| `for` | When | Who decides on it |
|---|---|---|
| `everyone` (no field) | a rule of the process — it holds whoever runs the skill, wherever | any person |
| `person:<id>` | what one person prefers — the way they want a result laid out, the order they read in | that person |
| `station:<name>` | a workaround one machine needs — the described way does not work there, the same way works elsewhere | the person of that station, on it — only there can it be seen to hold |

**In doubt, the narrower scope.** A lesson for one station breaks no other machine, and a lesson for one person changes nobody else's run; either is widened later in one command. A workaround written as a lesson for everyone breaks the work of every machine where the described way works.

The person comes from the station file — `CLAUDE.local.md` at the repository root, the line `person: <id>` — and the station from the line beside it, `station: <name>`: a fixed name given once, not the host name, which on some systems changes with the network. A station that names no one, or has no name, sees the lessons for everyone, and the view says which line to add.

**A change of scope is a decision**, recorded the way a decision on a lesson is — by the script, with who, when and their words (`rescope`). It is decided by somebody who could decide on the lesson both before and after the change: a person widening their own lesson to everyone, the person of a station narrowing a lesson for everyone to theirs. A lesson that is somebody else's stays theirs — when it should hold for you too, propose your own lesson citing the same cases, or ask them to widen it. The lesson keeps every change in `rescoped`:

```yaml
- id: team-drive-path
  for: station:alices-mac
  …
  rescoped:
  - from: everyone
    to: station:alices-mac
    by: human:alice
    on: '2026-03-12'
    words: only on my machine — the drive is mounted elsewhere here
```

A refused lesson keeps the scope it was refused in, and a folded one lives in the skill's text, so neither changes scope. A commit that changes `for` without a new entry in `rescoped`, or rewrites an entry, is stopped by the validator.

**A workaround that is not the skill's** — a command that fails on one machine whatever skill runs it, a tool missing from a station — is no lesson of any bank: it is a fact of the station, in its file, or a workaround entry in the repository's events ledger where it keeps one.

## What a run reads

```
## Lessons that bind this run — `sales-followup`

**For everyone**

- **Do:** Take every price from the current price list file, never from an earlier message. · Applies to: Every draft that names a price. · Does not apply to: A price the customer quoted to us — it is repeated as they wrote it. (`quote-the-price-list`)

**For this station (alices-mac)**

- **Do:** Attach the price list from /Volumes/Shared/prices, not from ~/Shared. · Applies to: Every draft with the price list attached. · Does not apply to: A draft sent from another machine. (`price-list-path`)

Not shown: 1 accepted lesson(s) for other people or stations — to see them: `tools/py skills/sa-skill-creator/scripts/lesson_bank.py lessons skills/sales-followup --others`
```

Groups with nothing in them are left out; the last line appears only when lessons for other people or stations exist.

A run gets these lines one of two ways. The skill's *Read first* step runs `view` — it works in every harness, and it is a step an agent can skip; where no hook runs (a harness without hooks) it is the only way. Where the harness runs hooks, `lesson_bank.py hook` hands them over without that step: registered on the Skill tool, on the file-reading tool and on the prompt (in Claude Code, `PostToolUse` with the matcher `Skill`, `PostToolUse` with the matcher `Read`, and `UserPromptSubmit`, each running `tools/py <sa-skill-creator>/scripts/lesson_bank.py hook`), it reads the event, and when the event starts a skill that has accepted lessons — the tool's argument, a prompt that opens with `/<skill>`, or a read of the skill's `SKILL.md`, the way a role or a subagent opens a skill — it prints what `view` prints on that station as context the harness adds to the run. For any other event it prints nothing, and it never fails. The `Read` group filters in the shell before it starts the script — the event must carry a value ending in `SKILL.md` — because a file is read far more often than a skill is opened. A rule loaded by path (`.claude/rules/` with `paths:`) is not a third way: it arrives only when a file of the skill is read, never when the skill is invoked, and on a read the hook already carries the lessons.

## The review format

What `propose` and `pending` print, and what a person reads before deciding:

```
### `quote-the-price-list` — rule, for everyone, proposed 2026-03-04
- **Observed:** Two drafts quoted a price that the price list no longer holds.
- **Lesson:** Take every price from the current price list file, never from an earlier message.
- **Applies to:** Every draft that names a price.
- **Does not apply to:** A price the customer quoted to us — it is repeated as they wrote it.
- **Loosens:** nothing
- **Cases (1):**
  - `2026-03-04-alice-1` · rejected — The draft quoted last quarter's price; the person rewrote the paragraph by hand.
```

Show it as printed. The format is fixed so that a decision costs one reading: the same five lines in the same order every time, the evidence underneath. The labels come from the configuration (`labels`) where the people read another language; the order does not change.

## What does not belong in the bank

| This | Goes to |
|---|---|
| a run that went well | nowhere — it is not a case |
| an event that teaches nothing about what to avoid or what to do | a case closed with `no_lesson`, or no record at all when no signal occurred |
| the trajectory of a run | it stays in the transcript, the ledger, the commit; the case points at it |
| a rule that holds beyond this skill | where the repository keeps its rules; the case is closed with `no_lesson` naming where it went |
| a workaround for a command that fails on one machine whatever skill runs it | the station file, as a fact of that station, or a workaround entry in the events ledger; the case is closed with `no_lesson` naming where it went |
| a fact about the company, a customer, a price | the knowledge base |
| a rule the author wrote when building the skill | the skill's text — it had its approval when the skill was approved |

## Two stations, one bank

Records are appended, never rewritten, and a case id carries its date and the station's person, so two people recording cases on two machines do not collide on an id. If a merge conflicts at the end of a list, keep both entries. Lesson ids are chosen names; the script refuses one already in use. The bank is one file for every person and machine; what holds for one of them only is a lesson with its scope, not a second file.

## Size

The bank grows with failures, not with runs, so it grows slowly — but it does grow. The agent never reads the file whole: `view` gives a run what binds it, `pending` gives the review what waits, `lessons` lists every lesson on one line with its scope — refused and folded ones too — for the moment a new one is about to be proposed, and `lessons --others` only the lessons for other people and stations, for the moment one of them might hold here too. Folding is what keeps `view` short: a lesson that has proved itself moves into the skill's text and leaves the binding list.

## Accepted lessons bind every run

Moved here from the rules core (`FOUNDATION.md` → *Every Skill Has a Lesson Bank*, first stage of the core's budget): the core keeps the rule in short form, with its reason; this section holds the rest.


A skill keeps what its overruled runs taught it in a **lesson bank**, and every skill has one — foundation, department and company alike. **A lesson is an agent's conclusion that a person accepted, not a record of an event**: the cases beneath it are its evidence, and they never reach a run.

**Accepted lessons bind every run of the skill**, however it starts and whoever starts it — the main session, a subagent or a role. Where the harness runs hooks, they arrive on their own, as context added to the run: when the skill is invoked by the tool, by its slash command, and when its `SKILL.md` is read with the file-reading tool — the way a role or a subagent opens a skill.

Where no hook runs — a harness without hooks — run `tools/py <sa-skill-creator>/scripts/lesson_bank.py view <skill folder>` before the skill's work. It is the skill's own *Read first* step, and there it is the only way the lessons arrive.

Where a bank lies, what a lesson holds, and how a case is recorded and a lesson distilled and decided is the skill contract's: `skills/sa-skill-creator/contract.md` and `lesson-bank.md` beside it. A bank is written only through that skill's script, never by hand.

*Exception path:* the script fails or the bank cannot be read — say so, and run the skill on its text alone, naming that its lessons are unknown for this run. A lesson that seems not to fit the case in hand — its *does not apply to* decides; still unsure — follow it, name it in your answer, and record a case so a person decides, rather than bending it yourself.
