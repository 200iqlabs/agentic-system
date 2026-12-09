# tools/state — state as a patch

A state file says what is true now about one run of a process, not what happened. The model never rewrites it: it emits a patch, and `patch.py` accepts it — check the patch's shape, check it against the process's schema, merge, check the merged state, and only then write. A patch that breaks the schema is rejected and the file stays exactly as it was. No model in the path.

Merge semantics are JSON Merge Patch (RFC 7396): a mapping merges into a mapping, a value replaces a value, and `null` deletes. Lists are replaced whole; anything patched item by item is a mapping keyed by a stable id.

## Files in this folder

| File | What it does |
|---|---|
| `patch.py` | the organ: show, list, patch, close and check runs, and the station directory (`state_dir()`) other tools ask for |
| `tests/` | its tests: `tools/py -m unittest discover -s tools/state/tests` |

## Where things live

| What | Where |
|---|---|
| schema | `<skill folder>/state.schema.yaml`, beside the skill whose process it is — this script knows no field of any process |
| state of a run | `<owner>/state/<process>/<person>/<run>.yaml` in the repository: `<owner>` is the department whose `skills/` holds the process, else the repository root. One file per run; a closed run leaves the folder (git keeps it). The pre-commit hook stages the file with the commit of the conversation that wrote it |
| station directory | `~/.local/state/agentic-state/<checkout>-<hash>/`, outside the repository, one per checkout (`state_dir()`; `$AGENT_STATE_DIR` overrides it): what belongs to the station, never to a process |

## Who uses it

- **Onboarding** (`skills/sa-onboarding/`) keeps each person's run of onboarding here, so it can resume where it stopped: `tools/py tools/state/patch.py sa-onboarding --show`.
- **Taking in raw material** (`tools/inbox/`) keeps its store of original files in the station directory.
- **The commit hooks** (`tools/hooks/`) keep a short journal there that stops two commits in one working copy from swapping their messages.

Plans of night work (`state/sa-night-work/<person>/night-<date>.md`) lie in the same `state/` folder, but they are Markdown files the skill writes and `skills/sa-night-work/scripts/check_night_plan.py` checks — not patch-managed runs.

## A state file another conversation wrote

The pre-commit hook stages a run's file with the commit of the conversation that runs it. A file another conversation changed is left out of your commit: the hook cannot tell whether the other conversation has ended. It names such files in its message; when one should go now, name its path in the commit.

## Commands

```bash
tools/py tools/state/patch.py <process> --show          # the live run(s): what a new conversation reads first
tools/py tools/state/patch.py <process> --list          # live runs
tools/py tools/state/patch.py <process> --patch <file>  # apply a YAML patch ({state: …}) to the only live run; stdin by default
tools/py tools/state/patch.py <process> --run <run> --close   # the run is over
tools/py tools/state/patch.py <process> --where         # the folder of this person's runs
```

`--person` names whose run (default: this station's identity from `CLAUDE.local.md`), `--reset` starts a new run from an empty state, `--check` validates a run's file as it is.
