# template-update — new versions of the tools

A repository made with **Use this template** has no link back to the template: no shared
history, no "Sync fork" button, nothing to pull. A fork would have one, but a fork of a
public repository cannot be private, and a knowledge base has to be. The template gets
fixes every week; without this tool every repository made from it stays on the day it was
made.

`update.py` clones the template, compares it with your repository and replaces the template's files under the foundation paths ([below](#what-an-update-replaces)). Outside them it writes the lines of the template's `.gitattributes` that yours lacks, appended at the end ([below](#gitattributes--lines-not-the-file)), the files a migration of the release rewrites in a new shape, keeping every value ([below](#migrations-of-your-files)), and, after `--apply`, what its steps owe the repository ([below](#after-an-update)). Your knowledge (`context/`, `departments/`, `company/`) and your lesson banks (`lessons/`) are never replaced, and `AGENTS.md` and `CLAUDE.md` are only compared. In Claude Code, run it as `/update-tools`.

```bash
tools/py tools/template-update/update.py            # the plan — writes nothing
tools/py tools/template-update/update.py --apply    # write it
```

## Where new versions come from

In this version the template is the **public repository of releases**, `https://github.com/200iqlabs/agentic-system`: `source` in `config.yaml` names it and `ref: main` takes the latest release. It works like an upstream the update pulls from — through this tool's plan and protections, not as a git remote merged into your history: your repository shares no history with the releases, and your setup changes foundation files a merge would fight over.

- **A release** is one commit on `main` of that repository, tagged with the release's name. Access is public and read-only; no key is needed.
- **The installation is an update too.** A repository built from the foundation has no record until its first `--apply` from the repository of releases; that run changes no file, but writes `synced.json` and the self-description, so the foundation version is known from the first day. The build of a client's repository does it with `--release`.

## What an update replaces

| Path | What the update does |
|---|---|
| `tools/`, `skills/`, `.claude/commands/` | replaced, except the `keep` list (yours once filled in) |
| `FOUNDATION.md`, `IDENTITY.md` | replaced — the rules core and the agent's identity are the foundation's |
| `.githooks/` | replaced — the hook starters |
| `placement.yaml`, the five per-path rules in `.claude/rules/` | replaced |
| `rules.yaml` | **merged** ([below](#the-rule-store-is-merged)) |
| `registry/` | replaced — the registers in the root; your files there — `registry/decisions/`, `registry/task-index.md` — are on the `keep` list |
| `.gitattributes` | only missing lines appended |
| `AGENTS.md`, `CLAUDE.md`, `.gitignore` | compared and reported, never written — `AGENTS.md` is your company's entry file |
| `company/`, `departments/`, `context/`, `lessons/`, `.claude/rules/company/`, `.claude/settings.json` outside its generated block | never replaced; a file there changes only when a migration of the release rewrites it in a new shape, every value kept ([below](#migrations-of-your-files)) |
| `events/`, `sessions/` | never written — not by a migration either |

The list is `paths`, `keep` and `compare` in `config.yaml`; the shipped config and yours are merged, so a path a release adds is taken by the update that brings it. The script refuses a `paths` entry outside the foundation roots it knows (`FOUNDATION_ROOTS` in `update.py`).

**A path the template stops keeping** is named under `no_longer_kept` in the shipped config: it leaves the merged `keep` list even where your copy of `config.yaml` still names it — your copy is on the `keep` list itself, so without this a path kept once would stay kept in every repository that ever took it. Only an entry written the same way leaves; a narrower one of yours under it stays kept. The plan names the line to take out of your copy (on the `KEEP` line of `config.yaml`). No update has recorded those files yet, so on the first update after the change a file changed here cannot be told from an older version of the template's: each `UPDATE` there says so, and a file the template shipped under an older name stays `LOCAL` — remove it if it was the template's; from then on they are recorded like any other. The list is read by the update script the release brings, so it works from the update after the one that brings it.

## The rule store is merged

`rules.yaml` in the root is the foundation's rule store, yet a client writes to it in one narrow way: `tools/rules/counter.py` raises the counter of a foundation rule whose signal came back, and appends where it came back to its `source`. Replacing the file would lose that; refusing to replace it would stop every foundation rule from ever changing. So the update merges it, rule by rule, against the previous release's text (read from the repository of releases at the commit `synced.json` names):

- the release's text of every rule wins; a counter raised here is raised by as much in the release's record, and the sources appended here are appended there — `MERGE`;
- a rule only here — in neither release — stays at the end, and the plan says to move it to `company/rules.yaml`: your rules have their own home;
- a merge that comes out as the text already here writes nothing: the update that merged it was the last to have work there. A rule only here is then one `LOCAL` line, not a `MERGE` on every plan, and a raised counter is no line at all; the record still follows the file, so it is not counted as a split of the installation;
- a rule the release dropped goes; the covering role you set stays;
- any other edit of a foundation rule here is not carried over — the plan names it, git keeps it, and the vendor takes it into the foundation; send it through support;
- a store that cannot be read safely is a `CONFLICT`, and nothing is written.

**What the merge overwrites is kept.** Before `--apply` writes the merged store, every value written here that the merge does not carry — the last occurrence of a signal (`source_signal.last`), a `state` you changed, an edited text, a field of a rule the release dropped — goes to one file of the run, `.foundation/rule-store-backups/<date>-<time>.yaml` (`rule_backup.py`): the store, the rule, the field, the value before and after (`null` when it is gone), and the time of the run. The plan says how many values that is; nothing overwritten — no file. To put a value back, copy `before` into that field of that rule in `rules.yaml` and commit; nothing restores it for you. A rule of your own belongs in `company/rules.yaml` all the same.

## Migrations of your files

A release that changes the shape of a file you write — a register you add rows to, a store whose counters you raise, the configuration you filled in at setup — carries a migration in `tools/template-update/migrations/` that rewrites your file in the new shape and keeps every value. The update runs the migrations of the release it fetched:

- **the plan** runs them in turn on a copy of your repository — each one's result written there for the next to read, your files untouched — and lists every file one would rewrite as `MIGRATE`, with the migration and the release your file comes from;
- **`--apply`** writes the release's files, then runs the migrations, then once more to check that nothing is left for a second run — each reported `done` or `FAILED` with the command to run it again;
- **a migration that cannot run** — it refuses a file in a mixed shape, its file has uncommitted changes, it names a file no migration may write — is a `CONFLICT` or `SKIP` in the plan, the migrations after it are not run, and `--apply` then writes nothing at all: new tools over a file left in the old shape is what migrations exist to prevent;
- **`--only`** runs none — they rewrite files outside the paths you named — and the plan says so.

Every migration is idempotent, so all of them run on every update and nothing records which already ran: a file in the new shape is no change. What a migration may and may not do, and how one is written: [`migrations/README.md`](migrations/README.md).

## One station writes the update

A deployment with several stations takes each update on one of them; the others get it with the team's changes. Two stations that both run `--apply` each write `synced.json`, the deployment's self-description (`.foundation/`) and the merged `rules.yaml` in their own way, and the exchange of changes then meets two versions of the same files (gap L13 of the update tests of 24.10.2026). `update_station` in `tools/template-update/deployment.yaml` — yours, on the `keep` list — names that station by the `station:` line of its station file (`CLAUDE.local.md`):

- **named, and this is the station** — the plan says so, and `--apply` writes;
- **named, and this is another station, or one whose station file names none** — the plan is shown; `--apply` writes nothing and says where to run the update;
- **empty, or no file** — any station writes, and the plan says that none is named;
- **a file that cannot be read** — the run stops before anything is written: read as empty, it would let a second station write.

The station is named when the deployment starts. When it is gone for good, change the line before another station runs the update. The line is read by the update script the release brings, so the first update to that release still writes wherever it is run.

## What it will not do

| Situation | What happens |
|---|---|
| A file on the `keep` list (`tools/tasks/schema.yaml`, the tool configurations) differs from the template's | `KEEP` — never overwritten. The report names the top-level keys the template has and yours lacks |
| A `keep` file is missing (a new tool brought its configuration) | `ADD` — copied once, yours from then on |
| A tool file has uncommitted changes, or an untracked or git-ignored file stands where the template has one | `SKIP` — commit, stash or move it, then run again |
| A folder stands where the template has a file, or a file where it needs a folder | `SKIP` — nothing written |
| A template file differs only in letter case from a file here (`skills/research/` vs `skills/Research/`) on a file system that treats them as one (Windows, macOS) | `SKIP` — rename one of them; neither is written or removed |
| A template entry is not a regular file — a symbolic link, a submodule | `SKIP` — judged by git's mode, so a link cloned as a plain file is still not copied |
| A tool file was changed here after the last update and the template changed it too | `CONFLICT` — nothing written; merge by hand |
| A file in `tools/` that the template never had | `LOCAL` — left alone |
| `CLAUDE.md` or `.gitignore` differs from the template's | `DIFFERS` — reported for review, never written. Line endings, blank lines and a block a station's tool keeps in the file — the links `tools/sync-skills.sh` writes into `.gitignore` between `# BEGIN … (auto-managed …)` and `# END …` — are no difference (gap L15) |
| Your `.gitattributes` lacks a line the template's has | `APPEND` — added at the end; your own lines are never changed or reordered |
| Your `.gitattributes` sets the same pattern with other attributes (`tools/py -text`) | `DIFFERS` — yours kept, the template's line not appended |
| A file the template's `.gitattributes` pins to LF is checked out here with CRLF | `UPDATE` — *line endings CRLF → LF*; anywhere else CRLF alone is no change |
| A link — symbolic link or Windows junction — on the way to a file here, or a symbolic link in the template | `SKIP` — not followed, so nothing is written outside the repository |
| `tools/template-update/config.yaml` here or in the template cannot be read, or a list in it is not a list | The run stops before anything is written — read as empty, it would drop the `keep` list |
| Your `config.yaml` keeps a path the template lists under `no_longer_kept` | Not kept any more — `UPDATE` from the template; the `KEEP` line of `config.yaml` names the line to take out ([above](#what-an-update-replaces)) |
| `tools/template-update/deployment.yaml` names another station as the update station | The plan is shown; `--apply` stops before anything is written ([above](#one-station-writes-the-update)) |
| `paths` names anything outside the foundation roots (e.g. `context/`, `company/`, `lessons/`, `AGENTS.md`, `CLAUDE.md`, `.gitignore`, `.claude/rules/company/`), or a path with `..` | The run stops — your knowledge, rules and git are never the template's |
| `rules.yaml` here differs from the release's | `MERGE` — the release's rules with the counters raised here ([above](#the-rule-store-is-merged)); `UPDATE` when nothing here needs keeping; nothing written when the merge is the text already here (`LOCAL` while it holds a rule only here) |
| `--source` carries a user or token (`https://user:token@…`) | Used for the clone, but printed and written to `synced.json` without it — authenticate with git's credential helper or SSH instead |
| A planned file changed between the plan and the write (another session, an editor) | The run stops before the first write — run it again |
| A migration of the release would rewrite a file of yours | `MIGRATE` — rewritten after the release's files, every value kept ([above](#migrations-of-your-files)) |
| A migration refuses a file (both shapes in it, a value it cannot map), prints no valid result, or names a foundation file, `.git/`, `synced.json`, `events/` or `sessions/` | `CONFLICT` on the migration — `--apply` writes nothing until it is fixed |
| A file a migration would rewrite has uncommitted changes | `SKIP` on that file — `--apply` writes nothing; commit or stash it, then run again |
| A migration changed files during the plan, which runs it without writing | `CONFLICT` on the migration — it wrote on the plan's copy, your files are untouched; `--apply` writes nothing |

A file counts as changed when its content **or its mode** changes — a template that makes
`tools/hooks/pre-commit` executable brings an `UPDATE` even though the text is the same.
Where git does not read the executable bit from files (`core.fileMode=false`, the Windows
default), the report prints the `git add --chmod=+x …` line to stage the mode yourself.

A file is removed (`REMOVE`) only with evidence: the last update recorded it as the
template's, the template no longer has it, and nobody changed it here.

**A file your repository writes into is never one the template ships.** A lesson bank, a company's or a department's extension file, a register a skill fills — the template ships none of them under the update's paths, so no update overwrites one. When the template changes the shape of such a register, it ships a migration script that rebuilds your file and keeps every value in it, and the update runs it ([Migrations of your files](#migrations-of-your-files)); an update never replaces a register with an empty new one. A file of yours disappears only when the template drops a file it shipped itself — a change of standard, such as a skill file under a new name.

The evidence lives in `tools/template-update/synced.json`, written by every `--apply`: the
template commit and a fingerprint of each template file as it was left. **Commit it with
the update.** Before the first `--apply` there is no record, so only uncommitted changes
are protected — the report says so.

The same record says which foundation version the repository stands on, and other tools ask for it through one function, `foundation_version(root)` in `update.py`: the template commit and the date of the last `--apply`, or `None` when there is no readable record. An incident report to the vendor's support and the deployment's self-description name that version. Nothing else reads `synced.json` for it, so when the source of versions changes, only this function changes. The release's name — the `wydanie-*` tag on the commit taken — is recorded beside it as `release`, and `foundation_release(root)` returns it (or `None`): the heartbeat's signal that the foundation is behind the latest release matches it against the tags of the source.

## `.gitattributes` — lines, not the file

The tools rely on attributes. A shell script — `tools/py`, the hooks — checked out with
CRLF breaks at its shebang, and `core.autocrlf=true`, the Windows default, checks out every
text file that way unless an `eol=lf` line says otherwise. Those lines live in the root
`.gitattributes`, not under `tools/`, so a repository created before the template added
one would never get it. The update therefore brings the template's **lines**, not its file:

- every attribute line of the template's `.gitattributes` that yours lacks is appended at
  the end, together with the comment above it in the template;
- your lines are never changed, removed or reordered. Spacing and the order of attributes
  on a line are not a difference;
- a line of yours with the same pattern and other attributes wins. The template's line is
  not appended — a later line overrides an earlier one, so appending it would change your
  setting — and the pair is reported as `DIFFERS` for you to review;
- a second run appends nothing: a line already there is the evidence, so nothing about
  `.gitattributes` is kept in `synced.json`. A line the template drops stays in yours.

`--only` leaves the file alone unless `.gitattributes` is one of the paths given.

**Files already checked out with CRLF.** A new `eol=lf` line changes what git does from
then on, not the file on disk: a script checked out with CRLF stays CRLF, and stays broken.
`git add --renormalize` does not fix that — it rewrites what is staged, not what is checked
out. So the update rewrites the checkout itself, for the template's own files: a file the
template's attributes pin to LF and that is checked out here with CRLF is an `UPDATE`
(*line endings CRLF → LF*) even when its text is the same, under the same protections as
any other update. Where the committed copy had CRLF too, git then shows the file as
changed — commit it with the update; that commit is the renormalisation.

Two cases the update leaves to you:

- **another clone of your repository** keeps the files it has already checked out when it
  pulls the new lines — run the update there too, and its plan rewrites them;
- **your own files** that the new lines cover are never written. Re-write one from git:
  `git add --renormalize -- <file> && rm -- <file> && git checkout -- <file>` (uncommitted
  changes in it end up staged, not lost).

## Taking only part of a release

```bash
tools/py tools/template-update/update.py --only tools/tasks .claude/commands/today.md --apply
```

`--only` limits both the plan and the write to the given files or directories.

## A repository that does not have this tool yet

Run the script from a clone of the template, against your repository:

```bash
git clone https://github.com/200iqlabs/agentic-system ../kb-template
../kb-template/tools/py ../kb-template/tools/template-update/update.py --target .
../kb-template/tools/py ../kb-template/tools/template-update/update.py --target . --apply
```

The first update brings this tool along; from then on it is `/update-tools`.

## After an update

`--apply` first runs the migrations the plan listed ([above](#migrations-of-your-files)), then two steps, each with your repository's own script — the one the update has just written — and reports each as `done` or `FAILED` with the command to run again; a failed migration or step never undoes the update:

1. **The lesson bank of a foundation skill that arrived** — `lesson_bank.py init`, as the build of a client's repository does it; a foundation skill's bank lies in `lessons/` and appears with its first lesson. Banks already there are never written.
2. **The settings block** — `tools/settings/settings.py build`, when a file under `tools/settings/` changed: new hooks of the foundation reach your sessions only through it.

Commit the update with what the steps and the migrations wrote. Then the steps the report names for this station — shown with their commands and never run by the update, because each writes outside what git tracks or a file that is yours (gaps N2, N3 and L12 of the update tests); every other station takes the first two after it pulls:

- **Hook installer changed** — the report asks you to run `bash tools/hooks/install.sh`
  again. A change to a hook itself needs nothing: the installed hook runs
  `tools/hooks/pre-commit` from the working tree being committed. The first update that
  brings this installer asks too, and the re-run replaces the link or copy an older
  installer left in `.git/hooks`.
- **Skills changed** — run `bash tools/sync-skills.sh`: the harness sees skills through links (on Windows without developer mode, copies) the script keeps in `.claude/`, which git does not track.

The report closes on the commands that roll the update back ([below](#rolling-back-an-update)). The rest of what it hands back:
- **`KEEP` with keys you lack** — a new version of a tool may read a new setting. Compare
  the two versions and copy over the keys you want; the tool keeps working on its
  defaults until you do.
- **`DIFFERS` on `CLAUDE.md` or `AGENTS.md`** — the template's entry files changed. Read the difference and carry over what you want by hand; your files hold your own company's rules and imports.
- **`MERGE` or `LOCAL` on `rules.yaml` naming a rule only here** — move that rule to `company/rules.yaml`.
- **`APPEND` on `.gitattributes`** — commit it with the update. **`DIFFERS` on
  `.gitattributes`** — your line for that pattern was kept; decide whether the template's
  should replace it.
- Run `/lint` and the task generator (`tools/py tools/tasks/regen.py`) — both should report
  what they did before the update.

**An update written and not committed** is unfinished: the next plan opens with *Previous update not finished* — commit it or roll it back before taking another (gap L17). So does an update that stopped half-way through its write: its restore point says it never finished.

## Rolling back an update

```bash
tools/py tools/template-update/update.py --rollback            # what returns — writes nothing
tools/py tools/template-update/update.py --rollback --apply    # write it
```

Every file the last update changed goes back to what it was at the commit the update started from, in the working tree and the index, ready for one commit; a second plan of the update then shows what the first one showed (gap L18 of the update tests of 24.10.2026). Nothing is fetched, so it works with no access to the repository of releases.

- **The restore point.** Right before its first write `--apply` keeps, in this clone's git directory (`.git/template-update/restore-points.json` — never committed, so every clone has its own): the commit checked out and what was uncommitted then. Once the write and its steps are done, it adds every file the update changed, with the content the update left. Those files are the ones its plan wrote plus every one that became uncommitted. The plan is named outright because git can miss a file rewritten to the same length within the second git last read it. A rollback uses the point up.
- **An update an older script wrote** kept no restore point — the first update to a release that brings this script is one. Its start is found in the history of `synced.json`: not committed yet — the commit checked out; committed — the parent of the commit that first recorded the release. When that record goes back to the installation there is nothing before it, and the rollback stops.
- **What is the update's** comes from the most exact source there is:
  - **with a finished restore point**, only the files it names;
  - **without one** (an update an older script wrote), the update's files come from five sources:
    - the files its record (`synced.json`) took in or let go;
    - the files changed by the commits that carry that record;
    - while the update is not committed, a file under the foundation paths that is in no commit — untracked, or only staged by a commit the hook refused — written within five seconds of that run — the configuration a tool ships, which the update adds where it is missing and never records. Once the update is committed, the commit names that file and file times say nothing: a checkout sets them;
    - the few files an update writes outside the record (`synced.json`, `rules.yaml`, `.gitattributes`, `.foundation/`, `.claude/settings.json`);
    - a new lesson bank.
  - **for an update that stopped half-way**, which left neither, whatever changed since under the foundation paths and those few files.

  Each file of the update is `RESTORE` (back to its old content) or `DROP` (the update brought it). It is compared by content, and written anew, so git's cache of file times cannot hide one. Before the first write every one of them is checked as the update checks its own: a link or a junction on the way — which would carry the write or the removal outside the repository — stops the rollback with nothing written.
- **What is not:** any other file changed since — your work after the update, a tool of your own added under `tools/` — is `LEAVE`, left as it is. The events ledger and the session register are never rolled back, not even the consent given for the update. A file of the update that is no longer as the update left it, committed or not, is rolled back with that change, and the plan says so: *changed after the update too*. What the update left is known from its restore point, else from its record; a file in neither counts as changed when a commit after the one carrying the record touched it.
- **After it:** the report names the steps this station owes the files that changed — the hook installer and the skill links — as after an update. Commit the rollback as one commit with the system scope; when the update was never committed, there is nothing to commit.
- **One station rolls back**, the update station when one is named ([above](#one-station-writes-the-update)) — the rollback comes to the others with the team's changes.

A file the update overwrote while it had uncommitted changes cannot come back — the update never does that, it skips such a file. A migration that an older script ran and nobody committed is not told from your own work: its files are `LEAVE`, and the plan lists them.

## Options

| Option | Meaning |
|---|---|
| `--apply` | Write the plan. Without it nothing is written |
| `--rollback` | Show how the last update goes back; with `--apply`, write it ([above](#rolling-back-an-update)) |
| `--only PATH…` | Limit the run to these files or directories |
| `--source URL\|PATH` | Template repository (default: `source` in `config.yaml`) |
| `--ref REV` | Branch, tag or commit (default: `ref` in `config.yaml`, else `main`) |
| `--target DIR` | Repository to update (default: the one you are in) |

Exit `0` when the plan was shown or applied, `2` on a git, source or usage error, or when
a migration of your files cannot run — in which case nothing was written.
