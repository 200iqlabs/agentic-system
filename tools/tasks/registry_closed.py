#!/usr/bin/env python3
"""registry_closed — a task file lying straight in the task registry once the registry takes no tasks.

A check of this repository, wired into the linter through `external_checks` in
`tools/context-lint/config.yaml` (the template's linter knows the registry only as a place where
tasks may live).

The task contract (`tools/tasks/schema.yaml`) says with `registry_takes_tasks: false` that the
registry (`registry_path`) takes no new tasks: every task has a home in an entity — a project, a
department, the company — and the foundation keeps none. This repository's registry folder
does not exist any more; the check stays as a guard, so a task written there out of habit,
or by a stale clone, is an error. Where a registry folder exists, the check leaves alone:

    <registry>/_index.md and other `_*` files   generated files
    <registry>/README.md                        the conventions of the registry
    <registry>/_archive/                        tasks with no entity, closed and archived; they
                                                still count when a number is given out

What it reports:

    a task file directly in <registry>/   ERROR  move it with `git mv` to the tasks/ of the
                                                 narrowest entity it belongs to
    otherwise                             nothing

A task file is what the core's header module says one is (`task_header.is_task_file`) — the same
test the generator and the linter use, so a generated file never counts. The check reads the
working tree, untracked files included: a task written a minute ago and not committed yet is the
one worth stopping before it is reserved or committed.

With the key absent or `true` the registry takes tasks as in the template, and the check prints
nothing.

Output follows the linter's text format (level, check, path, message, tab-separated) and exit
convention (0 clean, 1 with an ERROR, 2 when the check itself could not run).

Usage:
    tools/py tools/tasks/registry_closed.py [--root ROOT] [--schema tools/tasks/schema.yaml]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
# The core's task modules: beside this script once it lives in the core, else the template's.
CORE_TASKS = HERE if (HERE / "task_header.py").is_file() else REPO / "tools" / "tasks"
sys.path.insert(0, str(CORE_TASKS))
import task_header  # noqa: E402 — what counts as a task file

CHECK = "registry-task"
KEY = "registry_takes_tasks"
DEFAULT_SCHEMA = "tools/tasks/schema.yaml"


def takes_tasks(contract: dict) -> bool:
    """Whether the registry takes new tasks — the contract's `registry_takes_tasks`, true when absent."""
    return contract.get(KEY, True) is not False


def findings(root: Path, contract: dict) -> list[tuple[str, str, str]]:
    """(level, path, message) for every task file lying directly in a registry that takes no tasks."""
    if takes_tasks(contract):
        return []
    registry = str(contract.get("registry_path") or "").replace("\\", "/").strip("/")
    if not registry:
        return []
    folder = root / registry
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.iterdir()):
        if not path.is_file() or not task_header.is_task_file(path.name):
            continue
        rel = f"{registry}/{path.name}"
        out.append(("ERROR", rel,
                    f"zadanie leży wprost w rejestrze bez encji, a rejestr nie przyjmuje zadań "
                    f"(`{KEY}: false` w kontrakcie zadań) — przenieś je `git mv` do `tasks/` "
                    "najwęższej encji, do której należy: projektu, działu albo Firmy (`company/tasks/`); "
                    "numer zostaje ten sam"))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Report task files lying directly in a registry that takes no tasks.")
    ap.add_argument("--root", default=str(REPO), help="the repository root (default: this script's repository)")
    ap.add_argument("--schema", default=DEFAULT_SCHEMA, help="the task contract, relative to the root")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    schema = Path(args.schema)
    schema = schema if schema.is_absolute() else root / schema
    try:
        contract = yaml.safe_load(schema.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        print(f"cannot read the task contract {schema}: {exc}", file=sys.stderr)
        return 2
    if not isinstance(contract, dict):
        print(f"the task contract {schema} is not a mapping", file=sys.stderr)
        return 2
    found = findings(root, contract)
    for level, path, message in found:
        print(f"{level}\t{CHECK}\t{path}\t{message}")
    return 1 if any(level == "ERROR" for level, _, _ in found) else 0


if __name__ == "__main__":
    sys.exit(main())
