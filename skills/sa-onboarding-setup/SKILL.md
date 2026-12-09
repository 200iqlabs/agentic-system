---
name: sa-onboarding-setup
description: "One-time configuration of a knowledge base made from this template: content language, task numbering, owners, entity locations, thresholds, git hooks. Use on /setup, in a fresh repo, or to configure scopes."
metadata:
  contract: "1"
  area: onboarding
  gates: "write-to-our-repository instalacja-hakow-gita blok-ustawien-harnessu"
---

# /setup — configure a fresh knowledge base

Everything this walks through is **configuration, not code**. You edit
`tools/tasks/schema.yaml` and `tools/context-lint/config.yaml`; you never edit a `.py`
file. If something seems to require a code change, stop and say so — that is a gap in
the template, not a step for the user to work around.

Run the steps in order, as **one plan with one yes**. A knowledge base is configured once and lived in for years; a guess made here is a guess you keep paying for — so before anything changes, the person sees the whole of what this run will do in one short plan in their words, and answers once.

**Plain words, and only the questions only the person can answer.** The person is usually not a specialist of this system, and the onboarding skill's rule holds here too (its *How to run the conversation*, point 3): what you say names no file, key, hook, tool or command — it says what the thing is for ("so the system keeps its boards up to date when you save work", not "install the pre-commit hook"). Ask only what the person alone knows: the language of the boards, the layout of departments, a threshold they have a reason to change — and a task prefix only in a repository that keeps one series of task numbers and still carries the template's `REPO` (step 2). Everything else goes into the plan. **The yes is what the acts of class 4 or 5 need**: the changes of the station's and the harness's settings — the git hooks, the settings block, the skill links, the line-ending setting — and the removal of the example entity. The writes into the repository's own files — the labels, the owners, the company's declaration — need no yes of their own: they stand in the plan so the person sees them, and when the plan holds no act of class 4 or 5 they are written at once and said in one sentence. A step the person takes out of the plan is skipped and said so. You run every command yourself — the person types none; the names stay in what you run.

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-onboarding-setup
```

2. Nothing else up front: each step names the file it edits, and step 0 settles first which steps this run takes.

## Step 0 — Which steps this run takes

**Run from onboarding — nothing to ask here.** The onboarding skill runs this one for the gaps of configuration its tool finds — the checks of step `setup` that `tools/py tools/onboarding/onboarding.py gaps` lists, each with the command that fixes it. Run only the steps whose checks are among those gaps, all of them as one plan in the person's words with one yes — what the onboarding conversation already gave, the language and the company, is not asked again — and hand back to onboarding once, at the end. Do not ask whether this is a fresh clone or whether to reconfigure: the gaps say what to do. Only when the example entity is still there (a fresh clone of the template) does every step run in order, as it does on its own.

**Run on its own** (`/setup`):

```bash
tools/py tools/tasks/regen.py --check
tools/py tools/context-lint/lint.py
```

- **A fresh clone** — the registry holds only the example's tasks and the linter reports only the example's two entities (`EXAMPLE_DEPARTMENT` and its project `EXAMPLE_PROJECT`): every step runs in order.
- **Anything else** — a repository its vendor built from a release (it comes with the company and its departments, and without the example), or one configured before: run the steps of the setup gaps `onboarding.py gaps` lists, as above, with no question about reconfiguring. No setup gap at all — the person came to change something already configured: ask what, in plain words; reconfiguring a knowledge base in use is a legitimate request, and the example-entity step no longer applies.

## Step 1 — Language of generated content

The generator writes prose **into** your files: section headings, table headers, empty
states. Those strings live in the `labels:` and `report_labels:` blocks of
`tools/tasks/schema.yaml`, in English by default.

Ask which language the boards should be in. If it is not English, rewrite the values in
both blocks — **the keys stay as they are**, only the values change. Placeholders in
braces (`{live}`, `{done}`, `{date}`, `{name}`, `{who}`, `{age}`, `{start}`,
`{days}`, `{due}`, `{stamp}`, `{path}`) must survive verbatim; dropping one turns a
generated line into a lie or a crash.

Console output is deliberately **not** configurable — it leaves no trace in the repo, so
it stays English in the code.

After the change: `tools/py tools/tasks/regen.py` and show the user the result.

## Step 2 — How task identifiers are made

Read `id_scheme` in `tools/tasks/schema.yaml`. **This repository ships with `entity-random`**: every new task is `<entity prefix>-NNNN`, a four-digit number drawn under the prefix of the entity it is born in — the company's `prefix` in `company/company.yaml` (it ships as `org`; step 4 leaves a file that is there), each department's in its `box.yaml`. There is nothing to ask here: say so in one sentence, in plain words, and move on; `id_prefix` stays `REPO`, and no new task number is made under it.

**Only a repository that keeps `id_scheme: sequential`** asks for a prefix, as before. In `tools/tasks/schema.yaml` → `id_prefix` — it ships as `REPO` and must be changed: every task carries an `id` of the form `<id_prefix>-<number>`, and the prefix says *which registry*, so that a session opened somewhere else, handed `ACME-142`, knows where to report back. Ask for a short uppercase token, usually an abbreviation of the organisation: `ACME`, `KB`, `OPS` — letters and digits, no hyphen. Existing tasks are not renumbered by this step.

Finished when `tools/py tools/tasks/id_alloc.py check` exits 0 — the linter's check #15 and the onboarding check `org-id-prefix` ask the same.

## Step 3 — Task owners

In `tools/tasks/schema.yaml`:

- `owners` — one id per person who owns work. Lowercase, no spaces. Keep an
  everyone-task id (`shared` by default): it is what makes a task show up in every
  person's report.
- `shared_owner` — which of those ids is the everyone-task. Change it here too if you
  rename it in `owners`; the report reads this key, so a rename in one place only would
  silently drop shared tasks from every person's report.
- `owner_labels` — how each id is displayed. Optional; an id with no entry is printed as
  written.
- `default_owner` — whose report `/today` builds with no argument on a station that names nobody. Each station names its own person in `CLAUDE.local.md` (`person: <id>`, ignored by git), and that wins; the default only covers a station without it (`FOUNDATION.md` → *Task Registry* → *Report*).

**Owners come from the people registry, and setup asks nobody about people.** The ids for `owners` are the ids of the active people of the people registry in the company folder (the onboarding tool's configuration names its path): the onboarding skill writes a person's entry in its step of the person, so nobody is asked about people twice. **The registry's people replace the template's examples**: the contract ships with the example owners `alice` and `bob`, whom no registry entry claims — take them out of `owners` and `owner_labels`, keep the everyone-task id (`shared_owner`, `shared` as shipped), add the ids the registry has and `owners` lacks with `owner_labels` from their names, and set `default_owner` to the person this station names. Another owner id the registry lacks is no example: it stays, and it is that person's own onboarding that adds their entry. It is a write into the repository — in the plan, said in one sentence, with no yes of its own — and `tools/py tools/people/check.py` then shows no `MISSING` owner. A person with no entry yet goes through the onboarding skill's step of the person first, and this step runs after it — never with ids made up here or read from the git config.

**The releases' commits are not a person.** A repository made from this version's releases together with their history — an import, or a clone pushed to a new remote — carries the release commits under the licensor's release author (the author of the commit a release tag `wydanie-…` points at), and `check.py` lists that address as `UNKNOWN` (exit 3, a finding, while those commits are inside its window of 30 days): it is the licensor's release, not a gap of the person — do not ask the person about it. The first person whose setup meets it adds one entry for it, once for the whole repository: `tools/py tools/people/register.py add --id foundation-releases --role unsettled --name "Foundation releases (licensor)" --git <that address>` (the plan, then `--write`) — no role, no channels, no tasks, never among `owners`; a write into the repository in the plan, said in one sentence. A repository made with "Use this template" carries no release commits, and nothing is added.

## Step 4 — Where entities live: departments or flat scope roots

The template supports two layouts, both declared in `tools/tasks/schema.yaml` and
described in `FOUNDATION.md` → **Entity Context Management**. It ships with the second one:
`entity_roots: []`, a `departments` section with `roots: [departments]`, and the example
at `departments/EXAMPLE_DEPARTMENT/`. Ask what the user actually tracks, and let the
answer pick the layout — do not pick it for them:

- **Departments** — the organisation has areas that each run their own projects (sales,
  operations, product), or keeps kinds of entity that belong to one area (a sales
  department's customers and prospects). Keep the default.
- **Flat scope roots** — one kind of work, or a base small enough that grouping would be
  ceremony: every folder under a root such as `projects` is an entity.

**Departments.** Nothing in the linter's config needs to change: the linter, the task
generator and the link graph all read the department layout from the contract. Each
department the user names now (it can also wait for the first real work) is opened with the
`sa-new-department` skill, never by hand here: it lays the department down from the box
skeleton in `tools/box-skeleton/` — the marker `box.yaml`, the rules file, the card, the board,
the catalog, its placement table, its rule store and its onboarding steps —
adds its row to `departments/_index.md` and its scope row, and runs the checks. What the
department later keeps as entities besides its projects goes under `collections` in its
`box.yaml`, declared with the first such entity, each with `shape: folder` (and an optional
`anchor`, e.g. `customer.md`) or `shape: file` and an `_index.md` of its own; the department's
own `_index.md`, listing its projects, is owed from the first project on.

Which files each kind of entity must carry is `layout` in
`tools/context-lint/config.yaml`. Change it only if the user's anchor files are named
differently from the defaults there. A department root other than `departments` is a
change to `departments.roots`.

**Flat scope roots.** Add a root per kind of thing the user tracks — projects, clients,
partnerships. Two files must agree, and they are the same list seen from two angles:

- `tools/tasks/schema.yaml` → `entity_roots` — where a `tasks/` directory may live, and
  which entities the report checks for silence.
- `tools/context-lint/config.yaml` → `scan_roots` — each with its `required_files` (the
  anchor file name differs per scope: `project.md`, `client.md`, …) and its `index`.

Create the directory and an `_index.md` for each new root, and put a `_template.md` in
it — the project half of `departments/_template.md`, adjusted to that scope's anchor
file.

**If they disagree, the tools disagree**: the linter will check an entity whose tasks
the generator refuses to index, or the other way round. Re-run both after editing.

Leave the `departments` section in the contract until step 7, whichever layout is
chosen: the example lives under it, and removing the section first would drop the
example's tasks from the index while its folders are still on disk.

**The company — always there, with either layout.** The `company` key in `tools/tasks/schema.yaml` ships set, and the company folder ships with `status.md`, `catalog.md`, the skeleton of the people registry; the content of onboarding's company block lives there too. There is nothing to ask: the people registry lives in the company folder from the first day, even with one person. The company is one entity in one fixed place (`FOUNDATION.md` → **Entity Context Management**, the company): it gets no row in any `_index.md` and holds projects and collections but no departments, so its path may not contain a declared root; its `tasks/` appears with its first task.

**The company's declaration — `company.yaml` in the company folder.** The file gives the company layer its prefix: the word the company's task numbers are drawn under (step 2), and the one its own skills (`<company folder>/skills/<prefix>-<name>/`) carry; the onboarding check `org-company` expects it. A repository built for a client ships with it, as `prefix: org`, and **a file that is there stays as it is** — nothing to ask and nothing to write; so does one the skill creator wrote with the company's first skill. Only a repository whose company folder lacks it — a clone of the bare template — gets it here: write it with one line, `prefix: org`, under a comment saying what the file declares, and say so in one sentence, with no question. It is a word for the layer, not the company's name: another one only when the person asks for it — lowercase letters, never `sa` (the foundation's) or a department's prefix.

**Either way, folder names are commit scopes and must be unique across the whole
repository** — a project may not share its name with a department or with a project
elsewhere (lint check #24). Say so when the user names one twice; do not rename anything
for them.

## Step 5 — Thresholds

In `tools/context-lint/config.yaml` → `thresholds`:

- `freshness_days` (default 30) — how long before a `status.md` counts as stale.
- `status_max_lines` (default 80) — how long a `status.md` may get before it stops
  fitting on one screen.

The defaults are reasonable. Only change them if the user has a reason; say that rather
than prompting for a number they have no basis to pick.

Also worth a look while you are here: `catalog_exclude_dirs`. Any directory that fills
up mechanically — generated runs, bulk exports — belongs there, or the linter will ask
the user to catalogue a thousand files one by one.

## Step 6 — Install the git hooks

```bash
bash tools/hooks/install.sh
```

This is what keeps the generated sections honest: edit a task file, and the boards that
summarise it are correct in the same commit. Without it, every `_index.md` is stale
until somebody remembers to run the generator.

Verify it took: the script prints `installed:` for `pre-commit`, `post-commit`, `commit-msg`, `post-checkout` and `post-merge`; a hook Git LFS wrote under one of those names is replaced, and its line says so (`in place of Git LFS's own hook, whose command it runs`). If it
stops instead, its message names the reason. Usually another tool already manages this
repository's hooks — a `core.hooksPath` setting, or a hook the script did not write (Git LFS's standard hooks do not count: the script replaces them). Show the
user the message and leave the choice to them. The hooks then have to be called from that
tool's own, and that is their setup to change, not yours.

**The harness hooks need no installing.** `.claude/settings.json` arrives built: the hooks
that hand a starting skill its accepted lessons are its generated block, written from
`tools/settings/foundation.json` and fenced by the `AUTO` key.
Confirm it with `tools/py tools/settings/settings.py check` — it prints nothing when the
block is in order. Tell the user the one rule that goes with the file: a hook of their own
goes after the generated ones, their own keys anywhere, and a change to the generated part is
made in the source and written with `settings.py build` (`tools/settings/README.md`). A user
who already has a status line of their own and wants to keep it lists `statusLine` under
`own_keys` in `tools/settings/config.yaml` and runs `build`: the foundation's hooks still
arrive, its status line does not — do not decide that for them.

**Link the skills.** The skills — the foundation's, and later the departments' and the company's — reach the agent only through the editors' skill directories, and nothing puts them there until the linking tool runs:

```bash
bash tools/skill-links/link.sh
```

It prints one line per linked skill and ends with exit code 0; on Windows it hands the linking to its PowerShell twin by itself. Exit 1 names a conflict — a name from two sources, a real folder where a link should go — and exit 2 a missing Python or an unreadable configuration: show the user the message rather than linking by hand. Tell the user to run it again after adding or moving a skill (`tools/skill-links/README.md`).

**Quiet the line-ending warnings on a station that converts them.** Git for Windows installs with `core.autocrlf=true`, and the tools and the agent write files with LF endings, so every `git add` and every commit on such a station prints a warning per file — "LF will be replaced by CRLF the next time Git touches it" — hundreds of lines on a commit of an update, burying the messages that matter (the clean station's trial, 23.10.2026). The conversion it announces is harmless: the files a shell runs are pinned to LF in `.gitattributes`. Check the station with `git config core.autocrlf`: `true` — put into the plan, in plain words, what the warnings are and, on the plan's yes, run `git config core.safecrlf false`, which silences them for this repository only and changes no file; anything else — nothing to do. Do not change `core.autocrlf` itself or add a line ending to `.gitattributes` for every file: that would rewrite the endings of the whole working tree on the next checkout.

## Step 7 — Remove the example entity

Do this **last**, and only on the plan's yes — a removal is an act the person says yes to; up to this point the example is what makes the tools return something visible.

```bash
git rm -r departments/EXAMPLE_DEPARTMENT
tools/py tools/tasks/regen.py
```

That removes the example department and its project together. Then remove the
department's row from `departments/_index.md`, and delete the `template_example_entity`
key from `tools/tasks/schema.yaml` — it exists only to say "this knowledge base has not
been set up yet", and that stops being true here.

If step 4 chose **flat scope roots**, this is also where the department layout goes:
delete the `departments` section from `tools/tasks/schema.yaml` and the now-empty
`departments/` directory (its `_index.md` and `_template.md` with it). A department root
left declared with nothing in it breaks nothing, but it tells the next reader a layout is
in use that is not.

Re-run the linter afterwards. It should report `0 findings`, and the number of entities
scanned should be exactly the number created in step 4 — **0** if none were. That count
is the point: it tells the user the knowledge base is empty rather than misconfigured. As
soon as they add a real entity, the number moves.

## Step 8 — Hand over

**Run from onboarding — hand back, with no handover message**: say in one sentence that the computer is ready and go on with the onboarding's next question. On its own, tell the user, in a few lines and plain words (a command only where they will type it):

- which scopes now exist and where to put the first entity,
- that `/lint` reports and never fixes, while `/sa-close-session` fixes and commits,
- that `AGENTS.md` is theirs to extend (`CLAUDE.md` only imports it) — the conventions are a
  starting point, and the reasoning is written down precisely so they can tell which rules
  they may bend.
- that the content the system stands on — the company, the people, the way of working, the boundaries — and the person's own entry are gathered by `/sa-onboarding`, the next step, and a department's box by `/sa-onboarding <DEPARTMENT>`. Run from onboarding, hand back to it instead of handing over.

## Boundaries

- Do **not** edit any `.py` file. Everything here is configuration.
- Do **not** commit on the user's behalf unless they ask — run from onboarding, the onboarding skill commits the configuration with its startup tasks (its Step 3, *Startup tasks*).
- Do **not** delete the example entity before step 7, and never without the plan's yes.
- Do **not** invent owner ids, scope names, or thresholds. Owner ids come from the people registry (step 3); ask the person for the rest.

## Output contract

A configured knowledge base, and a short handover message. The run is finished when every part below holds; each is judged by the command its step already runs.

| Part | Finished when | Checked by |
|---|---|---|
| language (step 1) | the values of `labels:` and `report_labels:` in `tools/tasks/schema.yaml` are in the language the user chose; the keys and every brace placeholder are unchanged | `tools/py tools/tasks/regen.py` writes the boards from them; the user reads the result |
| task identifiers (step 2) | `entity-random`: the company declares `prefix`; `sequential`: `id_prefix` is the user's token, not `REPO` | `tools/py tools/tasks/id_alloc.py check` exits 0 — the linter's check #15 asks the same |
| owners (step 3) | `owners` holds the ids of the registry's people and the everyone-task id, the template's examples gone; `owner_labels` from their names; `default_owner` the person this station names | `tools/py tools/people/check.py` shows no `MISSING` owner |
| where entities live (step 4) | departments: every department named now was opened by the `sa-new-department` skill — the files of the box skeleton and its row in `departments/_index.md` (`tools/py tools/box-skeleton/create.py --check --name <NAME>` exits 0); flat scope roots: `entity_roots` and `scan_roots` list the same roots, each with its directory, `_index.md` and `_template.md`; the company: the `company` key set, its folder as shipped, in no `_index.md`, and `company.yaml` in it declaring the prefix — as shipped, or `org` written where it was missing | the generator and the linter, run again after the edit; `tools/py tools/onboarding/onboarding.py gaps` no longer lists `org-company` |
| thresholds (step 5) | the defaults, or values the user gave a reason for | the user |
| hooks and skills (step 6) | the installer printed `installed:` for `pre-commit`, `post-commit`, `commit-msg`, `post-checkout` and `post-merge`, or it stopped and the user has its message; `tools/py tools/settings/settings.py check` prints nothing; the linking tool ended with exit code 0, or the user has its message | the installer's, the check's and the linking tool's own output |
| line-ending warnings (step 6) | on a station where `git config core.autocrlf` prints `true`, `git config core.safecrlf` prints `false` — or the person declined; elsewhere nothing | `git config core.safecrlf` |
| the example entity (step 7, fresh clone only) | `departments/EXAMPLE_DEPARTMENT` is gone, its row is out of `departments/_index.md`, the `template_example_entity` key is out of the schema — and with flat scope roots, the `departments` section and directory too | the linter: `0 findings`, and exactly as many entities scanned as step 4 created |

The handover is a message for the user with the four parts of step 8, in that order: the scopes that exist and where the first entity goes; that `/lint` reports and never fixes while `/sa-close-session` fixes and commits; that `AGENTS.md` is theirs to extend; and that `/sa-onboarding` is the next step — run from onboarding, a hand-back to it instead. Nothing is committed unless the user asks (*Boundaries*).

No script of this skill checks the run as a whole: the generator, the linter, the installer and the settings check each judge their part, and the user judges what none of them reads — the language of the labels and whether the owners are the right people.

## Gates

| Act or rule | Where the run stops | Who judges | Registry row |
|---|---|---|---|
| writing the configuration — `tools/tasks/schema.yaml`, `tools/context-lint/config.yaml`, the company's `company.yaml` where it is missing, a department's or a scope root's files and its index row, the boards the generator writes from them | — it does not: a write into our own repository, shown in the one plan and said in one sentence; with no act of class 4 or 5 in the plan it is written with no question | the agent; git traces the write and it can be undone | `write-to-our-repository` |
| removing the example entity — the example department, its index row and the `template_example_entity` key; with flat scope roots, the `departments` section and directory too | step 7, last, and only on the plan's yes | the user; the removal stays recoverable from git | `write-to-our-repository` |
| committing the configuration | not in this skill unless the user asks (*Boundaries*); run from onboarding, the onboarding skill commits it with its startup tasks | the user; from onboarding, that skill's rule | `write-to-our-repository` |
| installing the repository's git hooks — starters written into the directory git runs hooks from, which git does not track; from then on every commit, checkout and merge runs the repository's hooks | step 6, on the plan's yes | the user; `tools/hooks/install.sh` writes nothing, and says why, where another tool manages the hooks (`core.hooksPath`), where a hook it did not write is in place (Git LFS's standard hook excepted, which it replaces), or where the tools sit in a subfolder of a larger repository | `instalacja-hakow-gita` |
| rebuilding the generated block of the harness settings file (`.claude/settings.json`) — only when the user keeps a status line of their own and lists `statusLine` under `own_keys` | step 6, after the user decides to keep their status line — the skill does not decide it for them | the user decides; `tools/settings/settings.py` holds the block: `check` reports it edited by hand, stale or missing, and `build` refuses to overwrite a block edited by hand | `blok-ustawien-harnessu` |
| setting `core.safecrlf false` in this repository's own git configuration — a setting of the station's checkout, outside the repository's history | step 6, on the plan's yes | the person; it silences warnings and changes no file | — a station setting; no row of the repository's registry covers it |

The other rules of *Boundaries* — no `.py` file edited, no owner id, scope name or threshold invented — guard no act of their own: the agent running the skill holds them, and a breach shows in the plan the person reads before their yes.

## Edge cases

**Handled**

- *The repository is not a fresh clone* — its vendor built it from a release, or it was configured before. Run the steps of the setup gaps with no question about reconfiguring; only with no gap at all, ask what the person wants changed; the example-entity step no longer applies (step 0).
- *Run from onboarding on a repository with no example entity.* Never the fresh-clone question: the gaps say which steps run (step 0).
- *Something seems to require a code change.* Stop and say so: it is a gap in the template, not a step for the user to work around (the introduction).
- *The boards are to be in a language other than English.* Rewrite the values only; the keys and every brace placeholder stay as they are (step 1).
- *The user names one folder twice, or a name another entity already holds.* Say so; rename nothing for them (step 4).
- *The user's anchor files are named differently from the defaults.* Change `layout` in `tools/context-lint/config.yaml` (step 4).
- *The user chose flat scope roots.* Keep the `departments` section until step 7, then remove it with the example (steps 4 and 7).
- *The company folder has no `company.yaml`* (a clone of the bare template). Write `prefix: org` with no question and say so; another word only when the person asks. A file already there — a repository built for a client ships with it — stays as it is (step 4).
- *The user has no reason to change a threshold.* Keep the default and say so, rather than asking for a number (step 5).
- *A directory fills up mechanically.* It belongs in `catalog_exclude_dirs` (step 5).
- *The hook installer stops.* Show the user its message and leave the choice to them (step 6).
- *The user keeps a status line of their own.* `statusLine` under `own_keys`, then `build`; the user decides, not the skill (step 6).
- *A station whose git converts line endings (`core.autocrlf=true`, Git for Windows).* `git config core.safecrlf false` on the plan's yes; `core.autocrlf` and `.gitattributes` stay as they are (step 6).
- *Run from onboarding.* Only the steps of the gaps its tool lists, as one plan with one yes, handed back to onboarding once; what the conversation gave is not asked again (step 0).
- *Owners and the people registry disagree, or the person has no entry yet.* The registry's ids go into `owners`, in place of the template's examples `alice` and `bob`; a person with no entry goes through onboarding's step of the person first, and nobody is asked about people here (step 3).

**Deliberately not handled**

- *Editing a `.py` file.* Everything here is configuration; a change that needs code is a gap in the template, reported rather than patched (the introduction, *Boundaries*).
- *Renumbering existing tasks after the prefix changes.* On a fresh clone the only tasks are the example's, which go away in step 7 (step 2).
- *Making the console output configurable.* It leaves no trace in the repository, so it stays English in the code (step 1).
- *Wiring the hooks into another tool that manages them.* That tool's setup is the user's to change (step 6).

**Unresolved — stop and ask**

- The prefix changes in a knowledge base already in use, and its tasks carry the old one — ask whether they stay as they are or renumbering is a separate job.
- The layout changes in a knowledge base that already holds entities — ask whether moving them is part of this run.
- After step 7 the linter reports findings, or a count of entities other than the number step 4 created — show what it reports and ask before changing anything.
- `settings.py check` reports the block edited by hand, stale or missing — show its message and ask whether to rebuild the block from its source.

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-onboarding-setup.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. Record a case there when the user turned down a value or a layout the run proposed (`rejected`), or kept it after changing by hand what the run wrote (`overridden`); when the configuration was done around the skill — edited by hand, or the example removed outside step 7 (`bypassed`); when a step could not finish — the installer stopped, the generator or the linter refused, a step seemed to need a code change (`failed`); when a step reached its end only by a way this file does not describe (`workaround`); or when a better way to configure something was found (`better_way`):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-onboarding-setup --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
