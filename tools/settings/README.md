---
description: How the generated block of the harness settings file works — its sources, its marker, the build and the check, the probe that asks the harness itself, and what the harness was measured to accept. Open it before changing a hook that carries the system into a session, or when the linter reports the block.
updated: 2026-11-16
review: after every upgrade of the harness (run the probe), and when the marker or the set of keys a source may set changes
---

# tools/settings — the generated block of the harness settings file

`.claude/settings.json` has two owners. The hooks and the status line that carry the system into a session belong to whoever ships the tools they call, and must change when those tools change. Everything else in the file — permissions, plugins, hooks of your own — is the repository's. Without a boundary, an update either overwrites the second or never delivers the first.

The boundary is a **generated block**: written from sources, fenced by a marker, and checked for edits made by hand.

## What is where

| File | What it is | Whose |
|---|---|---|
| `foundation.json` | the foundation's source: what every repository made from the template runs at session start (the link graph's state, the rule store views, the onboarding state), when a skill starts or its `SKILL.md` is read and beside a prompt (the skill's lessons, the extension files, the onboarding hint), and when a settings file changes during a session (the settings guard, below); and, where the deployment switches it on, the licence reminder at a prompt a person types and at session start ([`../license-acceptance/`](../license-acceptance/README.md); a shell filter ends each hook without starting Python while the switch is off) | the template's — replaced by `/update-tools` |
| `config.yaml` | which sources make the block, in order, and which settings file it goes into | yours — on the `keep` list, never overwritten |
| `settings.py` | `build` writes the block, `check` reports it | the template's |
| `probe.py` | asks the harness itself whether it still runs the hooks of the file | the template's |
| `config_guard.py` | the settings guard: a change to the hooks of a settings file during a session takes effect from the next session | the template's |

A **source** is a JSON file holding a part of the settings in the harness's own shape: `hooks` (event → list of hook groups), `statusLine`, and an optional `description`. Nothing else: a source that sets another key is refused, because a key such as `permissions` decides what an agent may do, and that is never generated. `statusLine` is one value, so two sources setting it is an error the tool does not settle by order.

## The block and the marker

For every event the sources name, their hook groups come **first** in that event's list, in the order of the sources; `statusLine` is set as given. The marker is one top-level key, written just before the block:

```json
"AUTO": {
  "about": "Generated block — not edited by hand. …",
  "sources": ["tools/settings/foundation.json"],
  "groups": [{"event": "SessionStart", "count": 1}],
  "keys": ["statusLine"],
  "sha256": "…"
}
```

It says which files the block came from, how many groups of each event are the block's, which keys the block set, and the SHA-256 of all of that. JSON has no comments, so the marker cannot stand on a line before and a line after, the way `<!-- AUTO:START -->` does in Markdown; it counts instead. The count is what makes the rule for your own hooks simple: **a hook group of your own goes after the generated ones of its event; your own keys go anywhere.**

## Commands

```bash
tools/py tools/settings/settings.py build     # write the block; everything else stays as it is
tools/py tools/settings/settings.py check     # report the block; exit 1 when there is anything to report
tools/py tools/settings/probe.py              # does the harness run the hooks of the file as built?
```

`--config PATH` names another configuration, `--root PATH` another repository root (default: the git root). `build --dry-run` says what would be written; `build --stdout` prints the whole file instead of writing it — for a station where the agent may not write its own settings and a person pastes the result.

**`build`** reads the file, takes the old block out where the marker says it is, puts the new one in, and writes only when the result differs. An entry of the file equal to one the block is about to hold is the block already: it is adopted, never doubled — on the first build in a file that holds the hooks by hand, and when a hook of your own later moves into a source. It **refuses**, writes nothing and says what differs when:

- the block in the file was edited by hand — `--force` overwrites the block as the marker counts it, and lists every entry it took out that did not come from the sources (a hook of your own typed in front of the generated ones is among them: move it below first);
- the file sets `statusLine` itself and a source sets it too — whether the marker is there or not. To keep yours for good, list the key under `own_keys` in `config.yaml`: the block then leaves it to you, and an update of the source does not bring the question back. `--force` takes the source's.

A file that carries no marker — its first build, or a marker lost in a merge — gives the tool nothing to tell an older generated hook from one of yours: what is not equal to the new block is kept as yours, and `build` says how many groups that was. A settings file that is a link stays a link; what is written is the file it points to.

**`check`** prints one line in the linter's format (level, check, path, message — tab-separated) and is wired into the linter as an external check, so `/lint` reports it:

| Check | Means | What to do |
|---|---|---|
| `edited` | the block no longer matches the marker's checksum: a command changed, a generated group removed, a group of your own put before the generated ones | move the change into a source, or your hook below the generated groups; then `build` |
| `stale` | the sources changed since the block was written — after `/update-tools`, or an edit of a source — and the sessions still run the old block; or the marker names other sources than the configuration lists | `build` |
| `missing` | the sources declare a block and the file carries no marker | `build` |
| `rejected` | the settings file, the station's own `settings.local.json` beside it, or a source holds a shape the harness was measured to switch a whole file off on (the table below) — whoever typed it, inside the block or outside | reshape or remove what the finding names, then confirm with `probe.py` |

`rejected` is about the file, not about the block: it is reported even when the block is in order, because a note somebody typed into the settings file as `{"PreToolUse": …}` takes every hook of the file with it and the session shows nothing. The check knows the shapes that were measured, and no others — a new one is added with its row in the table below, when a probe shows it.

Exit codes of both: `0` done or clean, `1` refused or reported, `2` the tool could not run — a configuration, a source or a settings file it cannot read — with the reason on stderr and nothing written.

## Changing a hook

- **A hook the system needs on every station** — change the source, `build`, `check`, commit the source and the settings file together.
- **A hook of your own** — type it into `.claude/settings.json`, after the generated groups of its event, or under an event the block does not use. Nothing else to do.
- **Hooks a department or the company ships to every station** — a source of their own, listed in `config.yaml` below the foundation's.
- **Keeping a status line of your own** — `own_keys: [statusLine]` in `config.yaml`, then `build`. The foundation's hooks still arrive; its status line does not.
- **Running without the foundation's hooks** — remove its line from `sources` and `build`; an empty list takes the block and the marker out and leaves the rest.
- **A source of the deployment's own in place of the foundation's** — list it alone in `sources`, then `build`. Every hook it copies from `foundation.json` has to change when the foundation's does, so a note beside the source says which hooks are copies and what the deployment runs at which moment of a session.

## A change of hooks takes effect from the next session

**The harness reads its settings files again when one changes during a session, and a change to the hooks reaches the running session at once** — measured on Claude Code 2.1.285, 2026-10-06, on a stand-in API with no model: another process removed a hook group from the project's settings mid-session, and the next command that hook refused before ran; `disableAllHooks: true` written into the local settings did the same. So any process that rewrites a settings file — another session's `build`, a script, an agent with a write tool — could take a hook that guards the work away from a session already running.

The **settings guard** (`config_guard.py`) closes that for the hooks and nothing else. A `SessionStart` hook of the foundation's source notes what the hooks — `hooks` and `disableAllHooks` — of the project's shared and local settings and of the user's settings were; a `ConfigChange` hook compares the changed file with that note and refuses the change when its hooks differ (https://code.claude.com/docs/en/hooks → ConfigChange: exit 2 blocks the change from taking effect). The running session keeps the hooks it started with, and **the new hooks take effect from the next session** — after a `build`, start a new session to have them. Every other key passes and applies at once: a permission rule — also one the harness writes after "don't ask again", which this guard never sees as a change of hooks — the servers of `.mcp.json`, the model. Managed policy settings cannot be refused by any hook.

Measured with the same stand-in: a guarding hook group removed mid-session — refused, the hook still refused; `disableAllHooks` in the local settings — refused; an allow rule and `enabledMcpjsonServers` written mid-session — passed and worked in that session; a hook built into the settings mid-session — refused in that session and in force in the next. The hook's input names the source and the file, and nothing that tells a change by the session's own agent from a change by another process, so the guard holds both alike. A missing note (the guard wired in mid-session) lets the change through; a fault of the guard never stops a session's settings. Cost: one interpreter start at the session's start and one per change of a settings file.

## The probe

`probe.py` starts the harness as a stranger to the station — a throwaway configuration directory, a key that is not one, none of the variables a running session hands its children — so it runs no hook of yours, starts no connector, cannot reach a model and leaves nothing in your configuration directory. It first makes one control start with a minimal file that holds the probe hook alone: where that one does not run, the station can say nothing about any file, and the probe answers `cannot tell` instead of `rejected`. `--file PATH` tries any settings file; without it the probe tries what `build` would write now.

## What the harness accepts

A settings file the harness rejects is switched off whole and without a word — no hook of it runs, and the session looks like any other. So the marker's shape is measured, not assumed. Claude Code 2.1.285, macOS, 2026-09-30, by the method of `probe.py` (a probe hook at session start, the API address pointed at a closed port, no model called):

| File | The session-start hook ran |
|---|---|
| no marker | yes |
| an unknown top-level key holding strings, lists and numbers | yes |
| an unknown key inside a hook group, or inside a hook | yes — undocumented, and not relied on |
| a value of the wrong type (`"timeout": "five"`) | **no** |
| an object anywhere in the file — under an unknown key, at any depth — with the key `PreToolUse` and a value that is not a list (`{"PreToolUse": 1}`, `{"PreToolUse": "1"}`; an empty list `[]` passes) | **no** |
| the same with `PostToolUse`, `SessionStart`, `SessionEnd`, `Stop`, `PermissionDenied` or `PostToolUseFailure` | yes |
| event names as values (`[{"event": "PreToolUse", "count": 1}]`) | yes |

The first shape of the marker counted groups in a mapping keyed by event name; with a `PreToolUse` hook in the block it switched every hook of the file off. That is why the marker names events as values and never as keys, why a test holds it to that, and why the probe exists: **run `probe.py` after every upgrade of the harness**, and before relying on any new shape of the marker.

**A hand edit of the file's shape carries the same risk.** A command pasted into an existing hook group is safe. A new field, a new structure, or a note typed in as a key is unknown until the probe answers — `probe.py --file .claude/settings.json` before the commit — because `check` knows only the shapes in the table.

**What the table does not say.** It stands on one harness version, on macOS, in the mode without a window (`claude -p`), where a rejected file brings no message at all; whether an interactive session warns has not been tried. The probe watches only the session-start hook, so "switched off whole" means that hook disappeared, not that every event was observed. Why `PreToolUse` and no other event name — unknown; the harness's published types do not say, and its validation evidently does more than they describe. On Windows a file in the accepted shape runs its hooks, but no rejected shape has been tried there.

Other harnesses do not read this file; their hooks, where they have any, are not generated here.
