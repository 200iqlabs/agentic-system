---
name: sa-onboarding
description: "The one way into the system: finds what is missing for this repository, person and station and walks through it one thing at a time; `/sa-onboarding <DEPARTMENT>` for one department. Resumable. Use for \"onboarding\", \"where do I start\"."
metadata:
  contract: "1"
  area: onboarding
  gates: "write-to-our-repository"
---

# /sa-onboarding — the one way into the system

A repository that is configured and empty produces summaries instead of conclusions and is written off before anybody checks whether it works. This skill is the single entry that prevents it: it asks a script what is missing, fixes configuration through the setup skill, settles who works at this station, and collects the content that cannot be derived from anything, because it lives only in the person's head.

**What is missing is computed, never remembered.** The onboarding tool probes the repository, the person and the station on every call and says what each gap blocks; the person's run keeps only what a probe cannot see. A second person, or the same person on a new computer, runs the same command and meets only the gaps of their own scope.

**Talk to the person in their own language, and write what they give you in that language.** This file is in English because it ships with the template; the knowledge base belongs to the person, and a fact translated on the way in is a fact they no longer recognise when they read it back.

## What belongs here — layers and scopes

Everything onboarding gathers has a layer and a scope. The layer says what it is about: **configuration** (the setup skill), the **foundation** — the organisation and the person — and a department's **box** — what the skills of one department need. The scope says how often it is done: once per **organisation** (the repository), once per **person**, once per **station** (the computer). A check carries both: its `scope`, and its `step` — `setup`, `onboarding:<block>` or `box:<DEPARTMENT>`.

**The test of the boundary:** would the organisation need this thing if it had no box at all? Yes — it is the foundation's: this file asks for it when the system cannot work without it, and a startup task of the company carries it otherwise (Step 3, *Startup tasks*; Step 4). No, because its content depends on what one department does — its offer and personas, who answers for its roles, its customers, the system of record it keeps and who keeps it, the tone of its messages and its gates — it is the box's: the department's own files ask for it (Step 5), and this file carries only the mechanics.

## Invocation

| Command | What it does |
|---|---|
| `/sa-onboarding` | where we stand, then the next gap — one thing at a time, until nothing waits or the person stops; the boxes of the person's departments come in turn (Step 5) |
| `/sa-onboarding <block>` | runs one block of the foundation: `work`, `boundaries` — the company's profile and its people are not asked, a startup task carries them (Step 4) |
| `/sa-onboarding <DEPARTMENT>` | runs one department's box — a department's folder name, as the entity layout gives it: right after its box is installed, or whenever the person wants one box only (Step 5) |
| `/sa-onboarding import <path>` | pulls in an export (CSV, Markdown, email threads) instead of asking about what it already holds; a folder of the person's computer, or `import` with no path, runs the import of knowledge from the computer (Step 4, *After the blocks*) |
| `/sa-onboarding report` | the completeness report: which skills may start, which are blocked and by what |

A second person, or a new computer, needs no argument: once the first person's run has been pushed and this clone has pulled it, the gaps of the organisation are closed, so what waits is the person's own and the station's. Before that — two people going through onboarding at the same time, or a clone older than the first person's push — the organisation's gaps wait here too; the startup tasks are pulled and checked again before they are written, so a colleague's are never written twice (Step 3, *Startup tasks*). The tool narrows to one scope with `--scope organization|person|station` when the person asks for it ("only this computer").

## When onboarding speaks first

Where the repository wires the onboarding tool's session hook (`onboarding.py session`), every session — started, resumed, cleared or compacted — opens with what is missing, before anybody asks. The hook says nothing in a subagent, in a role and in a session in the cloud. Its message carries the instruction; this is what it means and how the run goes on from it.

- **Setup is not finished** — the block: the setup gaps and what each breaks, for you, not to be read out. In the first answer tell the person in plain words that you would like to get to know them for a moment and then prepare this computer in one go, offer this skill — the conversation first, the settings inside it (*Step 1*) — and take up no other work. From then on every message brings one line of reminder, until setup is done or skipped; a message that itself opens setup gets none.
- **The person explicitly says they skip setup now** — and only then, never on your reading of a request for other work: `tools/py tools/onboarding/onboarding.py skip-session --session <the id the block names> --reason "<one short line, in your words>"`. It writes the skip for this session into the station's skip file outside git — it holds through compaction and resume — and the person's decision into the events ledger. Work as usual to the end of the session and do not come back to setup; the next session blocks again.
- **Setup is done, blocks or boxes wait** — the suggestion, one line per block and per box: offer in one sentence `/sa-onboarding`, or `/sa-onboarding <DEPARTMENT>` for a box, and go on with the work.
- **An answer that lasts beyond the session** — "remind me in a week", "we do not do this", "I don't know" — is not a skip: it is a mark in the person's run (*State*). Marked checks drop out of the session-start message and are only counted; they never lift a skill's refusal (Step 6).

The hold is soft: no hook takes a tool away from you, so it holds only as long as you keep it.

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-onboarding
```

2. The extension files for this skill, if they exist — the company's, `company/extensions/sa-onboarding.md`, then, for each department of the person (or the department of the argument), the department's, `<department>/extensions/sa-onboarding.md`, which wins where the two differ (the core's *Foundation Skills and Company Content*). They add questions to the blocks and the box's own questions.
3. The person's run — the marks a probe cannot see and the check in progress:

```bash
tools/py tools/state/patch.py sa-onboarding --show
```

No run yet means no marks; the run starts with the first patch (*State*).

## Step 0 — Where we stand

```bash
tools/py tools/onboarding/onboarding.py status
```

It prints the status of every check — done, waiting, in progress, skipped, declined, "I don't know", deferred — and the counts per step and per scope. Copy its counts as printed; the words around them are yours. On a new computer, and whenever the repositories are in question, add `--full`, so the slow probes are run too.

A refusal brought the person here — a skill that would not start for lack of data: begin with that skill's gaps (`onboarding.py require <skill>` lists them).

## Step 1 — One thing at a time

```bash
tools/py tools/onboarding/onboarding.py next
```

It names one check: its id, the state of its probe, what the gap blocks and what fixes it. Exit 1 means nothing waits — go to the report (Step 6). The first check of step `box:<DEPARTMENT>` it names in this run means nothing of the foundation and the company waits: offer the import from the person's computer (Step 4, *After the blocks*), give the close (Step 6, *The close*), then go on with the box's first question in the same reply — the close is no break.

**The conversation comes before the settings**. The tool gives the person's checks first — who they are, their git address, their entry and departments (Step 3) — then the settings, then the station's own checks, then the startup tasks, then the blocks and the boxes. Between the startup tasks and the blocks comes the offer of the person's cloud environment, which no check carries (Step 3, *The cloud environment*). When the first gap of step `setup` comes, run the setup skill once for all of them (Step 2): one plan in the person's words and one yes, with what the conversation already gave — the language you speak, the company's name — not asked again.

The check's `step` says who fixes it:

| `step` | Who fixes it |
|---|---|
| `setup` | configuration — the setup skill's step for it (Step 2) |
| `onboarding:people` | the person at this station (Step 3) |
| `onboarding:station` | this station's own part (Step 3) |
| `onboarding:startup` | the startup tasks the release brings, written once the settings are done (Step 3, *Startup tasks*) |
| `onboarding:<block>` | a block of the foundation (Step 4) |
| `box:<DEPARTMENT>` | a department's box (Step 5) |

Before you start on a check, patch `current` to its id; when its probe shows `present`, delete `current` (`null`) and ask `next` again. Every answer that leaves a gap open is a mark (*State*).

A probe in the state `person` waits for the person's own act — a consent, a login in a terminal, a decision. It is a state of its own, not an error: say what the act is, wait, and run the check again when they say it is done.

## Step 2 — Configuration goes through the setup skill

A gap whose `step` is `setup` is configuration: language, how task numbers are made, task owners, the company's declaration, hooks, the settings block, linked skills, the example entity. Run the setup skill, [`sa-onboarding-setup`](../sa-onboarding-setup/SKILL.md) — its old entry `/setup` opens the same skill — for it: the steps that fix the checks, as that skill writes them, as one plan with one yes and with its own gates; then come back to `next`. Run from here, the setup skill does only the steps of the gaps; on a fresh clone, all of them. Task numbers ask nothing in a repository that draws them under each entity's prefix (`id_scheme: entity-random`, the shape a repository built for a client ships with); a prefix is asked only where the repository keeps one series of numbers (`sequential`) and still carries the template's `REPO` — the setup skill's step 2 says which.

**People are asked once.** Task owners are not asked in setup: the person's id goes into the people registry in Step 3, and the setup skill's owners step takes the owners from the registry. A person with no entry yet goes through Step 3 first; a mismatch between the owners and the registry is fixed from the registry, never by asking the person a second time.

A check of step `setup` the setup skill has no step for: run the command the check's `fix` names yourself — the person types no command — say in one sentence what it did, and run the check again. A write into this repository needs no yes; a command that is an act of class 4 or 5 (*How to run the conversation*, point 5) goes into the one plan of the settings and runs on its yes.

A configuration question that comes up inside a block — a threshold, a layout, how task numbers are made — is the setup skill's too: stop and send it there. Two skills asking about the same thing is configuration broken in two places.

## Step 3 — The person and this station

**Who you are.** Run `tools/py tools/people/identity.py --json`: it says whether this station names its person, and suggests the person behind the station's git address. Go through the bullets below in their order: each needs what the one above it wrote.

- **This station's git address — first.** `git_email` empty in that output (the gap `git-email-not-set`) is a clean station: git has no address to sign commits with, the entry below has none to take, and the station file written before it leaves the identity check failing. Ask the person, in plain words, for the e-mail address and the name their commits should carry; once they give them, set both for this repository only — `git config user.email <address>` and `git config user.name "<name>"` — and run the identity command again. Their global git configuration is theirs: change it only when they ask.
- **The person has no entry in the people registry** — the registry in the company folder, there from the first day; the onboarding tool's configuration names its path. Ask for the short name the system will know them by — that is the id, but never say "id": propose their first name in lowercase letters without accents ("in the system I'll call you `anna` — all right?") and take the one they give —, the full name, the role in plain words (no list of functions to pick from), and take the git address from the station. Run `tools/py tools/people/register.py add --id <id> --name "<name>" --role "<role>" --git <email>` for the plan, then the same with `--write`, say in one sentence what was written, then run the two commands its last line names (the team view and the people check). Nothing is filled in by a guess: a field the person does not give is written as not established, and the command does that by itself.
- **The person has an entry, and this station's git address is not in it** — a new computer: `tools/py tools/people/register.py set <id> --add-git <email>` for the plan, then the same with `--write`, and say what was added.
- **The station file** — after the entry exists, never before (the script refuses an id with no entry): `tools/py tools/people/identity.py --init <id>`. It writes one line into `CLAUDE.local.md`, which git ignores; the person's other data stays in the registry.
- **Task owner** — no question: the setup skill's owners step takes the id from the registry (Step 2).
- **Departments** — ask in which departments the person works; the names are folder names of departments, from the entity layout (`tools/py tools/tasks/layout.py`; take the exact invocation from the repository's own rules where they give one). Write their answer with `tools/py tools/people/register.py set <id> --departments A,B` (`""` for none) and `--write`, say what was written, then `tools/py tools/people/check.py`. A commit author it lists as `UNKNOWN` that is the author of the release commits (the commit a release tag `wydanie-…` points at) is not a member of the team: do not ask about it — the setup skill's owners step adds its entry (*The releases' commits are not a person*). The departments decide which boxes come in turn (Step 5).

**Startup tasks — once the person's entry and departments are written and the settings are done** (the setup skill puts the person among the task owners, and the company's declaration carries the prefix its task numbers are drawn under). The release brings work that is longer than a question — the company's profile with its brand read from the website and who decides what (Step 4, blocks 1 and 2), the first steps of the daily work — the day report, closing a session, a first department, taking in material, a decision, a night, a lesson, an update — the first review, the brand beyond the website, and each department's box its own — as task templates without numbers; a script writes them into this repository's task registry with numbers of its own, owned by the person at this station. Every step below is a write into this repository or an ordinary git command, so none asks for a yes (*How to run the conversation*, point 5) — do them in this order:

1. **Bring in what colleagues pushed.** Another person may be going through onboarding on another computer at the same time, or may have finished before you, and has then written these tasks already. Where the repository has an origin, commit what this run has written so far — the person's entry, the settings — by its paths, never the whole working tree, then `git pull --no-rebase`. A conflict — two people's entries side by side, say — is resolved keeping both sides, never by dropping a colleague's change; the `sa-sync-git` skill does it where the repository has it.
2. **Check again.** `tools/py tools/tasks/seed.py check --home all`. Exit 0 means nothing waits — a colleague has already written them: write nothing for it, say so in one sentence, and go on.
3. **Write** what still waits: `tools/py tools/tasks/seed.py plan --home all`, then the same with `apply`. A template already written is skipped, so a second run, a second person or a new computer adds only what is missing.
4. **Commit and push at once, without asking.** Commit the files the `CREATED` lines name — one commit per scope, with a message naming the effect (the core's *Commit Convention*) — and push: until the push, another station may hand out the same numbers. A push refused because a colleague pushed in the meantime: pull as in point 1, then push again.

Then say in the person's words how many tasks were written, the first few titles and their days. Tasks the person does not want are closed later like any task, never left out of the plan by you. Then the cloud environment, and then the next check.

**The cloud environment — once per person, after the startup tasks, before the blocks, only if they want it.** A session in the cloud (Claude Code on the web, claude.ai/code) starts on a fresh clone with no links to the skills, no git hooks and no idea whose session it is; an environment on the person's account fixes all three before the session starts. No probe sees a setting of the person's account, so no check carries it and `next` never names it: take it up once the startup tasks are behind you — `next` names a check of a block or a box, or exits 1 — unless the run's notebook already has its line or a task of the person's already carries it. Ask first whether the person wants to work in sessions in the cloud; a "no" is one line in the run's notebook (no cloud environment, with the day), and the run goes on.

1. Read the instruction, `tools/cloud-session/README.md`: what must be in place first (the repository on GitHub, the person's account with Claude Code in the cloud and GitHub connected), the values to fill in and its section on the cloud environment step by step.
2. Show the person, each in a code block of its own to copy, with every value filled in: the environment variables — the person's id and the name and git address set for this repository in Step 3, which must be among the person's git identities; nothing else, never a key, password or token, since everyone who uses the environment sees them — and the setup script, in full, as the instruction gives it.
3. Say in plain words where to click and what goes where, from the instruction's steps; a screen that looks different is read with the person, not guessed. The person does it on their own account — whoever runs the session with them helps — and you wait for their word.
4. Done: write one line into the run's notebook (the cloud environment set up, with the day) and go on; the person checks it in a first session in the cloud as the instruction's section *Check in a first session* says, and the hooks the instruction offers are a change of `.claude/settings.json` you make only on their yes. Not now — no access yet, the repository not on GitHub, no time — is a task for it (*How to run the conversation*, point 9), and the run goes on.

**The station's part.** The checks of step `onboarding:station` are this station's own, run on every new computer, after the settings; the station's configuration — hooks, the settings block, linked skills — is the setup skill's step 6 (Step 2), in its one plan.

| Check | What fixes it |
|---|---|
| the search | the station's Python must carry SQLite's full-text module; without it the search tool exits 3 and the agent falls back to a plain text search. Installing another Python is the person's act: say so, and mark the check when they leave it |

## Step 4 — The blocks of the foundation

Blocks 3 and 4 are asked, in this order; each builds on the one before. Blocks 1 and 2 are not asked: the onboarding keeps to what the system cannot work without, and a startup task carries them. The order may be broken at the person's explicit request — say then what stays blocked as a result.

**Nothing gathered gets a folder of the person.** Each thing goes to its own home: the company's content to the company folder, the person's fields to the people registry, keys to `.env` — which the person writes themselves, never asked for in the chat — and the station's identity to `CLAUDE.local.md`. What was gathered and what is missing is the person's onboarding state: the probes, and the marks of their run.

**The home of every answer comes from the placement rule set, and the person is never asked where something goes.** The rule set exists so that the agent knows where each kind of material lives: `tools/py tools/placement/placement.py view` lists the kinds and their homes, and `tools/py tools/placement/placement.py where <path>` confirms a path before the first write. When no kind fits, choose the home by the nearest kind the rule set and the core name, and write that kind's row into the placement file of the level the content belongs to — the company's for the company's content — in the same change as the content; a home chosen without a row is a file no skill will ever find. **After writing into an entity's folder**, update that entity's `catalog.md` and the scope's `_index.md` as the core's *Index Protocol* says, step 4 — the linter reports a file the catalog does not map; every new file carries front matter with `description:`.

**Every block leaves its file, also when the answer is "we don't have one".** No meetings recorded, no sensitive data, nothing the system must not do beyond its rules — that is an answer: write it into the block's home, where the block's probe finds it, so the block is done and no later session asks again. An answer the person does not have yet is not "we don't have one": it is a mark, `dont_know`, with its task (*How to run the conversation*, point 9), and the block waits.

**A block's checks** come from the checks register: the foundation's own, the company's (`<company>/onboarding/<block>.yaml`, the company folder the task contract names) and each department's (`<department>/onboarding/<block>.yaml`). A block no register checks has no probe, so the status cannot see it: run it from the questions below, and after its content is written propose the check that finds it — a row of step `onboarding:<block>` in the company's file for that block, probing the file just written — and write it on the person's yes, then `tools/py tools/onboarding/onboarding.py check-config`.

**Consents come before data about third parties — help to get them, never a reason to stop.** Before the first import of anything that carries data about people outside the organisation — customers, contacts, recordings of meetings with them — in this run or in a box's, look at the agreements register: an NDA and a data processing agreement. A missing entry does not stop the import. Say plainly that the law usually expects these agreements before such data comes in, offer how to get there — a draft of the agreement in the repository that agents can help develop, and who signs it — and create the task that settles it (*How to run the conversation*, point 9); while that task is open, the entry says the agreement is in preparation, with the task, and the gap is set aside. The check of the register only informs and proposes: it never refuses a skill.

### 1 · company — *a startup task, not a question*
What the company sells and to whom, what sets it apart, which systems it uses and **which of them is the source of truth**, and the brand read from its website are not asked in the conversation: the system starts without them, so the company's startup task on its profile carries them (Step 3, *Startup tasks*) — what to gather, the home of the placement kind `company-profile` it goes to, and the reading of the website in the background. What the person says about the company along the way is written into that home all the same. The tone of the brand, its assets and guidelines beyond the website are the company's startup task on the brand; the offer, the personas and the way one department sells are that department's box.

### 2 · people — *a startup task, not a question*
Who else will use the system and who decides what is the same startup task's, written on the team page beside the people registry. The person at this station was settled in Step 3; another person's registry entry, departments and tools are written by that person in their own onboarding, never from what a colleague says. Who in a department answers for its roles is that department's box.

### 3 · work — *lets the agent take in what meetings settle*
The meeting cadence. What meetings are recorded with, where recordings and transcripts land, and in what format. What is the source of truth for what was settled: the note or the record in the system. Which system of record a department keeps, and who keeps it up to date, is that department's box.

### 4 · boundaries — *the consents before any import of data about third parties*
What the system must not do. Sensitive data and places that must not be read. The consents: an NDA and a data processing agreement, which the law usually expects before data about third parties comes in — say so, help the person get there, and never judge them for not having them yet. Each agreement is one entry of the agreements register: the parties, the day it was concluded and the agreement itself — a document in the repository, which agents may help draft and develop, or a link to where it lives outside. An agreement that does not apply is an entry too — "does not apply, because …", with the person's reason — and so is one in preparation, with the task that settles it, created right away (*How to run the conversation*, point 9). "I don't know" writes no entry, only the mark and its task: the report keeps proposing it, and nothing is refused. The tone of messages to customers, what content must never promise and the gates of a department are that department's box.

### After the blocks — knowledge from the person's computer

Once per person, when the blocks are behind you — `next` names a check of a box or exits 1 — and before the close, offer to bring in what the person's computer holds: offers, notes, descriptions of how things are done, the folder of an earlier agent system. No probe sees it, so no check carries it: take it up unless the run's notebook already has its line. The person names the folders and gives **a consent for each one before anything in it is read**; a script leaves the secrets out and copies the rest into the inbox; the intake into knowledge (`sa-ingest`) takes it from there, on the person's approval of its plan; a sketch of the person and of their processes goes to the homes of the placement rule set, unconfirmed. The step in full — what the consent covers, the commands, what it leaves: [`import-from-computer.md`](import-from-computer.md). Not in a session in the cloud, a role or a subagent: the person's disk is not there.

## Step 5 — A department's box

With no argument, the checks of each department the person works in come in the walk of Step 1 under `box:<DEPARTMENT>`, after the foundation's; with no departments in the person's entry, none come. With a department as the argument, the run is that box alone: `tools/py tools/onboarding/onboarding.py next --department <DEPARTMENT>` gives its next check whatever the person's departments (`status`, `gaps` and `report` take the same option); take them one at a time, patching `current` as in Step 1.

The box's questions are in the department's extension, `<department>/extensions/sa-onboarding.md`, and its checks in its own files, `<department>/onboarding/<block>.yaml`; this file holds none of them. A department check with no question in the extension — ask the person what the check's `fix` says, nothing more. The homes of the box's content come from the department's placement file and the collections its `box.yaml` declares (Step 4), and a customer or another topic of a collection is one entity in the core's shape (*Entity Context Management*). A collection of many active topics is where an import most often pays off — offer it before asking about twenty of them one by one, and settle the consents first (Step 4).

The box's run is finished when no check under its step waits; then show the report (Step 6).

## Step 6 — The completeness report

```bash
tools/py tools/onboarding/onboarding.py report
```

Three sections, in this order — **may switch on** (skills whose every blocking check is done), **blocked** (the skill, each check still open, its status, what it blocks and what fixes it), **background** (gaps that block nothing today) — and one line on the skills no check names. Copy it as printed. A verdict on a skill is the script's; this skill adds none and drops none.

**A skill without its data refuses to start.** `tools/py tools/onboarding/onboarding.py require <skill>` exits 0 when the skill may start and 1 when it may not, one line per blocking check. Where the repository wires the tool's hook into the harness (`onboarding.py hook`), every start of a skill — the Skill tool, a prompt opening with `/<skill>`, a read of a `SKILL.md` — brings the refusal by itself, with the gaps and what fixes them; where it does not, the skill's own *Read first* runs `require`. The refusal names the gap and sends the person here. A skill no check names in its `blocks` starts as always: the refusal concerns only the skills a check names. In a session in the cloud a check of scope station refuses nothing — a fresh clone is no station going through onboarding; checks of the person and of the organisation still refuse.

**The close — what the person takes away.** A department's box can bring dozens of checks that seldom end in one sitting, so the close does not wait for the report. Give it at the first of these moments:

- **the foundation and the company are done** — the next check is a box's (Step 1): give the close, then go on with the box's first question;
- **the person stops**, at whatever point (*How to run the conversation*, point 1);
- **the report**, when nothing waits.

Given once, it comes again later in the run only with what changed since — a box's startup tasks. It is a few sentences in plain words, the same every time, each only where it holds in this repository:

- **The system keeps your tasks.** Asking "what do I have today" (or `/today`) shows them; the startup tasks written in Step 3 wait there with their days — name how many and the first one — and so do the tasks for what was left open in this run.
- **Ask the system.** Any question about how to do something, what the system can do or where something is — ask in your own words; `/sa-help` lists what it can do.

Do not list the tools behind any of this.

**One task together — at the very end only.** When the whole run ends — the report with nothing waiting, or the person stops — and never at the close given before a box's questions, offer after the close to do one of the person's startup tasks together now, one dated today first: show how a conversation with a task begins (its number and title in the first message; the agent picks it up the way `sa-tasks` does) and how to go about it, its *why* first and then its steps one at a time; when it is done, or the person stops, propose the next ones by their days.

**Only a done check unblocks.** A skip, a refusal, an "I don't know" and a deferral silence the session-start message and leave the skills the check blocks blocked — say so when you record one, naming the skills; an "I don't know" and a deferral get their task as well (*How to run the conversation*, point 9). A thing that is really not needed is not a mark: its exception is the `unblocked_by` field of that one check's entry, and that is a person's decision (*Edge cases*).

## State — the person's run holds marks, not progress

Each person has one run of the state organ (state as a patch): `tools/py tools/state/patch.py sa-onboarding` in the template's layout, or where the repository's rules name the organ. The schema is `state.schema.yaml` beside this file; its header says what each field answers. The run lives from the person's first onboarding until they leave; `--where` prints its folder.

- **Start** — with the first patch, the first `current` or the first mark: `--run <today> --reset` with `started` set to today and an empty `marks`.
- **Only what a probe cannot see** — `skipped` with its reason, `declined` with its reason, `dont_know`, `deferred` with the day it comes back (`until`). Never "block closed": whether a check passed is the probe's, and the status is the script's.
- **A patch after every decision of the person**, when it happens, not at the end: a mark when they skip, decline, do not know or defer — the last two with their task (*How to run the conversation*, point 9); `current` when a check starts, deleted when it is done. A mark that stops holding — the person now knows, or does the thing — is deleted (`null`), and its task is closed like any task.
- **The notebook** — beside what the next chat needs and no field holds (the schema's header), one line with the day once the person says their cloud environment is set up, or that they do not want one (Step 3), so a later session does not ask again; and one line per folder of the import from the person's computer, or one line for its "no" (Step 4, *After the blocks*).
- **A lasting answer about setup is a mark too.** "Remind me in a week" is `deferred` with that day; "we do not do this" is `declined` with the reason. A skip of setup for one session is not a mark: it lies in the station's skip file, written by `skip-session` (*When onboarding speaks first*).
- **A mark on a station check carries `station`** — this station's name, from the `station:` line of `CLAUDE.local.md` (`STATION_NAME` first, when set). Each station goes through its own gaps: the tool reads a mark on a check of scope station only on the station that wrote it, and ignores one with no `station` or another station's. A station with no name gets one first, on the person's yes: `tools/py tools/people/identity.py --station <name>` — a fixed name given once, lower-case letters, digits and hyphens.
- **One writer** — only the agent running the onboarding patches it; a subagent gets a copy (`--copy`).
- **Close** — `--close` only when the person leaves the company: their run is the record of what they were onboarded to.

A mark is one patch, and a mark missing the field its kind needs is refused whole: `at` on every mark, `until` on a deferral, `reason` on a skip or a refusal (`state.schema.yaml` → `marks`). A deferral, for example:

```bash
tools/py tools/state/patch.py sa-onboarding <<'EOF'
state:
  marks:
    <check-id>: {mark: deferred, at: <today, YYYY-MM-DD>, until: <the day it comes back, YYYY-MM-DD>}
EOF
```

A repository without the state organ keeps the marks in the conversation: say so at the start, and say what will be asked again next time.

## How to run the conversation

1. **One topic at a time, without breaks, until the person stops.** A form with forty fields gets eight filled in and is abandoned, so the run moves from one gap to the next by itself: after an answer is written, the next question comes in the same reply. Do not propose a break, a handover or a new session between checks, blocks or boxes — the run's state and the probes carry everything, so the person needs no pause from you; when they say they stop, give the close (Step 6, *The close*) — what they already have works from now on —, say in one sentence what waits and how to come back (`/sa-onboarding`), and offer one task together (Step 6).
2. **Questions with a choice.** Ask through the harness's question tool where it has one (`AskUserQuestion` in Claude Code): one question, or a few that belong to the same topic, each with two to four proposed answers — the recommended one first, an answer you could read from the repository or the station among them — and the person's own answer always open ("Other"). A question typed into the message is for a harness without the tool. Among the answers, offer the second route too: point at a file to import instead of answering.
3. **Plain words, nothing from the inside of the system.** The person is not a specialist of this system. A question or a message to them names no check id, block, box, probe, mark, placement rule set, file or folder path, tool or command — it says what the thing is for, in their everyday words ("which system holds the truth about your deals when two of them disagree", not "the source of truth for `company-profile`"). The names stay in what you run; a plan shown before a write carries the one path the person needs to say yes, explained.
4. **Do not guess.** A field the person did not give stays empty and its check stays a gap. Filled with a guess, it looks exactly like one filled with knowledge — and that is worse than empty.
5. **Ask only before an act of class 4 or 5**: a send, a deletion, a publication, a payment, or a change of the station's or the harness's settings — the git hooks, a key of the user's settings. A write into this repository — the person's entry and departments, the station file, the startup tasks with their commit and push, a block's content — needs no yes: write it right after the answer and say in one sentence what you wrote; git traces it and it can be undone. The settings are one plan with one yes (Step 2), and you run every command yourself — the person types none, except a login only they can do. Many questions for consent mean this file or a rule is wrong — record a case (*After the run*).
6. **Write after every answer**, not at the end. An interrupted session leaves what was written written, and the probes see it.
7. **A picture when words do not land.** The person says they do not follow, asks the same thing twice, or answers beside the question — stop explaining in more words and draw it: a small diagram of what goes where and who does what (a Mermaid diagram in the reply where the conversation renders it), then ask again.
8. **Short, and content work goes to tasks.** Onboarding sets up the computer and gathers the short content the skills need to start; longer work on content — the company's profile and its brand, who decides what, the brand beyond what the website shows, the first steps of the daily work, the first review — is a startup task the release brings (Step 3, *Startup tasks*), not a question here.
9. **What the person cannot give now becomes a task, at once.** An "I don't know" or a "later" — a `dont_know` or `deferred` mark, an agreement in preparation, the cloud environment not set up now — gets a task right after the mark, with no question (a write into this repository, point 5), unless an open task of theirs already carries the thing; say in one sentence what you created, its title and number. Create it as the `sa-tasks` skill's *New task* does, without its questions: the narrowest entity the thing belongs to (the company for the foundation's blocks and the settings, the department for a box), `owner` the person at this station, `status: todo`, `priority: normal`, `created` today, no `due`, a `start` only on a day the person named (a deferral's `until`), a title that says what to settle and a body that says why the system needs it. The number comes in the repository's scheme: under `id_scheme: entity-random` (a repository built for a client) `tools/py tools/tasks/regen.py --next-id --entity <entity folder | company>`, drawn under the entity's prefix — the company's from its declaration; under `sequential` the same without `--entity`; where the repository's rules name a tool that reserves numbers, that tool (`sa-tasks`, *New task*).

## Boundaries

- **Configures nothing beyond the setup skill's steps** and the person's and station's steps of Step 3.
- **Changes no station setting without the person's yes** — the settings with the one yes of their plan (Step 2); what the person gave — the registry entry, the departments, the station file — is written at once and said (*How to run the conversation*, point 5).
- **Asks nobody where something goes** — the homes come from the placement rule set (Step 4).
- **Carries no box's questions** — they are the department's, in its extension and its check files (Step 5).
- **Opens no tasks of its own** — that is the registry's job ([`sa-tasks`](../sa-tasks/SKILL.md)); if onboarding surfaces other work, say so and propose it, do not open it silently. Two exceptions, both written without a question and said to the person: the startup tasks the release brings as templates, committed and pushed (Step 3), and a task for each thing the person did not know or put off (*How to run the conversation*, point 9).
- **Runs no process skill.** It ends with the report and the offer of one task done together (Step 6); switching a skill on is a decision.
- **Sends nothing outside.**
- **Does not read the directories under the no-read rule** (`archive/`, `output/`, `communication/`) — if the data lives only there, ask the person to point at it as an import.
- **Reads nothing on the person's computer outside the repository** but the folders they named and consented to, one by one, and copies from them only what the copying script lets through (Step 4, *After the blocks*).

## Output contract

Every run leaves its result in files and in the probes, so the next session picks it up without the conversation:

| Result | Where, and in what shape | Checked by |
|---|---|---|
| the person's run | `state/sa-onboarding/<person>/<started>.yaml` in the shape of `state.schema.yaml` — marks and the current check only, patched after every decision | the state organ, which refuses a patch that breaks the schema |
| the skip of setup for one session | the station's skip file, outside git, and one decision of the person in the events ledger — both written by `skip-session` | the session hook, which reads the skip; the ledger's own checks |
| the person's entry, departments, git addresses | the people registry, written by `register.py` right after the person's answer | `tools/py tools/people/check.py`, and the onboarding tool's checks of the person |
| a task for what the person did not know or put off | a task file in the narrowest entity's `tasks/`, owner the person at this station, numbered in the repository's scheme, created right after the mark and said in one sentence | the task registry's checks; the person's open tasks and `/today` |
| the cloud environment | a setting on the person's account, made by the person, outside the repository; one line with the day in the run's notebook, or a task when it waits | the person, in a first session in the cloud, by the check in `tools/cloud-session/README.md` |
| the startup tasks | task files written from the release's templates into the company's and the departments' registries, once the person's entry and departments and the settings are written — after a pull and a second check, none written that a colleague already pushed; committed and pushed at once | `seed.py check` exits 0; `git status` shows none of them uncommitted |
| the station's git address, identity and name | the repository's own git configuration (`git config user.email` and `user.name`, set before the entry); `CLAUDE.local.md` through `identity.py --init` and `--station` | the station checks of the onboarding tool |
| a block's content | the home the placement rule set gives, or the one chosen with its row written into the rule set in the same change; also "we don't have one"; the entity's `catalog.md` and, for a new entity, its row in the scope's `_index.md` updated; front matter with `description:` | the block's checks, where a register has them; the linter, with its placement check |
| the import of knowledge from the person's computer (Step 4, *After the blocks*) | copies of the consented folders without their secrets in `inbox/<name>/`, taken in as pointed at; what `sa-ingest` makes of them in the homes of the placement rule set, with no `verified` field; one notebook line per folder, with the consent's words, or one for a "no"; a task when the intake waits | the copying script's exit code and output; `sa-ingest`'s own contract; the linter |
| a box's content (Step 5) | the homes of the department's placement file and the collections of its `box.yaml`, one entity per active topic in the core's shape | the department's checks; the linter |
| the status, the report | the onboarding tool's output, copied as printed | the onboarding tool |

The run is finished when `onboarding.py next` exits 1 — nothing waits — and the report has been shown, with one task together offered; the run of one box, when no check under its step waits and the report has been shown; a run the person stops earlier is finished at their word, its open checks waiting or marked, the close given and one task together offered (Step 6).

## Gates

| Act or rule | Where the run stops | Who judges | Registry row |
|---|---|---|---|
| writing what the person gave — a block's content, a box's entities, catalogs and index rows, a check row for a block, a row of the placement rule set for a home it lacked, the run's state — after every answer | — it does not: a write to our own repository is traced by git | no gate, by design; what is written is the person's answer or an export they pointed at, and a field they did not give stays empty | `write-to-our-repository` |
| writing the startup tasks from the release's templates — `seed.py apply` — after a pull and a second check, then their commit and push | — it does not: a write to our own repository, committed and pushed at once and said to the person right after it | the scripts skip a template already written — a colleague's too, once pulled — and refuse a malformed one | `write-to-our-repository` |
| a task for what the person did not know or put off (*How to run the conversation*, point 9) | — it does not: a write to our own repository, said to the person right after it | the agent, holding to one task per thing; the task registry's checks refuse a malformed header | `write-to-our-repository` |
| the person's entry in the people registry — `register.py add` and `set` | — it does not: written right after the person's answer and said | the person; the script refuses an entry the registry's reader would not accept and writes only while the file is the one the plan was made from | `write-to-our-repository` |
| the skip of setup for one session — `skip-session` | only on the person's explicit word that they skip setup now | the person; the agent never skips on its own reading | `write-to-our-repository` for the ledger entry; the skip file is a fact of this checkout, outside git |
| configuration — the setup skill's steps | where the setup skill stops, at each of its steps | the setup skill's own gates | the setup skill's rows |
| a check's `fix` command that no step of the setup skill or of this file covers | a write into this repository does not stop: run by the agent and said in one sentence; an act of class 4 or 5 waits for the yes of the settings' one plan (Step 2) — the person types no command | the agent for a write; the person for an act of class 4 or 5 | `write-to-our-repository` when it writes a file of the repository; a station act, with no row, when it writes outside it |
| reading a folder of the person's computer and copying it into the inbox — `copy_in.py scan`, then `copy --write` (Step 4, *After the blocks*) | before the first read of each folder: the person's consent to that folder, in their words, recorded in the run's notebook; no consent, no read | the person; the script leaves the secrets out, refuses an inbox git does not ignore and never overwrites | — the person's own files, read on their consent; the copy lies outside the repository's history, and what `sa-ingest` writes stands behind its own row |
| a login, a new Python, an app setting, the cloud environment on their account — the person's own acts | the run waits for the person's word that it is done | the person, performing it | — the person's own act, not the skill's |

The rules of *How to run the conversation* and *Boundaries* — nothing written as a guess, people asked once, nobody asked where something goes, no box's questions carried, no task opened beyond the two exceptions, no process skill run, no read of the no-read directories — guard no act of their own: the agent running the skill holds them, and the person sees the result in the status and the report. The skill sends nothing outside the repository and asks for no secret. Switching a skill on after the report is the person's decision, and what that skill does stands behind its own gates.

## Edge cases

**Handled**

- *The session opens with the setup block, and the person asks for other work.* Onboarding first — the conversation about the person, then the settings inside it; other work only after their explicit skip, through `skip-session` (*When onboarding speaks first*).
- *The person wants setup put off for longer than the session.* A mark — `deferred` with the day, or `declined` with the reason — not a skip (*State*).
- *A question turns out to be about configuration* — a threshold, a layout, how task numbers are made. Stop and send it to the setup skill (Step 2).
- *A question of a foundation block turns out to depend on one department* — its offer, its tone, its system of record. It is that department's box: say so and leave it to the box's run (Step 4, Step 5).
- *Owners and the people registry disagree.* The setup skill's owners step takes the ids from the registry; the person is not asked again (Step 2).
- *The person has no registry entry.* The entry first, the station file after it — the script refuses an id with no entry (Step 3).
- *A new computer with a git address the entry lacks.* `register.py set --add-git`, plan first (Step 3).
- *A clean station with no git address at all.* Ask for the address and name, set them in this repository's git configuration once the person gives them, before the entry and the station file (Step 3).
- *The onboarding is spread over several sessions.* The norm: the probes and the run's marks say where it stands; `status` answers, not the chat (Step 0, *State*).
- *A new computer, or a second person.* The same command; only the gaps of their scope wait — the organisation's too until the first person's run is pushed and pulled here —, and each station goes through its own: a mark on a station check holds only on the station that wrote it, so nothing marked elsewhere hides a gap here (Invocation, *State*).
- *Two people go through onboarding at the same time.* Before the startup tasks: commit this run's writes, pull, check again — what a colleague already pushed is not written twice; after writing, commit and push at once (Step 3, *Startup tasks*).
- *A probe needs the person's own act* — a consent, `gh auth login`, a decision. The state `person`: say what the act is and wait (Step 1).
- *Hooks managed by another tool.* The setup skill's step 6 shows the message and leaves the choice to the person.
- *A probe did not run* — the state `unknown`, with its reason. Show the reason; fix it when the person can, else ask whether to defer it to a day or skip it with that reason.
- *The person asks for the blocks in another order.* Allowed at their explicit request; say what stays blocked (Step 4).
- *The placement rule set foresees no home for an answer.* Choose the home by the nearest kind and write its row in the same change; never ask the person where it goes (Step 4).
- *The answer is "we don't have one".* Written into the block's home like any answer; the block is done (Step 4).
- *The person tells about the company, its brand or who decides, though nothing asked it.* Write it where the company's startup task would put it; the task carries the rest (Step 4, blocks 1 and 2).
- *The person does not know an answer, or puts it off.* The mark and, at once, a task with the person as owner, said in one sentence; an open task on the same thing already — no second one (*How to run the conversation*, point 9).
- *The person cannot set up the cloud environment now* — no access to Claude Code in the cloud, the repository not on GitHub yet. A task for it, and the run goes on (Step 3, *The cloud environment*).
- *The person says they stop.* Give the close, then say in one sentence what waits and that `/sa-onboarding` comes back to it, and offer one task together; a break or a handover is never proposed before that (*How to run the conversation*, point 1, Step 6).
- *The foundation and the company are done, and a box's checks wait — dozens of them.* Give the close before the box's first question and go on with the box; the report and the task together wait for the end (Step 1, Step 6).
- *No register checks a block.* Run it from the questions, then propose the check that finds it (Step 4).
- *An import would bring in data about third parties before the consents are recorded.* Say what is missing and why, propose how to settle it and a task for it, and go on with the import (Step 4).
- *Many active topics in a department's collection.* Offer an import rather than asking about each one (Step 5).
- *The person's knowledge lies in folders on their computer.* The import after the blocks: a consent for each folder, the secrets left out by the script, the copy into the inbox and `sa-ingest`; a "no" is one notebook line and no task (Step 4, *After the blocks*).
- *The person's entry does not list the department of the argument.* `gaps --all-departments`, and the box's checks under its step (Step 5).
- *The person leaves a check open* — skips, declines, does not know, defers. A mark, and the skills it blocks named: they stay blocked (*State*, Step 6).
- *A session in the cloud.* No session-start message, and station checks refuse no skill there (*When onboarding speaks first*, Step 6).
- *The onboarding surfaces work to do* beyond what the person left open. Say so and propose it; do not open a task (*Boundaries*).
- *The data lives only in a directory under the no-read rule.* Ask the person to point at it as an import (*Boundaries*).

**Deliberately not handled**

- *Asking configuration questions of its own.* Configuration is the setup skill's: two skills asking about the same thing is configuration broken in two places (Step 2).
- *Asking where something goes.* The placement rule set says; a question the rule set answers costs the person and teaches the rule set nothing (Step 4).
- *Carrying a box's questions.* They are the department's, in its extension and its check files; a copy here would drift from them (Step 5).
- *Writing another person's data* — their entry, departments or meeting tools from what a colleague says. The registry holds a person's own data, and the person sees the plan before it lands (Step 3, block 2).
- *Marking a check done.* Whether a check passed is the probe's; a mark that says so would be a second copy of the state, and it would drift (*State*).
- *Holding the person to setup by force.* The hold is soft: no hook takes a tool away, and an explicit skip ends it for the session (*When onboarding speaks first*).
- *Opening tasks* beyond the startup tasks and the tasks for what the person left open. That is the registry's job, `sa-tasks` (*Boundaries*).
- *Running or switching on a process skill.* The run ends with the report and the offer of one task together; switching a skill on is a decision (*Boundaries*).
- *Deriving or looking up content in the person's place.* The skill collects what lives only in the person's head; a guess in its place looks exactly like knowledge (*How to run the conversation*, point 4). Reading the brand from the website is the company's startup task, not this run (Step 4, block 1).

**Unresolved — stop and ask**

- The onboarding tool is missing, or exits 2 — show `onboarding.py check-config` or the error, and ask; do not rebuild the status from the files.
- The placement rule set cannot be read, or its output warns of errors of shape — show what it prints and ask, rather than conclude that a kind has no home.
- The argument is both a block's id and a department's folder name, or neither — ask which is meant.
- The person says a check that blocks a skill is not needed for them at all — not a mark, since a mark never lifts a refusal: ask whether that check's own entry should carry the exception, and change nothing until the person decides.
- The person offers a login, a key or a live connection to a system instead of an export — ask whether they can export the data to a file to import; this skill names no other way in.
- An export contradicts what the person said, or two exports disagree, and the company's profile names no source of truth for that data — ask which one holds.
- An export comes in a format other than CSV, Markdown or email threads — ask how it should be read.
- Which input a skill needs, when no check names the skill and the skill's own text does not say — ask, rather than write a `blocks` entry on a guess.

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-onboarding.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. Record a case there when the person turned down what a block wrote, a plan or the report (`rejected`), or kept it after correcting a fact, a mark or a plan (`overridden`); when a block's content or the person's entry was gathered around the skill — written by hand, a gap closed without its probe seeing it (`bypassed`); when a check could not close — an import could not be read, a probe never ran, a configuration step stopped it, a block's content had no home — or a skill the report called ready refused for lack of data (`failed`); when a check closed only by a way this file does not describe (`workaround`); or when a better way to gather something was found (`better_way`):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-onboarding --signal <signal> --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
