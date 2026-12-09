# tools/onboarding — onboarding driven by gaps

The machinery under onboarding. Instead of a fixed form, a
script checks what is already in place and says what is missing, what the gap blocks and which step
removes it. A second person, or the same person on a new machine, runs only what is missing within
their reach. The state is computed from probes on every call, never kept in a table; the person's
state file holds only what no probe can see. The same mechanism carries a department's onboarding and
a skill's refusal to start without its data.

The tool lies in the repository's foundation, so the code holds no path of this repository:
whatever depends on the deployment comes from `config.yaml` and the check files.

## Files

| File | What it carries |
|---|---|
| `onboarding.py` | the one script: the commands below |
| `registry.py` | reading the configuration, the check files, the layout, the skills and the person; the shape check |
| `probes.py` | the probe kinds |
| `batch.py` | runs the probes' commands one after another in one process — a repository script in that process, any other command as its own (*Probe kinds*) |
| `measure.py` | `measure`: the window, the counts and the minutes of an onboarding, read from session transcripts — pure functions, no repository needed |
| `config.yaml` | the deployment's configuration: the task contract, the layout module, the people registry, the state folder, the skill sources, time limits, named commands, the placement tool (`placement`, for the `placement_home` probe), the command for a file in the old shape (`old_shape.migration`), and the `session` section of the session hook |
| `checks.yaml` | the foundation's checks — neutral towards any company, in English |
| `tests/test_onboarding.py` | tests on a throwaway repository with stand-in commands |
| `tests/test_measure.py` | tests of `measure` on synthetic transcripts |

## Layers

| Layer | Where | Language |
|---|---|---|
| foundation | `checks.yaml` beside the script (`foundation_checks` in the configuration overrides it) | English |
| company | `<company>/onboarding/*.yaml` — the company folder from the task contract's `company` key; without the key no file is looked for | the company's |
| department | `<department>/onboarding/*.yaml` — departments from the entity layout module the configuration names (`layout`), never from a list | the company's |
| extra | `--extra-checks FILE` (repeatable) — a draft tried before it is written into the repository | — |

One file per onboarding block, read in the order of file names (placement rules: "onboarding
działu"); a file outside that pattern — a lone `onboarding.yaml` beside the folder — is not read. The
layer follows from the file and is never written in an entry. A department's checks carry its name
automatically: a check of a department is shown to a person only when the people registry lists that
department in their `departments` (`--all-departments` shows every department). An extra file takes the
department it stands for from `department:` at its top (a name or a folder), and is then shown the
same way.

A box's check (`step: box:<DEPARTMENT>`) belongs to the block its file is named after. Every line that sends the person to fix it — `gaps`, `next`, `report`, `require` and the refusal of the hook — names the box and the block beside its id (`[box <DEPARTMENT> · block <block>]`), so a skill without its data refuses naming the block to run; `--json` carries the block as `block` (for `onboarding:<block>` the step's block, for `setup` none).

## A check

```yaml
schema: onboarding-checks/1
description: "optional — one sentence on the file"
checks:
  - id: station-identity        # kebab-case, unique across all layers
    scope: station              # station | person | organization
    step: setup                 # who fixes it: setup | onboarding:<block> (kebab-case) | box:<DEPARTMENT>
    what: "..."                 # what is checked, one sentence
    effect: "..."               # what the gap blocks, one sentence for a person
    fix: "..."                  # the command or the step that removes it
    blocks: [sa-tasks]          # optional: skills that may not start while the gap stands; none = background
    informs: []                 # optional: skills that start, told of the open gap and how to settle it — see below
    slow: false                 # optional: a network or slow probe — run only with --full
    person_action: false        # optional: the fix is a person's act — a probe's `missing` is shown as `person`
    unblocked_by: []            # optional: marks of the person that let the blocked skills start anyway — see below
    probe: {kind: command, run: identity, ok: [0], missing: [1]}
```

`departments` is never written: it is set from the file a check lies in.

## Scopes

`station` — this machine (identity file, git hooks, links, settings); `person` — the person's entry
and ownership; `organization` — the repository as a whole. `next` walks the foundation's and the company's checks first and a department's box after them, as the skill's Step 5 says — so a box's check of the station or the person no longer comes before the company's blocks (the clean station's trial, 23.10.2026) — within each by scope in that order, then the layers in reading order (foundation, company, departments, extra), then the entries as written — the order of the entries is the order of the run.

## Probe kinds

A closed list; `check-config` refuses a kind or a field it does not know.

| `kind` | Fields | `present` when |
|---|---|---|
| `command` | `run` (a name from `commands` in the configuration) or `argv`; `ok` (default `[0]`), `person`, `missing` (default `[1]` unless 1 is given elsewhere); optionally `json` (key path) with one of `equals`/`empty`/`nonempty`; `stdout_empty: true` | the exit code is in `ok` and the optional condition holds; a code in `person` → `person`, in `missing` → `missing`, anything else, a timeout or a missing script → `unknown` |
| `file` | `path`, `min_bytes` | the file exists and has at least `min_bytes` |
| `glob` | `pattern`, `min` (default 1) | at least `min` matches |
| `record` | `pattern`, `where`, `min` | at least `min` files whose record meets every condition — a `.md` file's YAML header, a `.yaml`/`.yml` file's whole document; `where` keys are dotted, `name[]` steps into every element of a list (`"liczby[].proces": sales-day` — a baseline measure names its process by the id from the list of processes, not by a department's area); a scalar value is equality, a list value means one list at the key holds every element, or the single values a `[]` path reaches hold them together (`"umowy[].rodzaj": [nda, dpa]` — an entry of each kind) |
| `yaml_value` | `path`, `key` (dotted), one of `equals`, `not_equals`, `nonempty`, `absent`, `present`, `contains` | the condition holds; an unreadable or missing file → `unknown`. `not_equals` needs the key to be there; `nonempty` treats the unset marker as empty |
| `person_field` | `field`, one of `present` (the key is there, `[]` too), `nonempty` | the station's person's entry in the people registry meets it; the unset marker (`unset_marker`, here `unsettled`) counts as absent; no entry → `missing` ("no entry for …") |
| `git_identity` | — | the address git would sign the next commit with (`GIT_AUTHOR_EMAIL`, else `git config user.email`) is in the person's `git_identities` |
| `git_hooks` | `hooks` | every hook exists and is executable (a link to an existing file counts) in the folder git runs hooks from: `core.hooksPath` when set (absolute, or relative to the top of the working tree, `~` expanded), else `git rev-parse --git-path hooks/<hook>`. A lacking hook → `missing`, the reason naming the hooks that are not installed or not executable and, with `core.hooksPath`, that folder. On Windows git runs a hook file whatever its mode, so only existence counts there |
| `skill_links` | `dir` | every skill of the sources has an entry `dir/<name>`; the reason names how many lack one and the first five |
| `mcp_station` | `run`, `settings` (default `.claude/settings.local.json`) | the station plan command exits 0 and the two lists of its last line equal `enabledMcpjsonServers` and `disabledMcpjsonServers` of the settings file (as sets; no file or key = empty). A difference → `person` (writing the plan needs the person's consent); exit 2 → `missing` with the first line said; an unreadable line → `unknown`. Never runs `--write`, and reads only those two keys |
| `sqlite_fts5` | — | this Python's SQLite creates an FTS5 table in memory (the search tool is not called — every command of it builds an index) |
| `env_present` | `file`, `name` | the file has a line `NAME=…` (also `export NAME = "…"`) with a non-empty value; only that line is read and the value is never returned or printed; no file → `missing` |
| `company` | `file` | the task contract declares the company (through the layout module) and the company's folder holds `file`; no company declared → `missing`, not `unknown` — the company is required, so its absence is one gap of setup |
| `placement_home` | `home` (the `id` of a kind in the placement rule set), `min` (default 1), `where` (optional) | the kind's home holds at least `min` files of the working tree — the files `git ls-files` lists, tracked and new, listed once per call; with `where`, at least `min` of them whose record meets it, read and matched as `record` reads a file, an unreadable one named in the reason. The check names the kind, never a path: the rule set is the one home of where a block's content lies, so a moved home moves the check with it. Needs `placement` in the configuration (the placement tool); a kind with no paths (`read: outside`) or an id no row carries → `unknown`, and `check-config` reports the id |

Placeholders in a probe's text fields are expanded before it runs: `{root}`, `{company}` (no company
declared → `unknown`), `{department}` (the folder of the department whose file holds the check),
`{person}` (the station's person), `{people_registry}`, `{task_contract}`. An unknown name, or a
`{company}`/`{department}` that cannot have a value, is a `check-config` error.

Commands run with the interpreter running this tool, the script path taken from the root (`.py`; a
path with `/` runs as it is; a bare name is a program on `PATH`), without a shell, from the root, with
stdin closed and output captured, under `timeout_seconds` (hook: `hook_timeout_seconds`). The same argv
runs once per call however many checks use it, and the distinct ones run in turn in one process
(`batch.py`): a Python script of the repository inside it, with its own `sys.argv`, the root as its working
directory and everything it imported from the repository dropped before the next one; any other command as
a process of its own. One time limit covers them all, and a command it cuts short, with every one after it,
counts as run past its time. Until 6.12.2026 every command was a Python of its own, side by side — nine at a
session start on one station, 2.26 s of processor; in one process the same nine answers, compared one by
one, took 1.11 s. Where the batch cannot be started, the commands run side by side as before. The reason of a
`person` or `missing` command is the first item of a JSON report's `gaps`/`errors`, else the first line
of its error stream, else of its output.

## States and statuses

A probe answers `present`, `missing`, `person` (a person's act is needed: consent, a login, a decision)
or `unknown` (the probe did not run — with the reason).

| Probe | Person's state file | Status |
|---|---|---|
| `present` | anything | `done` |
| other | mark `skipped` | `skipped` |
| other | mark `declined` | `declined` |
| other | mark `dont_know` | `dont_know` |
| other | mark `deferred`, `until` in the future | `deferred` (on or after `until`: as if unmarked) |
| other | no mark, the check is the run's `current` | `in_progress` |
| other | no mark | `waiting`, with the probe's state beside it |

**What may go into `blocks`.** A check names a skill in `blocks` only when the skill cannot work without that data, or would lose a point that cannot be taken later — the baseline before a process's first run. Every other gap — the content of the company's blocks, the consents — stays in the background: the report and the session start say what is missing and propose how to settle it, and the skill starts (21.10: block only for missing fuel).

**`informs` — a gap the skill should hear of, never a reason to stop.** A check names a skill in `informs` when the skill works without the thing but the person should settle it — the agreements before an import of data about third parties. When the skill starts and the gap waits or is in progress, the hook tells the agent what is missing, why it matters and how to settle it, and to offer a task for it; the skill starts. A mark of the person (skipped, declined, "don't know", deferred) silences it: they heard it. A skill in both `blocks` and `informs` of one check is a `check-config` error, and so is a name that is no skill.

**Only `done` lets a blocked skill start.** Skipped, declined, "don't know" and deferred keep it
refused (a skill without its data refuses to start). The rule lives in one function,
`unblocks()`. The operator confirmed it on 14.10: a mark of the person silences the reminder at the start of a session, never the refusal — skipping means "not now", not "the skill may work without its data". A thing that is really not needed gets its exception as a field of its own check, never all marks at once: `unblocked_by` lists the marks (`skipped`, `declined`, `dont_know`, `deferred`) that let the skills this one check blocks start anyway. It is empty by default and no check of the foundation uses it; every use is a decision about that check (15.10).

## The person's state file

`<state_dir>/<person>/<run>.yaml` — `state/sa-onboarding/<person>/` here, the state organ's place for a
foundation process (`tools/state/README.md`). This tool only reads it; the onboarding skill writes it
through the organ (`tools/state/patch.py`). Read from the envelope:

```yaml
state:
  current: station-retention          # optional: the run's current check
  marks:
    station-retention: {mark: declined, at: 2026-10-13, reason: "..."}
    org-baseline: {mark: dont_know, at: 2026-10-13}
    person-meeting-tools: {mark: deferred, at: 2026-10-13, until: 2026-10-20}
```

With several live runs the newest by `updated` is read and a warning names it; no file means no
marks.

**A mark on a `station` check holds only on the station that wrote it.** The state file travels with git
to the person's other station, and a new machine has to go through its own gaps. Such a mark carries
`station: <name>`; it counts only where the current station has that name — `STATION_NAME`, else the
`station:` line of `CLAUDE.local.md` beside `person:`. A mark naming another station, or none, is ignored
(the status is as if unmarked) and `--json` says why in `mark_ignored`; on a station with no name every
mark on a station check is ignored. Marks on `person` and `organization` checks hold on every station.

```yaml
    station-retention: {mark: declined, at: 2026-10-13, station: macbook-ali, reason: "..."}
```

The person is `--person`, else the station's (`STATION_PERSON`, then the `person:` line of
`CLAUDE.local.md`, through the station-identity reader beside the layout module). A person's entry is
read from the people registry as YAML: the list `people`, keyed by `id`.

## Commands

Every command takes `--root`, `--config` (default `tools/onboarding/config.yaml` at the root, else the
one beside the script), `--person`, `--scope station|person|organization` (repeatable), `--full`,
`--all-departments`, `--extra-checks FILE` (repeatable), `--json` — before or after the command. `--full` does nothing for the session hook, which never runs slow probes. `gaps`, `status`, `next`, `report` and `require` take `--department DEPARTMENT` after the command: only that department's checks — one box, the way `/sa-onboarding <DEPARTMENT>` runs — whatever the person's departments; a name the layout does not know exits 2. `measure` takes none of these but `--config` and `--json` (and needs neither the configuration's checks nor a repository; see *Measuring an onboarding*). A role in the background reads onboarding through a narrow tool, never this script: when a role first needs it, the narrow tool comes in the same change (15.10).

| Command | What it does | Exit |
|---|---|---|
| `gaps` | runs the probes; lists every check not `present`, grouped by step (setup, onboarding:<block>, box:<DEPARTMENT>), each with its state, effect, fix and blocked skills | 0 none · 1 gaps · 2 configuration |
| `status` | every check's status, then totals by step and by scope | 0 · 2 configuration |
| `next` | the run's current check if it is still open, else the first `waiting` one | 0 one · 1 nothing left · 2 configuration |
| `report` | **may switch on** (skills in some `blocks` whose blocking checks are all `done`; a blocking check left out by `--scope`, the departments or `--full` is named beside it), **blocked** (skill → every open blocking check), **background** (checks without `blocks` not done), then how many of the repository's skills no `blocks` names | 0 nothing blocked · 1 blocked · 2 configuration |
| `require SKILL` | may the skill start: one line per open blocking check. Every check naming the skill counts, whatever the person's departments — a person starting a department's skill needs what it needs. With `--department` only that box's blocking checks count, as in `gaps --department`: the answer is whether the box still holds the skill back, and the blocking checks of the foundation, the company and other boxes are not evaluated but named in one line, so "may start" is not taken for the whole answer (that is `require SKILL` without the option) | 0 may · 1 may not · 2 configuration |
| `hook` | a harness hook (event JSON on stdin): when the event starts a skill — the Skill tool, a prompt opening with `/<skill>`, the Read tool on a `SKILL.md` — and the skill is blocked, prints `hookSpecificOutput.additionalContext` with the refusal, in the shape `lesson_bank.py hook` uses, and when a check informs it of an open gap, the information (after the refusal, if both); otherwise nothing. It runs at every start of a skill, so it does the least it can: it first asks whether any check file names the skill in `blocks` or `informs`, reading the files with the C loader and wider than the layers — every folder under a department root of the contract, marker or not — without the layout module, the repository's skills or the people (`may_block` in `registry.py`); a "no" ends it there, without a probe. A skill some check names runs only the probes of the checks that block or inform it — slow ones left out, each command once, under the hook's time limit — and reads the repository's skills only for a `skill_links` probe among them. The hook never exits other than 0 In a session in the cloud (`CLAUDE_CODE_REMOTE=true`) a station check does not refuse: a routine on a fresh clone is no station going through onboarding, while checks of a person or of the organisation still refuse. | 0 |
| `session` | a harness hook for `SessionStart` and `UserPromptSubmit` (event JSON on stdin): counts the gaps as `gaps` does without `--full` — the station's person and their departments — and gives the agent, as `hookSpecificOutput.additionalContext` with the event's `hookEventName`, the block, the skip line, the suggestion or the one-line reminder (section *The session hook*); otherwise nothing. Slow probes are skipped, commands get the hook's time limit, and the hook never exits other than 0 | 0 |
| `skip-session [--session ID] [--reason TEXT]` | the person explicitly skips setup for this session: the session id goes to the station's skip file, the person's decision to the events ledger through the command the configuration names (none named — no entry). The id defaults to `$CLAUDE_CODE_SESSION_ID`; the reason is one short line in the agent's words, never a quote (whitespace collapsed, clipped to 150 characters). A session already skipped writes nothing | 0 written · 1 the skip written, the ledger entry failed · 2 configuration, no session id, or the skip file cannot be written |
| `check-config` | the configuration's shape, every check file's shape (closed lists of fields, scopes, steps, kinds and their fields), ids unique across layers, skills in `blocks` and `informs` that exist (sources from `skill_sources`; a skill's name is its `SKILL.md` `name`, else its folder), `box:` steps naming a department, named commands that exist, scripts that exist, placeholders that resolve, and the `session` section's shape — a skill the section names that the repository does not have is a warning, since the skill may be under construction | 0 fine · 1 errors |
| `measure --transcript PATH [--transcript PATH …] \| --repo PATH [--idle-gap MINUTES]` | counts the questions and the minutes of the onboarding window in Claude Code session transcripts, per transcript and in total (section *Measuring an onboarding*). `--transcript` is repeatable, `--repo` takes every transcript of that checkout, the two exclude each other. Prints session ids, counts, timestamps and minutes — no conversation content. It runs no probe, reads no people registry and no check file, and works from any folder | 0 a window found · 1 no transcript has one · 2 bad arguments, an unreadable transcript or no such projects directory |

`--json` prints one object: `checks` — a list of `{id, layer, scope, step, block, state, status, reason,
effect, fix, blocks, mark, mark_ignored}` — plus `person`, `person_source`, `department`, `run_file`, `not_run`, `hidden`,
`warnings` and the command's own fields (`gaps`: `steps`; `status`: `summary`; `next`: `next`;
`report`: `may`, `blocked`, `background`, `unlisted_skills`, `unlisted_skill_names`; `require`:
`skill`, `may_start`, `blocking`, `left_out` — the blocking checks `--department` left out). `skip-session --json` prints its own object instead: `session`, `skip_file`, `written`, `entry` (or `skipped_at` for a session skipped before) and `ledger` — `{written, failed, said}`; `session` prints only the hook's JSON.

## Measuring an onboarding

How many questions and how many minutes does onboarding take a person is answered by `measure`, from the transcripts Claude Code keeps for every session, not by a model counting from memory. The code is `measure.py`; it reads the transcripts only and keeps no state.

```bash
tools/py tools/onboarding/onboarding.py measure --transcript PATH [--transcript PATH ...] [--idle-gap MINUTES] [--json]
tools/py tools/onboarding/onboarding.py measure --repo PATH [--idle-gap MINUTES] [--json]
```

`--repo PATH` measures every `*.jsonl` of the checkout at PATH in the Claude Code projects directory (`<config>/projects/<path with every character but letters, digits and hyphens replaced by hyphens>/`, `CLAUDE_CONFIG_DIR` honoured — the rule of `tools/sessions/transcripts.py`, which `measure` loads when it lies beside this tool and copies when it does not). The files of subagents lie in folders below and are not taken. A checkout with no such directory, or with no transcripts, exits 2.

**The window.** It opens at the first main-thread record that starts onboarding: a slash command of the onboarding skill, of the setup skill or of a setup alias, or a `Skill` tool call of the agent naming one of them (a plugin prefix such as `plugin:` is ignored, a leading slash is optional). The names are the `session` section's `onboarding_skill`, `setup_skill` and `setup_aliases` in `config.yaml` — only those three keys are read, with the fallback `sa-onboarding`, `sa-onboarding-setup`, `setup` when the section is missing. It closes at the latest timestamp of the transcript. A transcript with no such record has no window: it is listed as `no onboarding start` and left out of the totals. Every record of a subagent (`isSidechain`) is ignored, whatever it holds.

**The counts**, inside the window, main thread only:

| Number | What it is |
|---|---|
| `choice_rounds` | the `AskUserQuestion` calls of the agent |
| `choice_questions` | the questions in those calls, summed (a call carries one to four) |
| `typed_replies` | the messages the person typed after the start (the start itself excluded) |
| `questions` | `choice_questions` + `typed_replies` |
| `wall_minutes` | the end of the window minus its start |
| `active_minutes` | the gaps between consecutive timestamps of the window, each clipped to the idle gap |
| `person_minutes` | the gaps that end at a person's input — a typed reply, or the answer to an `AskUserQuestion` — clipped the same way |
| `agent_minutes` | `active_minutes` − `person_minutes` |

The idle gap is `--idle-gap`, else `idle_gap_minutes` of `tools/sessions/config.yaml` (the figure the session register uses for its own active time), else 10; the output says which value was used. A pause longer than the gap counts as the gap, so a person who thinks for twenty minutes costs `idle_gap_minutes`, not twenty — `wall_minutes` is the number to read for the real duration. Minutes are computed at full precision and rounded to one decimal only in the output. The totals sum the transcripts that have a window (wall minutes summed too, not the span between them) and show the earliest start and the latest end.

**What counts as a typed message.** The rule: a user record that is not injected by the harness (`isMeta`), not a tool's result, not a compaction summary, not from a program (`turnOrigin` `sdk`, `peer`, `scheduled`, `task_notification`, `system`), with a non-empty text that does not start with `<` (command wrappers, `<local-command-stdout>`, `<system-reminder>`, `<task-notification>`) and is not an interruption marker.

**The limits — read the numbers with them.**

- Every typed message in the window counts as one answer. A message carrying several answers counts once, and a message the person wrote unprompted counts too. `typed_replies` is a proxy for the questions the agent asked in plain text; it is not a count of those questions, and `questions` is a count of the person's answers, not of the agent's sentences ending with a question mark.
- A message queued while the agent was working is counted when it is delivered as a message; the queue records themselves are not.
- The window closes at the end of the transcript, so work done in the same session after onboarding ended is included. Cut the transcript at the point onboarding ended, or say so when quoting the numbers.
- The window opens at the start record, so what the person typed to ask for onboarding before the agent started the skill is not in it.
- One onboarding spread over several sessions is measured by passing all of them (`--transcript` repeated, or `--repo`): the totals add them up. A forked session copies its parent's history, so passing both counts the shared part twice — pass only one of them.
- Timestamps that go back in the file (the agent's streamed records differ by under a second) add no time.

**No conversation content.** The output carries session ids (the file names), counts, ISO timestamps in UTC and minutes — nothing a person or the agent wrote. A test plants a unique string in a typed message, in a question and in a tool result and checks that none reaches the output. Exit codes: 0 when at least one transcript has a window, 1 when none has (one line says so), 2 for bad arguments, an unreadable transcript or a missing projects directory. `--json` prints `{"idle_gap_minutes", "idle_gap_source", "transcripts": [{"session", "window": null | {"start", "end"}, <the counts>}], "total": {…}}`; a transcript without a window carries `null` in every count.

## The session hook

On every start of a session the foundation and the box say themselves what is missing, and a gap in setup holds up other work until the person explicitly skips it. Without it a station with no setup runs the system on an empty base and nobody reminds the person of onboarding.

| State | `SessionStart` (startup, resume, clear, compact) | `UserPromptSubmit` |
|---|---|---|
| a setup gap, the session not skipped | the block: the setup gaps — check, what is checked, what it breaks — at most `max_lines` of them and "and N more", the setup skill to offer, no other work, and the `skip-session` command with this session's id | one line of reminder — none when the prompt itself opens setup (`/<setup_skill>` or one of `setup_aliases`) |
| a setup gap, the session skipped | one line: setup skipped in this session on the person's word, N gaps | nothing |
| setup complete, gaps in blocks or boxes | the suggestion: one line per block and per box with its count, the onboarding skill to offer (with the department for a box), and the work goes on | nothing |
| nothing missing | nothing | nothing |

A gap is a check in status `waiting` or `in_progress`: the `setup` step of any layer goes to the block, `onboarding:<block>` and `box:<DEPARTMENT>` to the suggestion. Checks the person marked — skipped, declined, "don't know", deferred to a future date — are left out and counted in one line, and a department's checks are shown only to a person whose `departments` lists it, exactly as in `gaps`.

The hook says nothing, without counting, for an event carrying `agent_type` (a subagent or a role, a run started by a trigger too), with `CLAUDE_CODE_REMOTE=true` (a session in the cloud — a routine on a fresh clone, nobody there goes through onboarding), for an event of another kind, and when the configuration or its `session` section cannot be used or is absent. It says nothing after counting when anything ran past `hook_timeout_seconds` — an incomplete count would report a slow probe as a gap — and on any exception. The exit code is always 0.

The prompt's reminder reads the count the session start left in the cache file while it is younger than `cache_minutes`; older or absent, only the setup checks run again and the cache gets the new count. So a station with setup complete pays the probes once per session start, and a prompt costs reading two small files.

A skip holds to the end of the session, compaction and resume included, because the id does not change; the next session blocks again. A lasting deferral ("remind me in a week", "we do not do this") is not a skip: the onboarding skill writes it as a mark in the person's state file. The agent knows the session's id from the block itself, which names it in the command.

**The station's memory of the probes' answers (6.12.2026).** The session hook ran every probe at every start: 4.98 s of processor and 10.9 s of the clock on one station, past the hook's 10 s budget (17 starts cut off between 22.11 and 6.12), and the desktop app opens every conversation in a fresh worktree, so the cache above — one per checkout — never helped a start. The hooks (`session` and `hook`, not the commands a person runs) now keep each probe's answer for `station_cache_minutes` in one file for the whole station, `onboarding-probe-results.json` beside every checkout's state folder (`station_base` of `tools/state/patch.py`; `AGENT_STATE_DIR` moves it, as the tests do), under a fingerprint of what the answers rest on: the configuration, every check file, the code of the probes, the people registry, the task contract, `.claude/settings.json` and every file a check's probe names (`path`), all by content, so every worktree of one commit shares the answers; and by date and size the station's files no commit carries — `CLAUDE.local.md`, `.env` and `.claude/settings.local.json` of the checkout and of the main checkout, `~/.claude.json`, `~/.claude/settings.json`, `~/.claude/skills`, `~/.gitconfig`, and the main checkout's `.git/config` and `.git/hooks`. A change to any of them is seen at the next hook; anything else a probe looks at — a glob, a placement home, a command's world — when the minutes run out. The person's marks are read fresh at every call, so a mark counts at once. An answer from a run in which anything went past its time is not kept. Measured on one station: a start answered from the memory 0.56 s of processor and 2.3 s of the clock, the same text as the full run; a start that runs the probes (the first after a change) 3.4 s.

The two station files are one JSON object each — `{"version": 1, "sessions": {<session id>: {...}}}` — written under a lock file beside them (`<file>.lock`, created exclusively, taken over after 30 s) and replaced whole, because every session of the checkout writes them. Skips older than 30 days and cache entries older than one day go on the next write. They are facts of this checkout, so they lie where git ignores them — here under `logs/onboarding/` (`.gitignore` → `logs/`).

### The `session` section of the configuration

| Key | Default | What it sets |
|---|---|---|
| `setup_skill` | `sa-onboarding-setup` | the skill the block offers; a prompt opening it silences the reminder |
| `setup_aliases` | `[]` | old entries of setup that silence the reminder too — here `setup` |
| `onboarding_skill` | `sa-onboarding` | the skill the suggestion offers, with the department's name for a box |
| `skip_file` | required | the station's skip file, from the root, where git ignores it |
| `cache_file` | required | the station's cache of the session start's count, likewise |
| `cache_minutes` | `10` | how long the reminder trusts the cache; `0` — it always counts |
| `station_cache_minutes` | `60` | how long the hooks trust the station's memory of a probe's answer; `0` — no memory, every hook runs its probes |
| `max_lines` | `8` | how many setup gaps the block lists, and blocks and boxes the suggestion lists, before "and N more" |
| `ledger` | none | `command` — an argv, started like a probe's command, that takes one entry as YAML on its input; `entry` — the entry, whose text values may name `{session}`, `{person}`, `{station}`, `{reason}` and `{gaps}` (the setup gaps at the skip; the unset marker when a value is unknown). No `ledger`, no entry. Here: `tools/events/append.py` and a `decyzja` — a person's refusal of an act, here of setup now — with `encja: "."` and `przez: "{person}"` |
| `messages` | English | the texts, each optional: `block`, `reminder`, `skipped`, `suggest`, and their parts `item_setup`, `item_block`, `item_box`, `more`, `marked`. Every text may name `{setup_skill}`, `{onboarding_skill}`, `{session}` and `{script}` (this script's path from the root); `block` and `suggest` add `{items}` and `{count}`; `reminder`, `skipped`, `more` and `marked` add `{count}`; `item_setup` adds `{id}`, `{what}`, `{effect}`, `{fix}`, `{state}`; `item_block` and `item_box` add `{name}` and `{count}`. Here in Polish |

The skill names live here and not in the code, so building and renaming the onboarding skills never breaks the hook: a rename is one line. `check-config` refuses an unknown key or message, a value of the wrong shape, an unknown placeholder and a ledger script that does not exist.

## What is prepared and what is wired

Wired, both from the generated settings block (`tools/settings/system.json`); a change of hooks reaches the sessions started after the block is built.

- The session hook. `session` runs on `SessionStart` through the deadline guard `tools/hooks/deadline.py` (budget 10 s, the hook's `timeout` 13 s; past it the guard says what did not arrive) and on `UserPromptSubmit` as a plain command. The budget was 5 s until 16.11.2026: on a Windows station the hook took 7–8 s and was nearly always cut, so only the guard's line reached the session.
- The refusal hook. `hook` runs on the events the lesson hook and the extensions hook run on: `PostToolUse` on the Skill tool, `PostToolUse` on the Read tool — behind a filter in the shell, so Python starts only when the event names a `SKILL.md` — and `UserPromptSubmit` behind the filter of the extensions hook, so only a prompt that may open with `/` starts it. The rule that only `done` unblocks is settled.

No company or department check file exists in this repository yet. The skeleton a new department is made from carries its basic blocks (`tools/box-skeleton/skeleton/onboarding/`); their checks block nothing until a skill of the department names them in `blocks`, in the change that builds the skill.

## Tests

```bash
tools/py -m unittest discover -s tools/onboarding/tests -v
```

They build a repository in a temporary folder, run git with no global or system configuration, and use
stand-in commands; nothing touches the network or a tool of the station. One test reads the shipped
`checks.yaml` and `config.yaml` against this repository with `check-config`, which only reads. `tests/test_measure.py` builds synthetic JSONL transcripts in a temporary folder and a fake `CLAUDE_CONFIG_DIR`; it touches no real transcript. The session hook's tests keep their station files in the throwaway repository and give `skip-session` a stand-in ledger writer that keeps the entry it is given, so no entry reaches the real ledger.
