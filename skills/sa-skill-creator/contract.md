# The skill contract — version 1

What every skill built by `sa-skill-creator` carries, why, and what the validator checks. Read it before writing or adopting a skill. The contract is about a skill's **shape**: a script can tell whether the parts are there, and only a person can tell whether what they say is right.

A skill declares the contract in its header. A skill without the declaration is a skill from before the contract: it passes the base checks, and nothing forces the rest onto it until somebody adopts it on purpose. A skill added to the repository from now on must declare it — the pre-commit check refuses it otherwise.

## 1. Files and the split of information

One skill is one folder holding `SKILL.md`. What goes where:

| Goes into | What | Why |
|---|---|---|
| `SKILL.md` | the procedure — steps in order — and the routing to everything else; the four sections of parts 3–6 | it is loaded in full every time the skill runs, so every line is paid for on every run |
| files beside it | material read on demand: a reference, a template, a long example, a format description | loaded only by the step that names it |
| `scripts/` beside it | small scripts the skill's steps call — the check of its output contract first among them — each with its test | a value a script can compute is not computed by a model |
| `lessons.yaml` | the lesson bank (part 6) — for a foundation skill `lessons/<name>.yaml` at the repository root instead | what the runs taught the skill, apart from its text; a foundation skill's folder holds the files the template ships, which every update overwrites, and where the template is built it is published — so its bank lies outside it |
| a tool folder outside the skill | runners, dependencies, large assets, anything a second skill also needs | the skill stays a thin router; heavy machinery has one home |
| the department's extension file | company or department content for a foundation skill | a foundation skill's files are overwritten on every update — content written into them is lost |

Rules the validator holds:

- Every file and folder beside `SKILL.md` is **named in `SKILL.md`** — with when to read or run it. A file nothing routes to is never read.
- No dependency folder (`node_modules`, a virtual environment) and no large asset inside the skill.
- `SKILL.md` past 15,000 characters (or 500 lines) draws a warning: move what is read on demand into a file beside it.

Rules a person holds for the layers — chosen from the skill audits' findings (a `SKILL.md` too long to read, the important part buried under history, a file reachable only through another file, a long file with no map):

- **`SKILL.md` carries the procedure and its gates, about 15,000 characters at most.** Examples, tables, long explanations and the full list of edge cases go into files beside it.
- **It opens with a table of contents** — right under the title, the steps and sections as the headings below name them, word for word, so a run sees the whole procedure before the first step.
- **A step whose detail lies beside the skill names its file in the step itself** and says it is read in full before the step is carried out; a heading a script, a role or another file cites by name or number stays in `SKILL.md`, its detail moved, never its name.
- **Routing goes one level deep**: every file beside is reached by a link straight from `SKILL.md`, not only through another file beside it.
- **A file beside longer than 100 lines opens with its own table of contents.**
- **The four sections of parts 3–6 stay in `SKILL.md`**; a long *Edge cases* keeps its rule there and the case-by-case list in a file beside.

Rules a person holds: one fact has one home — a skill points to the file that owns a value instead of restating it; a step that needs a number runs the script that computes it.

## 2. The header

```yaml
---
name: sales-outreach-followup   # equals the folder name: the layer's prefix, the process, the work
description: 'What it does. Use when … — with the phrases somebody would say.'
metadata:
  contract: "1"
  area: outreach                # the area of responsibility the skill belongs to, kebab-case — here its process
  gates: "consent-to-send"      # gate names, separated by spaces — or "none"
---
```

- **`name`** equals the folder name and carries the prefix of the skill's layer: a foundation skill `sa-`, a department's skill the prefix its marker file declares, a company skill the prefix `company/company.yaml` declares. Linking flattens the path, so the name is the only place the layer shows where a skill is chosen. Each layer's skills lie in its own folder: a department's in `<department>/skills/`, a company skill — work of the whole company that no department runs — in `company/skills/`, a foundation skill in the foundation's source. The foundation's source is replaced by every update from the template, so a repository's own skill never lies there.
- **`description`** is what the skill is chosen by: one sentence on what it does, then when to use it, with the words a person would actually say. Quote it when it holds a colon. Keep it to 250 characters at most (the validator refuses more) — the list of skills a model sees has a character budget of about 30 thousand, and a long entry pushes other skills out of it; what does not fit goes into the body of `SKILL.md`, whose first lines the model reads once the skill is chosen.
- **`metadata`** values are strings — quote numbers. `contract` is this contract's version. `area` names the area of responsibility, so that a check can ask whether every area has a role that covers it; the list of areas belongs to whoever defines the roles. `gates` is part 4. `platform` is optional, for a department's or the company's skill built for one platform — it makes or does something in that platform and works with no other: the folder name of that platform's brand in `<company folder>/brand/` (several separated by spaces), so that the skill may name that brand (check `hard-coded`, „What the validator checks”).

### The name and the area

After the prefix, the name says what kind of work the skill does. Which of three shapes the name takes, and what the area is, depends on whether the skill belongs to a process:

| The skill is | `name` | `metadata.area` |
|---|---|---|
| part of a process | `<prefix>-<process>-<work>` | the process |
| the whole process | `<prefix>-<process>` | the process |
| outside any process | `<prefix>-<work>` | the kind of work one role would answer for, not the skill — several skills may share it |

A process is a sequence of work the layer runs as one, with several skills taking part — for a sales department, the stages of its funnel. The skills of one process then stand side by side wherever skills are listed, and share the area a role covers.

A layer lists its processes under `processes`, as kebab-case names: a department in its marker file (`box.yaml`), the company in `company/company.yaml`, the foundation in `foundation-processes.yaml` beside this file. A script cannot tell a process word in a name from a work word unless the processes are written down somewhere. A layer that lists none has only skills outside a process as far as the check is concerned.

**A new process id carries the layer's prefix** — `<prefix>-<process word>`, e.g. `sales-first-contact` in a department with the prefix `sales`. The process words of two departments are then never the same id: a department grown on another's processes kept eight of their names, and the measures registers of both counted them as one. The skill of such a process is named `<process id>-<work>` (`sales-first-contact-prospecting`), or the process id itself for the whole process — the prefix is written once, and skill names look as they did. A process listed before this standard keeps its bare id and is matched as `<prefix>-<process>`; renaming it is a person's decision, because the id stands in skill names, areas and the measures registers' `processes`. The validator reads both shapes.

The validator warns about a skill under the contract in two cases: its area is a listed process and its name does not start with `<prefix>-<process>`, or its name starts with `<prefix>-<process>` for a listed process and its area is another. A process of several words (`after-sale`) is matched against the whole start of the name, and of two processes that both match, the longer wins. It is a warning, not an error: a skill named before this standard keeps its name, because the name stands in commands, links and documents. Renaming it is a person's decision for that one skill, taken when it is adopted.

### What the skill uses

A skill may declare in `metadata` what its steps use when an agent runs them:

```yaml
metadata:
  contract: "1"
  area: outreach
  gates: "none"
  tools: "Read Write mcp__mail__read_thread"   # tools of the harness and MCP tools, separated by white space
  shell_commands: |                                   # one command a line: the program's fixed words and the words it requires
    tools/py tools/sections/sections.py tree
  write_dirs: "departments/EXAMPLE_SALES/output"              # folders the skill writes to, relative to the root
  web_domains: ""                                     # hosts it reads from on the web
  subagents: ""                                       # subagents it calls
```

- **Text, every one**, because `metadata` carries text only. `tools`, `write_dirs`, `web_domains` and `subagents` are items separated by white space; `shell_commands` is one command a line, written as the stable words of the program and the words it requires (`mailer +send --draft`), never with the arguments that change from run to run.
- **A key left out means the skill does not say; an empty text means it uses none.** A step the person performs themselves is not declared.
- **Not in `allowed-tools`.** That field of the harness gives the listed tools permission without asking for the turn the skill runs in, and narrows nothing ([documentation](https://code.claude.com/docs/en/skills) → Pre-approve tools for a skill); a declaration written there would widen every session that runs the skill.

## 3. Output contract

The section **Output contract** says what the skill returns and in what shape — precisely enough that a script, not a reading, tells a finished result from an unfinished one.

| The result is | The contract names |
|---|---|
| a file | its path or path pattern, its header fields, its required sections |
| a record in a system | the system, the table, the fields written and their allowed values |
| a message for a person | the fixed parts, in order, and what may not appear |
| a result handed to another skill or a subagent | a file of a named shape — never prose in a reply — and the check the receiver runs |

Where a check can be a script, write the script into `scripts/` and name it in the section. Where it cannot, say who checks and against what. "A good summary" is not a contract; "a file under `data/` with `description:` and `updated:` in its header and a section per decision" is.

## 4. Gates

A gate is a place where the run stops until a judgement is made. The section **Gates** lists every irreversible act the skill performs and every rule it must hold, and for each: where in the procedure the run stops, and who judges.

| Kind | Judges | Use it when |
|---|---|---|
| deterministic | a script | the condition can be written as a rule over fields and files |
| human | a person | the act is irreversible or leaves the repository, the rule is not mature, or nothing else fits |

Choose in that order — script first. A model never judges its own output, and a gate on meaning is never a script.

The skill names its gates itself — kebab-case, after the act, or after the rule for a gate that holds a rule and guards no act — and the *Gates* section is their only record. `metadata.gates` lists those names; the validator checks that the *Gates* section names each. A skill that performs no irreversible act and holds no rule writes `none`.

A gate may have two judges: a script for what can be computed — a count, a date, a field — and a person for what the script cannot read, such as a threshold that lives in a policy written as prose. Say both in the section. Do not copy the threshold into the skill to make the script whole: the file that owns a value stays its one home.

Build a gate so that skipping it leaves a different trace than honouring it — a consent recorded before the act, a verdict written by the check. A gate whose bypass cannot be seen is indistinguishable from no gate.

**An act the person performs themselves is not the skill's act.** Pasting a prompt into a session elsewhere, paying, clicking in a system the agent cannot reach: the agent prepares it and says what it will do, and the person, performing it, is the consent. Such an act gets no gate row and no consent recorded by the agent — the *Gates* section names it as the person's own act and `metadata.gates` lists no row for it. The moment the agent performs it itself — a tool that pastes, pays or clicks — it is the agent's act, and its gate returns.

**A department's skill that needs data from a block of its department's onboarding** (`<department>/onboarding/<block>.yaml`) writes its name into `blocks` of that block's checks in the same change that creates it, then runs `tools/py tools/onboarding/onboarding.py check-config` — a check stops a skill from starting only when its `blocks` names the skill, so without the entry the skill starts without its data and the block waits in the background of the onboarding report (`tools/onboarding/README.md`). Which block a skill names, by what it does with the department's data, the header of each block file says (as the box skeleton ships them: `tools/box-skeleton/skeleton/onboarding/`).

## 5. Edge cases

The section **Edge cases** names what the skill does with a case its procedure does not cover. There are three ways, and each case goes to exactly one:

| Way | What the section holds | How a new one arrives |
|---|---|---|
| **handled** | the case and the rule for it | a lesson of kind `rule` or `anti_pattern`, accepted by a person |
| **deliberately not handled** | the case and **the reason** it is left out | a lesson of kind `exclusion` — the bank refuses one without a reason |
| **unresolved** | the cases on which the skill stops and asks | anything not in the first two |

Silence is the fourth way, and it is the error: a run that meets an unknown case and carries on has made up a rule. When a run stops on an unresolved case, the person's answer settles that run — and the case is recorded, so the answer can become a lesson instead of being asked for again next week.

## 6. The loop — after the run

The section **After the run** sends a run to the skill's lesson bank — `lessons.yaml` beside it, or `lessons/<name>.yaml` at the repository root for a foundation skill. It says: which signals make a run a case; the command that records one; that what should change in the skill is a proposal in the bank, never an edit the agent makes on its own. The other end of the loop is at the top of the skill: its first reading step runs the bank's `view`, so a run starts from the lessons a person accepted; where the harness runs hooks, the bank's hook hands the same lines over when the skill is invoked or its `SKILL.md` is read, and the step stays for a harness where no hook runs (`lesson-bank.md` → *What a run reads*). The bank's format is in `lesson-bank.md`.

The loop has five fixed properties. They are not advice — the scripts hold the first four, and the fifth is the gate:

1. **It learns from failure, not from success.** A case is recorded on a signal from a closed list — rejected, overridden, bypassed, failed, worked around, a better way found. A run that went through teaches nothing here, because a run can go through for the wrong reason.
2. **A lesson comes from a case.** Every lesson cites at least one. Nothing is distilled from an impression.
3. **Only an accepted lesson binds.** A proposal waits. The bank's `view` shows a run the accepted lessons and nothing else — those for everyone, for the person of the station and for the station itself, because a lesson can be for one of them only (`lesson-bank.md` → *Whom a lesson is for*).
4. **The bank stays light.** A lesson is one sentence that changes the next run — what to avoid, or what to do and how — and every text field has a length limit the script enforces. What a run reads is one line a lesson.
5. **A person decides on every lesson**, in a fixed format — what was observed, the lesson, what it applies to, what it does not apply to, what it loosens — so that reading it is cheap. The agent records the decision with who decided and their words; it never writes `accepted` for itself.

A change to the skill's own text — folding an accepted lesson in, or any other edit — passes the same gate: a person approves the content, the validator checks the shape.

## What the validator checks

`scripts/validate.py` — the checks, and the level of each for a skill under the contract and outside it.

| Check | What it holds | Under the contract | Outside it |
|---|---|---|---|
| `header` | the front matter reads as YAML, with `name` and `description` | ERROR | ERROR |
| `name` | `name` equals the folder name | ERROR | ERROR |
| `placement` | the prefix matches the source the skill lies in — `sa-` in the foundation's, a department's own in its folder, the one `company/company.yaml` declares in `company/skills/`, none of these in a repository's own source; the company's file is missing, has no `prefix`, or its prefix is `sa` or a department's — an error at every company skill | ERROR | ERROR |
| `placement` (own source) | a repository's own source (`kind: local`) is transitional: a skill in it is told its homes — a department's `skills/` or `company/skills/`; a skill a commit adds there is refused | WARN; ERROR for a new skill | WARN; ERROR for a new skill |
| `channel` | the name comes from one source; no tracked copy in an editor directory; no twin in a plugin source | ERROR | ERROR |
| `uses` | the declaration of what the skill uses (part 2) is text, and each item has its shape: a tool of the harness or an MCP tool, never a pattern; a command written as an entry of a list; a folder relative to the root with no `..` and no wildcard; a host with no scheme, port or path | ERROR | ERROR |
| `foundation` | a foundation skill names no department, no department's skill and no company skill | ERROR | ERROR |
| `hard-coded` | a department's or the company's skill names no person and no brand of this company: `SKILL.md` and every text file beside it (instructions, data, scripts, tests, styles, pages, templates) — not its lesson bank, not an `extensions/` folder, not the template's example department — carry neither the first name nor the id of a person of the people registry (`company/people.yaml`, read through its reader in `tools/people/`; an entry without `first_name` is no person) nor the name of a brand whose folder lies in `<company folder>/brand/` (the folder's words, case-blind, joined by spaces or hyphens — the path to that folder included). The names come from those two homes, never from the validator. The skill points to the home instead, or takes the value from the run's input, and what belongs to one company or department goes to its extension file. A first name is matched as written, so an inflected form is not found. A skill built for one platform declares its brand folder in `metadata.platform` and may name that brand, never a person; a declared name that is no brand folder warns | WARN | WARN |
| `description-length` | at most 250 characters | ERROR | WARN |
| `heavy` | no dependency folder, no file over the size limit | ERROR | WARN |
| `length` | `SKILL.md` within 15,000 characters and 500 lines | WARN | WARN |
| `contract` | the version is known; a new skill declares it; once declared it is not dropped | ERROR | ERROR for a new skill |
| `area` | `metadata.area` is a kebab-case name | ERROR | — |
| `naming` | the name and the area follow part 2 against the processes the layer lists; a list it cannot use is said at every skill of the layer | WARN | — |
| `gates` | `metadata.gates` is `none` or names, each named in the skill's text | ERROR | — |
| `sections` | the four sections exist and are not empty; no placeholder of the skeleton is left | ERROR | — |
| `bank` | the bank is named in `SKILL.md` and valid — `lessons.yaml` beside it exists; a foundation skill's `lessons/<name>.yaml` may be absent, which is an empty bank; every lesson's scope (`for`) is well formed and a lesson for one person was decided by that person; in a commit, no record is deleted, no state moves backwards and no scope changes without its entry in `rescoped`, also when a bank moves or its file is deleted | ERROR | — |
| `bank` (foundation folder) | no bank with records in a foundation skill's folder, under either name (`lessons.yaml`, `experience.yaml`); an empty one draws a warning | ERROR | ERROR |
| `unrouted` | every entry beside `SKILL.md` is named in it | ERROR | — |

An entry in `placement_exceptions` silences every `placement` finding of its skill, the warning of the own source included.

The validator runs in the pre-commit hook in its `--staged` form and halts the commit on an ERROR. It judges only the skills the commit stages, from the staged content, so another session's unfinished edit of a skill cannot stop somebody else's commit.

## Configuration

A repository's own file is `tools/skills/config.yaml`; both scripts read it by themselves when it exists, and `--config` names another. Every key is optional, and without a file the validator judges the foundation source, the company's skills and the departments' skills with the defaults below.

| Key | Meaning | Default |
|---|---|---|
| `foundation` | the foundation source, relative to the repository root | the folder this skill lies in |
| `company` | the company folder, relative to the repository root — its skills lie in `skills/` inside it, its prefix and processes in `company.yaml` beside them | `company` |
| `sources` | other sources: `path` and `kind` — `local` (the repository's own skills that belong to no layer: a transitional source, each skill in it told to move to a department or the company) or `external` (a submodule: counted for the channel check, not judged) | none |
| `plugin_sources` | folders of a plugin's skills, for the twin check | none |
| `editor_dirs` | the editors' skill directories, where a tracked copy is a second channel | the four known ones |
| `headings` | further names of the four sections, per section — for skills written in another language | English names only |
| `labels` | the words of the bank's review format | English |
| `placement_exceptions` | `skill` and `reason` — a skill allowed to lie where its prefix says it should not | none |
| `skip_pattern` | folders that are not skills (workspaces, snapshots) | `(-workspace\|skill-snapshot)` |
| `description_max`, `skill_lines_warn`, `skill_chars_warn`, `heavy_file_kb`, `bank_review_days` | thresholds | 250, 500, 15000, 500, 7 |

The departments and their prefixes are not configured here: the validator asks the entity layout module, over the task contract (`--schema`). Nor are the company's prefix and processes: they come from `company/company.yaml`, a file of the company, not a setting of this tool. Nor are the processes of the other layers: a department's come from its marker file, the foundation's from `foundation-processes.yaml`.

## The version

The contract's version changes when a skill valid under the old one would fail the new one. A skill names the version it was built to; the validator knows the versions it can judge and says so when it meets another.

## Foundation skills and company content

Moved here from the rules core (`FOUNDATION.md` → *Foundation Skills and Company Content*, first stage of the core's budget): the core keeps the rule in short form, with its reason; this section holds the rest.


A skill that ships with this core — a **foundation skill** — is the same file in every
repository made from it, and `/update-tools` (`tools/template-update/`) replaces it with each
new version rather than merging. So **a foundation skill is never edited to carry company or department
content**: the tone to write in, the house way of presenting a subject, local examples,
the people to name. That content goes into an **extension file** at a fixed place: content of the whole company into `company/extensions/<skill-name>.md`, content of one department into `<department>/extensions/<skill-name>.md` (the department layout: `departments/_template.md`). Neither file exists by default and the skill works without them; **when they exist, read them before you run the skill** — the company's first, then the department's of the work in hand. Where the department's differs from the company's, the department's wins; where an extension differs from the skill on content, the extension wins; on procedure, the skill does.

When the user asks to change a foundation skill for their own content, do not edit the
skill: say that it is foundation and the next update would overwrite the change, open or
create the extension file — the company's when the content holds for every department, the department's when it holds for one — and make the change
there. The skill then fits every department and every company, and no update destroys
what a company taught it.

**A department that wants a foundation skill to work its own way — another procedure, not only other content — clones it.** The copy goes into the department's `skills/` and is adapted to the department, not just copied: it gets a new name by the skill naming standard — the department's prefix and, when it belongs to one of the department's processes, that process — and the department's area of responsibility (`skills/sa-skill-creator/contract.md`, part 2). The name then tells the department's version from the foundation's wherever skills are listed. It is a department skill like any other: brought under the skill contract with the skill creator, developed by the department, and no longer updated from the template. Extension files and a clone are two ways for two needs: the extension adds content and keeps every update; the clone changes the procedure and gives the updates up.

**A skill the company writes for itself lies in its own layer, never in the foundation's folder.** A skill for one department's work goes into that department's `skills/<prefix>-<name>/`, with the prefix from its `box.yaml`; a skill for work the whole company does and no department runs goes into `company/skills/<prefix>-<name>/`, with the company's prefix from `company/company.yaml`. The root `skills/` holds only the foundation: every update writes there, so an own skill put there is reported by the skill validator and is overwritten the day the template ships a skill of the same name. Build a new skill with the skill creator (`sa-skill-creator`), which asks which layer the skill belongs to and puts it there; the department's folder and what an update leaves alone: `departments/_template.md`.

*Exception path:* the change is to the procedure and would serve every company — it belongs in the foundation, so report it to whoever maintains the template instead of patching the local copy; it serves one department only — offer the clone, and never edit the foundation skill in place. Content that holds partly for the whole company and partly for one department — the common part into the company's extension file, the rest into the department's. A new skill whose layer you cannot tell — it would serve two departments, or one department and the company — ask which department runs the work; when none does, the skill is the company's, and you say so.
