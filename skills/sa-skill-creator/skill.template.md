---
name: <prefix>-<what-it-does>
description: '<What it does, in one sentence.> Use when <the situation> — "<a phrase somebody would say>", "<another>".'
metadata:
  contract: "1"
  area: <area-of-responsibility>
  gates: "<gate-row-id> <another-row-id>"
---

<!-- The skeleton of a skill under the skill contract. Replace every <…> below; the two path placeholders in the bank commands — `<path to sa-skill-creator>` and `<this skill's folder>` — become real paths from the repository root, and the validator refuses a skill that still carries them. Delete this comment. -->

# <Title>

<Two or three sentences: what this skill is for, and the one thing about it a reader must not miss.>

## Invocation

```
/<name> <what the argument is>
```

<What the argument settles. What the skill does without one.>

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong:

```bash
tools/py <path to sa-skill-creator>/scripts/lesson_bank.py view <this skill's folder>
```

2. <The files this skill needs before its first step, each with why — the state board of the entity it works in, the file that owns the values it uses. Point to them; do not restate what they hold.>

## Steps

1. <The first step. One action, its input, what it leaves behind.>
2. <…>

<Material a step reads on demand lives in a file beside this one; name the file in the step that needs it.>

## Output contract

<What the skill returns and in what shape — precisely enough for a script to tell finished from unfinished: the path and header fields of a file, the fields of a record, the fixed parts of a message. Name the script that checks it, or who checks and against what.>

## Gates

| Act or rule | Where the run stops | Who judges | Registry row |
|---|---|---|---|
| <the irreversible act> | <before which step> | <script / person> | `<gate-row-id>` |

<Every id in the header's `gates` appears in this table. A skill that only reads says so here in one sentence, and its header carries `gates: "none"`.>

## Edge cases

**Handled**

- *<The case.>* <What the skill does.>

**Deliberately not handled**

- *<The case.>* <Why it is left out.>

**Unresolved — stop and ask**

- <The case on which the run stops, and the one question to put to the person.>

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons.yaml`, beside this file — for a foundation skill, `lessons/<name>.yaml` at the repository root instead; keep the one that is true. Record a case there when the person rejected the result, corrected it, or did the work another way; when a gate or a check stopped the run; when a step had to be worked around; or when a better way was found:

```bash
tools/py <path to sa-skill-creator>/scripts/lesson_bank.py case <this skill's folder> --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
