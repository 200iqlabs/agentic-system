---
name: sa-help
description: "The one entry point for help: says where to go for what the person needs (session state, what the system can do, a term, connecting a system) and hands over. Person only: \"/sa-help\", \"/sa-help I am lost\"."
disable-model-invocation: true
metadata:
  contract: "1"
  area: user-guidance
  gates: "none"
---

# Help

One door for a person who does not know which command they need. It recognises the situation, says in one line where it leads and why, and hands over — to orientation, to the capability list, to the glossary, to integration help. **It routes and does nothing else**: the work happens in the skill it hands over to, under that skill's rules, so nothing that skill does is repeated here.

The person starts it; the model never does. The model already reaches orientation by its own description, and a second way to the same work would take that choice away from them; a skill only a person starts also takes no room in the harness's skill listing, which has a budget and drops descriptions when it is full.

## Invocation

```
/sa-help [what you need, in your own words]
```

The argument is the person's situation, in any words. It settles the route (*Routes*). Without an argument, the reply is the menu (step 4). Write every reply in the person's language — the one they write to you in, not the language of this file.

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-help
```

2. The extension files for this skill, if they exist — the company's, `company/extensions/sa-help.md`, then, when the work belongs to a department, the department's, `<department>/extensions/sa-help.md`, which wins where the two differ (the core's *Foundation Skills and Company Content*). They add routes, local terms and the repository's own commands for the scripts below.
3. Write short and direct, and ask one thing at a time.

## Routes

| The person needs | Route |
|---|---|
| the thread back — "where are we", "I am lost", "what do you need from me" | skill `sa-orientation` |
| to know what the system can do | the capability list — step 2 |
| the meaning of a word the system uses | the glossary — step 3 |
| to connect a system — an API, a key, an account, an MCP server | integration help — step 5 |
| to start — a fresh repository, a new person, a new deployment | skill `sa-onboarding`; one-time configuration — skill `sa-onboarding-setup` |
| to stop — the chat is long, the work moves elsewhere | a handover you write in your answer for the person to paste into the new chat — Basic has no handover command — then compaction; closing the work of an entity — skill `sa-close-session` |
| what is on their plate today | the task report, `/today`; writing something down to do — skill `sa-tasks` |

Rows the extension files add come after these. A route to a skill this deployment does not have is not taken: say so, and say what the capability list offers instead.

## Steps

1. **Settle the route** from the argument against *Routes*. One clear match — say in one line where it leads and why, then hand over: run that skill with the person's words as its argument, or show the step below. Two routes match — name both in one line each and ask which, one question. None matches — step 4.
2. **What the system can do.** Run the capability script and show its output as printed — never a list or a count of your own, because the listing the model sees is cut to a budget and its descriptions are missing exactly for the skills nobody has used yet:

```bash
tools/py skills/sa-help/scripts/capabilities.py
```

   A repository passes its own configuration (the extension file gives the command). The person asks about one area or one layer — pass `--area` or `--layer` instead of cutting the output yourself. End with one line: `/sa-help <what you need>` takes them to it. After it, once per conversation, comes the one sentence about Pro that `FOUNDATION.md` → *About This Version — Basic* gives for this question.

3. **A term.** Find it in the glossary, `glossary.md` beside this file — the heading tree lists every term with its lines (`tools/py tools/sections/sections.py tree skills/sa-help/glossary.md`), and you read only that range. A term of this deployment that the foundation does not ship is in the company's extension file. Answer in one or two sentences in the person's language and give the home link the entry names; the rule itself is read there, not restated here. A term in neither — say so, give what the repository's rules say about it if a search finds it, and offer to add it to the company's extension file.
4. **No argument, or no route matched — the menu.** At most eight lines, one per situation, in the person's words, each ending with what to type (`/sa-help where are we`). The session already has work in progress — put the thread back first (`sa-orientation`), since a menu in the middle of work is usually a sign the person lost it. The repository keeps habit files — `company/habits.yaml`, a department's `habits.yaml` — add one line saying the good habits of working with the agent are there.
5. **Integration help.** In this order, stopping at the first that fits:
   - the system is already connected — a connector or a synchronisation tool: name it and what it can do, from its declaration;
   - a new system — the integration skill, when the capability list shows one; without it, do what can be done from here: find whether a connector exists and what it offers, and walk the person through the steps only they can take;
   - a key, an account, a consent, switching a connector on: **always the person's act**, never through the chat — say what to do and where, and wait for the sign it is done;
   - the person gives up, or it is beyond the deployment — say who helps with this, as `FOUNDATION.md` → *About This Version — Basic* says; when they want it, write a short specification (which system, what for, what was tried, where it stopped).

## Output contract

A message for the person, in one of three shapes:

| The route | The message |
|---|---|
| a handover to another skill | one first line `→ <where>: <why>`, then that skill's own run under its own contract |
| the capability list, a term, the menu | the output of the script or the glossary entry as it stands, then one closing line naming what to type next; after the capability list also the one sentence about Pro, once per conversation |
| two routes match | the two routes, one line each, and one question |

May not appear: the mechanics of the skill it hands over to, explained; a list or a count of skills not printed by the capability script; a decision taken for the person; more than one question in one reply. No script checks a reply in a conversation; the person reading it does, against this table.

## Gates

This skill only reads and routes: it changes no file, performs no irreversible act and sends nothing anywhere — its header carries `gates: "none"`. Every act on a route belongs to the skill it hands over to and passes that skill's gates: a key or a connector is the person's own act and gets no gate.

## Edge cases

**Handled**

- *No argument.* The menu (step 4), or the thread first when work is in progress.
- *Two routes match.* Both, one line each, and one question (step 1).
- *A route to a skill the deployment does not have.* Say so and offer what the capability list shows instead (*Routes*).
- *The capability script fails or is missing.* Say so with its output; do not list or count skills yourself.
- *A term in neither glossary.* Say so and offer to add it to the company's extension file (step 3).
- *The person asks for help again right after a route.* Ask what was missing from the place it led to — the route may be wrong, or the skill it led to may have failed them; the second is a case for that skill's bank.

**Deliberately not handled**

- *Doing the work of the skill it routes to.* Each mode has one home; a copy here would drift from it.
- *Entering a key, enabling a connector, creating an account.* The person's own act, always.

**Unresolved — stop and ask**

- The argument names something the repository does not hold — a system, a process, a file: ask what they mean before routing.
- An extension file's route contradicts a row above — follow the extension for content, and ask when it changes which skill runs.

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-help.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. Record a case there when the person said the route was wrong, came back for help right after it, did the work another way, or when the capability script or the glossary failed them:

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-help --signal <signal> \
  --what "<what was asked, where the skill routed, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
