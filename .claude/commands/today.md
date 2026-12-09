---
description: Show the task report for right now — overdue, due today, in play with no due date, external blockers, quiet entities
---

Task report from the registry. Argument (optional — an owner id from `tools/tasks/schema.yaml`, or `all`; defaults to the person this station names in `CLAUDE.local.md`, and to the schema's `default_owner` only where it names nobody — the core, *Task Registry* → *Report*): $ARGUMENTS

## Steps

1. Run the generator with the **Bash tool, not PowerShell** (PowerShell mangles UTF-8 and
   the status icons come back unreadable). The generator ships with this core; the schema
   belongs to the repository that consumes it, so **pass it explicitly**:

   ```bash
   tools/py <core>/tools/tasks/regen_today.py --schema <repo>/tools/tasks/schema.yaml
   ```

   `<core>` is `.` when this core *is* the repository, and `template` when the core is
   vendored into a working repository — the same split that governs the linter. Add
   `--owner "<argument>"` when an argument was given. Without one, the generator reads the station's identity file itself; if it stops because the station names an id the schema does not know, relay the error, which names the file — do not retry with `--owner` in its place.

   **Without `--schema` the generator falls back to the schema sitting next to the
   script** — the core's own example entity — whose owner ids and task directories are
   not the consuming repo's. A real owner id is then rejected outright
   (`--owner 'X' is not one of [...]`), and an id that happens to collide with an example
   one yields an empty report instead of an error. Do not omit the flag.

   **When the repository has a registry-checks script** — `<repo>/tools/tasks/checks.py`, the script that counts the checks of the task registry — add `--checks <repo>/tools/tasks/checks.py`. The report then lists, before the quiet entities, this person's findings of the registry checks — work that left the registry's sight with nothing saying so; which checks there are and what each finds is the script's header — and counts everybody else's in one line. The generator asks the script for that section and copies it. Without such a script, leave the option out.

   The script is **read-only towards the repo** — it prints the report and writes
   nothing. The `--write` flag additionally saves `tools/tasks/.state/_today.md` (gitignored,
   for diffing two runs), but you do not normally need it.

2. **Before showing the report**, check that the index is current:
   `tools/py <core>/tools/tasks/regen.py --schema <repo>/tools/tasks/schema.yaml`. A task
   created in this session but never regenerated will not appear in the report, and the
   user would be shown something untrue.

3. Show the report in full. Do not summarize sections and do not reorder them — the
   sections are ordered by urgency, and shortening them destroys the one thing the
   report contributes.

4. After the report, add **one sentence** of direction: what to pick up first and why
   (a due date, a hard external deadline from `status.md`, or a blocker standing in
   somebody else's way). Do not lay out a plan for the day — the user did not ask for one.

## What is filtered

Sections 1–3 (overdue, due today, in play) show the named person's tasks plus every
shared task. Sections 4–5 (external blockers, quiet entities) are **not filtered** — a
blocker sitting with a colleague is exactly what you want to see, and an entity that has
gone quiet belongs to nobody in particular.

## What this command does not do

- **It does not send the report to anyone.** The report is for whoever ran it; everyone
  else generates their own with `/today <owner>`. There is no delivery channel, because
  none is needed.
- **It does not change task state.** That is what the `sa-tasks` skill is for.
- **It does not commit.** The report is ephemeral and reads the working directory, not
  `origin`.
