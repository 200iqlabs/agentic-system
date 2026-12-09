---
description: The two procedures of the close ritual that run only where a deployment declares them — the calendar of the tasks' reminders (Step 4a) and the check of the git hook starters with the manual close pass (Step 4) — moved out of SKILL.md for its length; open it when the step sends you here
updated: 2026-12-05
review: when the reminders tool's interface (tools/tasks/SPEC.md → Instance tools), the close pass or the hook installer changes
---
# Steps a deployment switches on — the full procedures

[`SKILL.md`](SKILL.md) keeps one sentence per step and sends you here. Every value named below comes from the settings the skill read first (`extensions.py settings sa-close-session`) or from the task contract (`tools/tasks/schema.yaml`, key `instance_tools`); nothing here is guessed from prose.

## Hook starters

The close pass runs from the post-commit hook. Where the hook will not run, the archiving, the successors and the relinking of this ritual would silently not happen, so Step 4 checks first.

1. **Is the pass switched on?** `enabled: false` in the close pass's settings (`tools/tasks/close.yaml`) — the pass is off by the deployment's choice. Nothing to propose; go to point 3.
2. **Are the starters in place?**
   ```bash
   tools/py tools/hooks/starters.py check --installer <hook_installer> --hooks <hook_names>
   ```
   - exit 0 — every starter is there and runs its own hook file: the pass runs after every commit; this procedure ends here.
   - exit 1 — a starter is missing, foreign (another tool wrote it), or runs a file other than its own hook: put the lines and the installer's command (`bash <hook_installer>`) in the summary for the person. **Never run the installer** — writing the hooks folder is a gate of its own (`instalacja-hakow-gita`): git does not track it, and from then on every commit of the checkout runs the repository's code. When the missing or foreign one is `post-commit`, go to point 3.
   - the line says `core.hooksPath` is set — another tool leads the hooks: ask the person whether that tool's `post-commit` runs the close pass; if it does not, it counts as a missing starter (point 3).
3. **Run the pass yourself**, for the scope's entities, after the commits of Step 3 and again after the commits of Step 8:
   ```bash
   tools/py tools/tasks/close.py entity <entity path> [<entity path>…]
   ```
   Its lines go where the hook's would: after Step 3 into the summary, after Step 8 into your final message to the person, because the summary was written before those commits. An `ERROR` line is shown as printed.

## Calendar

Runs only with `instance_tools.reminders` in the task contract; without it the step is skipped and not mentioned. The tool belongs to the deployment; its interface is fixed by the foundation (`tools/tasks/SPEC.md` → *Instance tools*). An event belongs to a task when its title ends with the marker `[<id>]`.

1. **The changed tasks.** `tools/py <reminders tool> --changed --since <the last close> --entity <entity>…` for the scope's entities. Each task in the output is reconciled by the `sa-tasks` skill's procedure (*Reminders*, [`reminders.md`](../sa-tasks/reminders.md)): read its events with the calendar connector, match by the start minute, create, update or remove.
2. **The archived tasks.** `tools/py <reminders tool> --archived --since <the last close> --entity <entity>…`. Every event of a task on this list that is no longer live is removed **without asking**: the person closed the task, and its reminders went with it. Removing any other event — of a task outside the scope, or one archived before the last close — is a question to the person, one per event, with its title and time.
3. **Anomalies are questions, never fixes.** An event without a marker where a new one should stand, a marked event at a minute the task never had, two events for one minute: put each to the person and change nothing until they answer.
4. **Exit 1 from the tool** — show its `errors` to the person; reconcile only the tasks the output gives without an error.
5. **No calendar connector in this session** — change nothing; give the person the tool's command and the list of actions it implies (create, update, remove, with title and time each), so they can carry them out where they have the calendar.

Put in the summary what changed in the calendar and what waits for the person's answer. A change the person accepted for a task covers its calendar consequences; no separate consent is asked for them.

## Edge cases

The cases of the steps above and of the settings, listed in the same shape as [`SKILL.md`](SKILL.md) → *Edge cases*; a case on neither list is unresolved — stop and ask.

- *A department sets a value and the scope is not in it.* The value stays under `unapplied` and does not apply (*Read first*).
- *The settings script exits 1.* Stop and show its lines; never take a default in place of a value that did not validate (*Read first*).
- *The session material tool exits 1, or does not start (exit 2).* Its errors go to the person and no state is proposed without evidence; with exit 2 the headers are read as usual (Step 3).
- *`new_tasks: propose`, and a matter with no evidence.* Named in the summary, not proposed (Step 3).
- *The close pass is switched off, or the post-commit starter is missing.* The skill runs the pass itself after the commits of Steps 3 and 8 and gives the installer's command; the report of the run after Step 8 goes into the final message (*Hook starters*).
- *`core.hooksPath` is set.* The starters check sends you to the hook report; a `post-commit` missing there counts as a missing starter (*Hook starters*).
- *A reminders tool, and no calendar connector in the session.* Nothing in the calendar changes; the person gets the command and the list of actions (*Calendar*).
- *An event without a marker where a new one should stand, or any removal outside the list of archived tasks.* A question to the person; nothing is created or removed until they answer (*Calendar*).
- *`sweep: ask`, and no file or message gives a new value.* The update option is not offered; the other three are (Step 6).
