---
description: Take new versions of the tools from the template this knowledge base was created from — plan first, write only after the user agrees
---

Take new versions of the tools from the template. Argument (optional — paths to limit the
update to, e.g. `tools/tasks`): $ARGUMENTS

## Steps

1. **Show the plan.** Run with the **Bash tool, not PowerShell** (PowerShell mangles the
   UTF-8 output):

   ```bash
   tools/py tools/template-update/update.py                     # whole release
   tools/py tools/template-update/update.py --only <paths>      # when an argument was given
   ```

   **The script is missing** (`tools/template-update/update.py` does not exist) — this
   repository predates the tool. Clone the template next to it and run the script from
   there with `--target .`, as in `tools/template-update/README.md` → *A repository that
   does not have this tool yet*. The first update brings the tool along.

2. **Explain the plan to the user in their language**, grouped, one line per file:
   what gets added, replaced and removed, and which lines are appended to `.gitattributes`
   (`APPEND`); which of the user's own files a migration of the release rewrites in a new
   shape, keeping every value (`MIGRATE` — name the file and what changes in it); what is
   left alone and why (`KEEP`, `SKIP`, `CONFLICT`, `LOCAL`, `DIFFERS`). An `UPDATE` marked *line endings CRLF → LF* has the same text — the file is
   checked out with CRLF, which breaks a script the template pins to LF. If the report
   lists *Template changes since the last update*, summarise them in a sentence or two —
   that is what the user is getting. **Ask whether to apply.** Do not run `--apply`
   without a yes. **The plan names another update station** (*Update station: … —
   this station is …*) — do not ask: `--apply` writes nothing here. Tell the user the
   update is written on that station and comes here with the team's changes; when that
   station is gone for good, `update_station` in `tools/template-update/deployment.yaml`
   changes first (`tools/template-update/README.md` → *One station writes the update*).

3. **Apply** with the same arguments plus `--apply`.

4. **Deal with what the report hands back**, one item at a time, asking before each
   change:
   - **The hook installer changed** — run `bash tools/hooks/install.sh`. If it refuses,
     show the user its message: it names a hook or a directory another tool owns.
   - **`tools/settings/foundation.json` changed** — the hooks the foundation runs at the
     moments of a session changed, and `.claude/settings.json` still holds the old ones
     (the linter reports the block as `stale`). Run
     `tools/py tools/settings/settings.py build`: it rewrites the generated block and
     leaves the user's own keys and hooks alone. If it refuses, show its message — the
     block was edited by hand, and the user decides what becomes of that edit.
   - **`git add --chmod=…` lines** — git here does not read the executable bit from files
     (Windows). Run the printed lines so the commit records the template's mode.
   - **`KEEP` with keys you lack** — show the template's version of those keys (read it
     from the template at the reported commit, e.g. a clone, not from memory) and propose
     adding them to the user's file. The values stay theirs.
   - **`DIFFERS` on `CLAUDE.md`** — show the sections that changed in the template and
     propose carrying each over. Never replace the file: it holds the user's own scope
     table and rules.
   - **`DIFFERS` on `.gitattributes`** — the user's line for that pattern was kept and the
     template's was not appended. Show both lines and ask whether theirs should change.
   - **`APPEND` on `.gitattributes`** — the file goes into the commit. Tell the user that
     other clones of the repository keep the files they have already checked out: the
     update should run there too after they pull.
   - **`SKIP` for uncommitted changes** — tell the user to commit or stash, then run the
     command again. **`CONFLICT`** — show both versions and let the user decide.
   - **A migration that cannot run** — a `CONFLICT` naming a migration, or a `SKIP` saying a
     migration would rewrite the file — stops `--apply` before anything is written. Show the
     user what it names (usually a file that holds both the old and the new shape, or one
     with uncommitted changes), fix it with them, and run the plan again. A migration
     `FAILED` after the write — run the command the report prints; the update stays.
   - **The first update that brings `tools/template-update/migrations/`** runs with the
     user's older update script, which does not know migrations yet: run the plan once more
     after committing — any `MIGRATE` lines it shows are applied by the new script.

5. **Check** — run `tools/py tools/context-lint/lint.py` and `tools/py tools/tasks/regen.py`.
   The first linter run after an update may report new errors of the check that a script is started
   by interpreter name (`interpreter-by-name`, check #25) in the user's own tools, in `tools/` or a
   department's `tools/`: they are not caused by the update — say so, and the fix is to start those scripts through `tools/py`.
   A new ERROR that was not there before the update is reported to the user, not
   silenced.

6. **Commit** the update, `tools/template-update/synced.json` included, with the system
   scope from the user's `CLAUDE.md` and a message naming what the new version brought.
   Ask before committing. The hook refuses again — show its message as it is; never commit
   with `--no-verify`. This command never moves the repository to Pro: that move has a script
   of its own (`FOUNDATION.md` → *About This Version — Basic*).

## What this command does not do

- **It never replaces anything in `company/`, `departments/` or `CLAUDE.md`.** Those hold the
  user's knowledge and rules; the template's version of the rules is only compared. A file
  there changes only when a migration of the release rewrites it in a new shape, every value
  kept — shown as `MIGRATE` in the plan before the user says yes.
- **Outside the tool paths it writes `.gitattributes` only by appending** the template's
  lines the file lacks — the user's own lines are never changed, removed or reordered — and
  the user's files only through the release's migrations.
- **It never overwrites the user's configuration.** Files on the `keep` list are added
  when missing and otherwise left alone.
- **It does not run by itself.** No hook and no schedule call it: the user decides when
  the tools change.
