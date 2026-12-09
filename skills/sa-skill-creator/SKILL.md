---
name: sa-skill-creator
description: "Builds a skill under the skill contract (layout, output contract, gates, edge cases, lesson bank) and runs its learning loop: records a case when a run was overruled, distils lessons for a person. Use for \"create a skill\", \"the skill got it wrong\"."
metadata:
  contract: "1"
  area: skills
  gates: "zmiana-skilla"
---

# Skill creator

A skill is a repeatable way of working that improves with use — and a skill that improves itself without review gets worse, not better. A skill that learns from its own successful runs stores the shortcuts those runs took: a run that went through because a check was skipped teaches skipping the check. So every skill built here carries the same four things from its first day — a result a script can check, named gates, named ways out of a case it does not know, and a **lesson bank** — and nothing it learns binds a run until a person has decided on it.

This skill does three jobs: it **builds** a skill to that contract, it **keeps the bank** of any skill under the contract, and it **checks** a skill's shape with a script. The script checks shape only. Whether a rule in a skill is a good rule is a person's judgement, and stays one.

## Invocation

```
/sa-skill-creator <what you want>
```

| The request is about | Mode |
|---|---|
| a new skill — "create a skill for…", "turn this conversation into a skill" | **create** |
| a run that went wrong or was overruled — "the skill got it wrong", "I did it by hand instead" | **case** |
| what the cases teach — "what should change in this skill" | **distil** |
| what waits for a decision — "what did the skills learn", the weekly review | **review** |
| an older skill — "bring this skill under the contract" | **adopt** |

The files beside this one, read when the step names them:

| File | Holds | Read it |
|---|---|---|
| `contract.md` | the skill contract in full — what each part must contain and why, what the validator checks, the configuration keys | in **create** and **adopt**, before writing |
| `lesson-bank.md` | the bank's format — where it lies, signals, lesson fields, states, the review format, what does not belong in it | in **case**, **distil** and **review**, before writing |
| `skill.template.md` | the skeleton of a skill under the contract | in **create**, as the starting file |
| `foundation-processes.yaml` | the foundation's processes — the list a department keeps under `processes` in its marker file | in **create** and **adopt** of a foundation skill, for its name and area |
| `scripts/validate.py` | the validator | run it, do not read it |
| `scripts/lesson_bank.py` | the one reader and writer of a bank | run it, do not read it |

Run every command from the repository root. `<this folder>` stands for the path of this skill's folder from that root, and `<skill folder>` for the path of the skill you are working on. What belongs to the repository — its other skill sources, the section names in its language, the words of the review format — is in `tools/skills/config.yaml` when the repository has one; both scripts find it by themselves, in the repository of the skill they are given.

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs of this skill went wrong:

```bash
tools/py <this folder>/scripts/lesson_bank.py view <this folder>
```

2. The file the table above names for your mode, before the step that needs it.

## Create

Write the skill in the language its users work in; keep code, file names and header keys in English.

**0. Is it a skill at all.** A skill is a procedure chosen by its description and loaded on demand. Check:

| What you were asked for is | It is not a skill — it is |
|---|---|
| a rule that holds in every piece of work | a line in the rules file |
| a reaction that must happen unconditionally, without anyone choosing it | a hook |
| content made once and never rerun | a document |
| something nobody has yet done by hand | not ready — do it by hand once, then come back with the trace |
| a runner, a dependency, a large asset | a tool folder, which a thin skill routes to |

**1. Gather.** From the conversation, the repository and — only for what neither holds — the person: the job in one sentence; the phrases somebody would use to ask for it; what it is given; what it returns and who or what reads the result; every act it performs that cannot be undone or that leaves the repository; which layer it belongs to — one department; the whole company, when no department runs the work; the foundation, only when you maintain the template — and from that its name prefix; whether it belongs to one of the layer's processes — a department lists them under `processes` in its marker file (`box.yaml`), the company in `company/company.yaml`, the foundation in `foundation-processes.yaml` beside this file; and from that its name and its area of responsibility, by the standard in `contract.md`, part 2. A skill of a process takes the process as its area and is named `<prefix>-<process>-<work>`, or `<prefix>-<process>` when it is the whole process. A skill outside any process is named `<prefix>-<work>`, and its area comes from the repository's list of areas where it has one — otherwise it is named after the kind of work one role would answer for, not after the skill (`skills`, `roles`: several skills may share one). Say the name and the area in step 8 as your choice. When the request names something the repository does not hold — a folder, a file, a system — do not create it for the skill: make it an input, and put the question to the person in step 8. When the source is a conversation that already did the job once, name what that conversation knew and the skill will not: files read along the way, rulings the person gave, facts from earlier turns. Each becomes a required input or a file the skill reads first.

**2. Lay out the files.** `SKILL.md` holds the procedure and what routes to everything else; material read on demand goes into files beside it, each named in `SKILL.md` with when to read it; heavy machinery goes outside the skill. A department's skill lies in `<department>/skills/<name>/`, and its prefix is the one the department's marker file (`box.yaml`) declares. A company skill lies in `company/skills/<name>/`, with the prefix `company/company.yaml` declares; when that file does not exist, ask the person for the company's prefix — a short word naming the company layer (for example `company`), not the company's name — and create the file with `prefix:`, and `processes:` when the person names processes. A foundation skill lies in the foundation's source with the prefix `sa-`. An own skill never goes into the foundation's source: every update from the template writes there, and overwrites an own skill the day the template ships one of the same name. What the skill writes when it runs goes to the entity it works for, by the entity layout of the repository's rules — never into the skill's folder. The split, the header fields and the limits: `contract.md`, parts 1 and 2. Start from `skill.template.md`.

**3. Write the output contract.** What the skill returns and in what shape, so that a script — not a reading — can tell a finished result from an unfinished one: a file at a named path with named header fields, a table with fixed columns, a record in a named system, a block with fixed labels. When the result is a file or a record, write the check as a small script with its test into `scripts/` beside the skill — `scripts/check_<what>.py` and `scripts/test_check_<what>.py`, the test run from the repository root with `tools/py -m unittest <skill folder>/scripts/test_check_<what>.py` — and name both in the section. `contract.md`, part 3.

**4. Place the gates.** List the irreversible acts and the rules the skill must hold. For each, settle who judges, in this order: a script when the rule can be written as one; otherwise a person. Name each gate in kebab-case after the act it guards — or, for a gate that holds a rule and guards no act, after the rule (`quote-the-price-list`) — and describe it in the *Gates* section — that section is then its only record, and you say so in step 8. A gate may be split: a script computes what can be computed and a person judges the rest — write both. An act the skill leaves to a person — the skill drafts, the person sends or pays — is still a gate of the skill: list it, with that person as the one who judges, because the act rests on what the skill produced. A skill that only reads writes `none`. A department's skill that needs data from a block of its department's onboarding also writes its name into that block's `blocks`, in the same change (the last paragraph of part 4). `contract.md`, part 4.

**5. Write the ways out of an edge case.** Three, by name: **handled** — a rule in the skill says what to do; **deliberately not handled** — an exclusion that says so, with the reason; **unresolved** — stop and ask. Silence is the fourth way and it is the error: a skill that meets a case it does not know and carries on has just invented a rule nobody approved. `contract.md`, part 5.

**6. Close the loop.** Create the bank and write the section that sends a run to it:

```bash
tools/py <this folder>/scripts/lesson_bank.py init <skill folder>
```

For a foundation skill `init` writes nothing: its bank is `lessons/<name>.yaml` at the repository root, created with its first record, because the skill's folder holds the files the template ships, which every update overwrites — and where the template is built, that folder is published. The skill's *After the run* section names the bank — `lessons.yaml` beside it, or `lessons/<name>.yaml` for a foundation skill — the signals that make a run a case, and the command that records one; its *Read first* section has the command that shows a run the lessons that bind it. Replace the two placeholders the skeleton leaves in those commands with real paths from the repository root — the validator refuses a skill that still carries them. `contract.md`, part 6.

**7. Validate.**

```bash
tools/py <this folder>/scripts/validate.py --require-contract <skill folder>
```

Exit code 0 is the condition for the next step, not a formality: fix what it names and run it again. A warning is read and either fixed or left with a reason you can state.

**8. Put it before a person.** A new skill is a change to what the system does, so a person approves its content before it is linked and committed. Show, in this order: the header; the output contract; each gate with who judges it; the exclusions; what you chose yourself and what you could not settle; the validator's last line — and ask for the approval in one sentence. Until the person's own message approves the skill, it stays unlinked and uncommitted — also when another agent started you and its brief says the agent decides and the person only receives the result: such a brief is not the approval (*Gates*), so you stop after the validator and hand the material you would have shown back to the caller as the result. After the approval: link the skill into the editors' directories with the linking tool, `bash tools/skill-links/link.sh` — a repository that keeps the tool elsewhere names its entry point in its skills README; with no linking tool at all, tell the person the skill is written and not linked — and commit the skill folder, together with the onboarding block file it wrote its name into (step 4) and `company/company.yaml` when you created it, under the repository's commit rules.

## Case

A **case** is one run of a skill that went wrong or was overruled. Record it when one of the signals in `lesson-bank.md` occurred — the person rejected the result, corrected it, did the work around the skill, a gate or a check stopped the run, the run took a way the skill does not describe, or a better way was found. A run that went through is not a case and is not recorded: the bank learns from what failed. Say what happened in a sentence or two — the script refuses more than 300 characters, and the trace holds the rest.

```bash
tools/py <this folder>/scripts/lesson_bank.py case <skill folder> --signal rejected \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

`--evidence` points to where the trace is — a session, a ledger event, a commit, a file. The bank keeps the pointer, never the trajectory. Whoever ran the skill records the case — you, when the run was yours — and `--by` stays `agent`; `--by human:<id>` marks a case a person dictated themselves. The script prints the case's id, which carries the date and the station's person, taken from the station file (`CLAUDE.local.md`, the line `person:`); on a station that names nobody it writes `station` — pass `--who <person id>` with the id the repository's task contract lists for the person at the keyboard, and ask them once when you do not know it. Recording a case changes nothing in how the skill behaves, so it needs nobody's approval and no approved skill either: say in your reply that you recorded it, with the id the script printed, and commit the bank with the work it belongs to.

## Distil

Distillation turns cases into a proposed **lesson**: a rule, an anti-pattern, or an exclusion. It starts from a case, never from a run that went well.

1. Read what waits, and every lesson the bank already holds — refused and folded ones included, each with whom it is for:

```bash
tools/py <this folder>/scripts/lesson_bank.py pending <skill folder>
tools/py <this folder>/scripts/lesson_bank.py lessons <skill folder>
```

`lessons --others` lists only the lessons for other people and stations — read it when a lesson somebody else has might hold for this run too.

2. Look for the mechanism, not the incident; open the evidence when the case does not show it. When the evidence cannot be opened — a session of another station, a transcript that is gone — look first for where what it held may have gone: a run's outcome is often already processed into the knowledge base (the entity's `data/`, its decisions, its board), into the commits around the case's date, or into a similar case whose trace opens. Distil from what you find; only when nothing turns up, distil from the case's own words and say in `observed` that the trace was not read. Then place the case:

| What the case shows | What you do |
|---|---|
| a cause shared with a lesson already in the bank | add the case to that lesson (`add-case`), do not write a twin |
| the lesson a person refused before, in whatever words | do not propose it again — tell the person it came up again. The script refuses only a reused id; recognising the same lesson under another name is yours |
| the skill's text already says what should have happened, and the run did otherwise | not a missing rule: propose an `anti_pattern` that names what the run did instead and, in `observed`, why it looked right — or, when the rule sits where a run does not read it, propose moving it |
| a cause outside the skill — a missing input, a tool that failed, a request that was wrong | close the case with `no-lesson`, naming the cause and where it was reported |
| none of these | a new lesson, citing every case that shares the cause |
3. Write the lesson — one sentence a run can act on: what to avoid because it leads nowhere or breaks something, or what to do and how, to reach the goal. A case that yields neither gets no lesson: close it (`no-lesson`). Keep every field short; the script refuses a field over its limit, because the bank is a light file and not an account of what happened. Give the lesson its scope and its anti-scope, and answer one question honestly: **what does it loosen** — which step, check or gate would the skill now skip. `nothing` is the usual answer. Anything else is how a learned shortcut enters a skill, and the script marks it for the person. Then say whom it is for (`--for`, `lesson-bank.md` → *Whom a lesson is for*): a rule of the process — `everyone`, the default; what one person prefers — `person:<id>`; a workaround because the described way does not work on one machine — `station:<name>`, the name in the station file's `station:` line. In doubt, the narrower scope: it breaks nothing elsewhere and is widened in one command.
4. Propose it — the script prints it in the review format:

```bash
tools/py <this folder>/scripts/lesson_bank.py propose <skill folder> --id <slug> --kind rule \
  --observed "…" --lesson "…" --applies-to "…" --does-not-apply-to "…" --loosens nothing --case <case id> \
  --for everyone
```

5. Show the person that output **as printed**, with a visible request to accept or refuse. A remark of your own goes below the printed block, marked as yours — never inside it. A proposal binds nothing while it waits.
6. Record what they said — and only what they said, about this lesson, in their own message. When several proposals were shown at once, their answer has to say which one it is about; match it by content, and ask when it does not say:

```bash
tools/py <this folder>/scripts/lesson_bank.py decide <skill folder> <lesson id> --accept --by human:<id> --words "<their words>"
```

Who may decide follows the scope: a lesson for everyone — any person; a lesson for one person — that person; a lesson for one station — the person of that station, on it. The script refuses any other decider, and says who it would take.

7. A change of whom a lesson is for is a decision as well — the person's, in their own message, recorded with their words; the lesson keeps the history:

```bash
tools/py <this folder>/scripts/lesson_bank.py rescope <skill folder> <lesson id> --for <scope> --by human:<id> --words "<their words>"
```

It is decided by somebody who could decide on the lesson both before and after the change. A lesson that is somebody else's stays theirs: when it should hold for this person too, propose their own lesson citing the same cases, or ask its owner to widen it.

A lesson that reaches beyond this skill — it would hold in other work too — is not a lesson of the bank: propose it where the repository keeps its rules, and leave the case here closed with `no-lesson` naming where it went. Nor is a workaround for a command that fails on one machine whatever skill runs it: it is a fact of that station, in its file, or a workaround entry in the repository's events ledger — close the case with `no-lesson` naming where it went.

## Review

Once a week, and whenever the person asks what the skills learned:

```bash
tools/py <this folder>/scripts/validate.py --pending
```

It prints, for every skill under the contract, the proposals and the cases not yet distilled, and ends with the counts — copy them as given. Go through the proposals with the person one decision at a time; distil the open cases or close them; then mark each bank reviewed (`lesson_bank.py reviewed <skill folder>`). The validator warns when something has waited longer than the review cadence.

**Folding.** An accepted lesson binds from the bank. When it has held through later runs, fold it into the skill's own text — replace the sentence it corrects rather than appending to the end, show the person the change, and after their approval mark it: `lesson_bank.py fold <skill folder> <lesson id>`. The folding is yours, as every change in the repository is; the approval is the person's. When the person has told you to deploy changes without waiting — a consent recorded before the act — fold, commit, and ask for the approval afterwards: mark the lesson folded only once they approve, and revert the change when they refuse it. Its text then has one home, the skill, and the bank keeps the trace. A skill that only ever grows gets slower and worse; folding is where it gets shorter.

## Adopt

Bringing an older skill under the contract is done one skill at a time and only when asked — never as a side effect of another edit. Read the skill, add what the contract asks for without changing what the skill does, validate with `--require-contract`, and show the person the difference. A name the standard in `contract.md`, part 2 would give otherwise stays as it is — the validator warns, and you put the rename to the person as a separate decision for this one skill, because its name stands in commands, links and documents. What the skill already learned in a lessons file of its own stays where it is until the person decides what moves into the bank: a past lesson has no case behind it, and the bank does not take lessons without one.

## Output contract

| Mode | Result | How it is checked |
|---|---|---|
| create, adopt | a skill folder holding `SKILL.md` and `lessons.yaml` — a foundation skill's bank lies at the root and starts with its first record — and `company/company.yaml` for the first company skill | `scripts/validate.py --require-contract <skill folder>` exits 0 |
| case | one record in the skill's bank (`lesson_bank.py where <skill folder>` prints its path); the reply names its id | `scripts/lesson_bank.py check <skill folder>` exits 0 |
| distil | one proposed lesson, shown in the review format; after the person's answer, the lesson in the state they chose, with their words | the same check |
| review | every proposal decided or left with the person's word that it waits; every open case distilled or closed; the bank marked reviewed | `scripts/validate.py --pending` ends with `proposed_lessons=0` for what was decided |

## Gates

| Act | Gate | Who judges |
|---|---|---|
| a new skill, or a change to a skill's text — folding a lesson included | `zmiana-skilla` | a person, on the content; `scripts/validate.py` on the shape, before every commit |
| a lesson moving to `accepted` or `rejected`, or changing whom it is for | the same row — an accepted lesson changes what the skill does | a person — for a lesson of one person or one station, that person or the person of that station; `scripts/lesson_bank.py` refuses the state or the scope without who decided and their words, and refuses a decider the scope does not allow |
| recording a case, proposing a lesson | none — raw material changes no behaviour | — |

Where the repository keeps an events ledger, a skill change is written there as an intent before the change and a result after it, as its README describes. Where it does not, the trace is the bank's `decided_by` and `words` and the commit message.

An approval counts only when the person's own message approves this skill or this lesson. "Ok" said about something else, a plan approved earlier, a brief from another agent that says the agent decides, or your reading that they must have agreed is not one — ask in one sentence, naming the skill.

## Edge cases

**Handled**

- *The person wants a skill for a rule that always holds, or for a reaction that must not depend on anyone choosing it.* Say which element it is (step 0) and offer to write that instead.
- *The person corrects a skill's result in passing and moves on.* Record the case; do not stop their work to distil it.
- *The person asks to change a skill's text directly, past the lesson bank.* Make the change, through the skill-change gate like any other, and say in the same reply that the way that keeps the skill learning goes through cases and lessons — a case recorded now binds later runs once its lesson is accepted — and name what the edit leaves out of date: the gate rows whose criteria it changes, the lessons in the bank that no longer fit the new text. Do not refuse it or hold it until lessons are gathered.
- *A gap in a skill that no run has met yet.* It stays under the skill's *Unresolved*, where a run that meets it stops and asks; its rule is written from the first case in the bank, never imagined ahead of one. When the rule is wanted sooner, propose gathering the cases it would rest on instead of waiting — the person gathers them or you do: a labelling round, a review of past chat transcripts, a question whether the person keeps such material somewhere — and write the rule from what was gathered.
- *The same case points at two skills.* One case in each bank, each in its own words.
- *A lesson accepted, or the skill's text changed, by a person who is not the skill's owner — the one whose results it produces, the owner of its process where the repository names one.* The change goes ahead: anyone may improve a skill, and a system that stops for the owner stops all the time. Send the owner a message through the repository's channel for messages to a person, where it keeps one — which skill, what changed, the commit — so their agent can show them the diff; where it keeps none, ask the person at the keyboard to tell the owner.

**Deliberately not handled**

- *Judging whether a skill's content is right.* The validator checks shape; content is a person's, and a second model grading the first is dearer and worse than either.
- *Rewriting a skill from its successful runs.* No mode of this skill does it, because that is the mechanism that stores shortcuts.
- *Skills that arrive from a plugin or a submodule.* They are changed in their own repository; here they are only counted, so that no skill arrives twice.

**Unresolved — stop and ask**

- Which layer a skill belongs to, when it would work unchanged elsewhere but names one department's files.
- Whether a lesson loosens a gate, when you cannot tell.

## After the run

This skill keeps a bank of its own, `lessons/sa-skill-creator.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. After a run, record a case here when the person rejected or rewrote the skill you built, when the validator passed a skill that then failed in use, when a step above had to be worked around, or when building the skill showed a better way than this file describes. What should change in this skill is a proposed lesson in that bank — never an edit to this file made on your own.
