#!/usr/bin/env python3
"""Reads the task registry through a filter, so nobody has to read the whole index.

    tools/py tools/tasks/index_query.py [--id ID ...] [--entity E] [--owner O]
                                        [--status todo|open|blocked|done|live|all] [--group G]
                                        [--executor NAME] [--undated] [--match TEXT]
                                        [--due-before DATE] [--limit N] [--count]
                                        [--json [--date YYYY-MM-DD]]
                                        [--root ROOT] [--schema SCHEMA]

One line per task: id | entity | state | owner | priority | start | due | title | path. The
default is every live task (`todo`, `open`, `blocked`); `done` lists the closed tasks that wait
for archiving. The filters combine (all must hold); `--match` is a case-insensitive part of the
title; `--undated` keeps the tasks with neither `start` nor `due`; `--executor` keeps the tasks
whose `executor` is NAME — the queue of a system the owners gave work to (the software factory),
read here instead of from the tasks/ folders. A task without the field never matches, and NAME must
be one of the contract's `executors`, so a misspelt name is refused instead of answering empty.

The tasks are read from their files (`regen.collect_tasks`), not from `_index.md`, so the answer
is never staler than the files and the index may lose any section without this breaking.

`--id` resolves identifiers: a live task gives its line, a task already archived gives
`<id> | archiwum | <path>` — the archive is searched here, in `_archive/` beside the entity's
tasks, and the `ID → path` table of the index does not hold it (it stays the live tasks' and
does not grow). An identifier nobody holds is named on standard error and the exit code is 1.

`--json` is the public read of the registry (D7): one JSON object with a `version` — the tasks the
filters keep, each with its state, owner, priority, entity, paths, its window on `--date` (default:
today) and its whole header, and the task files the header rules refused (`rejected`, one entry per
problem, whatever the filters). Its fields, the version rules and the exit codes are described in
tools/tasks/README.md. `--json` with `--count`, `--limit` or `--id` is a usage error, and so is
`--date` without `--json`.

Exit codes: 0 — printed (also an empty answer); 1 — an `--id` nobody holds; 2 — the contract or
an argument cannot be used (an `--executor` the contract does not list among them, a usage error),
with nothing on standard output. The text lines leave validation problems of the task files out
(`tools/py tools/tasks/regen.py --check` reports them); `--json` lists them under `rejected`.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from contextlib import redirect_stderr
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import regen  # noqa: E402
import regen_today  # noqa: E402  — the window of a task and its public shape live there

LIVE = ("todo", "open", "blocked")
# The version of the `--json` read: an added field keeps it, a field taken away or given another
# meaning raises it (tools/tasks/README.md); test_index_query.py pins the keys.
JSON_VERSION = 1
# Options that shape the text answer and have no meaning in the public read.
NOT_WITH_JSON = ("count", "limit", "id")


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--id", nargs="+", metavar="ID", help="resolve these identifiers (live or archived)")
    p.add_argument("--entity", help="the entity's folder name, e.g. EXAMPLE_DEPARTMENT (case-insensitive)")
    p.add_argument("--owner", help="the owner's key or label")
    p.add_argument("--status", default="live", help="todo | open | blocked | done | live (default) | all")
    p.add_argument("--group", help="the task group (the contract's `group_field`)")
    p.add_argument("--executor", metavar="NAME",
                   help="the system carrying the task out (one of the contract's `executors`)")
    p.add_argument("--undated", action="store_true", help="only tasks with neither start nor due")
    p.add_argument("--match", help="part of the title, case-insensitive")
    p.add_argument("--due-before", metavar="DATE", help="only tasks due before DATE (YYYY-MM-DD)")
    p.add_argument("--limit", type=int, default=None, help="print at most N lines (0: all)")
    p.add_argument("--count", action="store_true", help="print only the number of tasks")
    p.add_argument("--json", action="store_true",
                   help="the public read: one JSON object with a version (tools/tasks/README.md)")
    p.add_argument("--date", metavar="DATE",
                   help="with --json: the day the windows are counted on, YYYY-MM-DD (default: today)")
    p.add_argument("--root", default=None, help="repository root (default: git toplevel, else cwd)")
    p.add_argument("--schema", default=None, help="path to schema.yaml (default: the one beside regen.py)")
    args = p.parse_args(argv)
    try:
        wanted_statuses(args.status)
    except SystemExit as exc:          # a usage error like any other: code 2, nothing printed
        p.error(str(exc).removeprefix("index_query: "))
    if args.json:
        for name in NOT_WITH_JSON:
            given = getattr(args, name)
            if given is not None and given is not False:     # `--limit 0` is given too
                p.error(f"--json cannot be combined with --{name}")
    if args.date is not None:
        if not args.json:
            p.error("--date needs --json: it is the day the windows of the public read are counted on")
        try:
            args.date = date.fromisoformat(args.date)
        except ValueError:
            p.error(f"--date {args.date!r} is not a date (YYYY-MM-DD)")
    return args


def wanted_statuses(value: str) -> tuple[str, ...]:
    value = value.lower()
    if value == "live":
        return LIVE
    if value == "all":
        return LIVE + ("done",)
    if value in LIVE + ("done",):
        return (value,)
    raise SystemExit(f"index_query: unknown --status {value!r} (todo, open, blocked, done, live, all)")


def owner_matches(task: dict, wanted: str) -> bool:
    wanted = wanted.lower()
    owner = str(task["owner"])
    return wanted in (owner.lower(), str(regen.OWNER_LABEL.get(owner, owner)).lower())


def keep(task: dict, args: argparse.Namespace, statuses: tuple[str, ...]) -> bool:
    if task.get("status") not in statuses:
        return False
    if args.entity and str(task["entity"]).lower() != args.entity.lower():
        return False
    if args.owner and not owner_matches(task, args.owner):
        return False
    if args.group and str(task.get(regen.GROUP_FIELD) or "") != args.group:
        return False
    if args.executor and str(task.get("executor") or "") != args.executor:
        return False
    if args.undated and (task.get("start") or task.get("due")):
        return False
    if args.match and args.match.lower() not in str(task["title"]).lower():
        return False
    if args.due_before and not (task.get("due") and str(task["due"]) < args.due_before):
        return False
    return True


def line(task: dict) -> str:
    owner = str(task["owner"])
    return " | ".join([
        str(task["id"]), str(task["entity"]), regen.STATUS_ICON[task["status"]],
        str(regen.OWNER_LABEL.get(owner, owner)), str(task["priority"]),
        str(task.get("start") or "—"), str(task.get("due") or "—"),
        str(task["title"]), regen.rel(task["path"]),
    ])


def resolve(ids: list[str], tasks: list[dict]) -> tuple[list[str], list[str]]:
    """The lines for these identifiers and the identifiers nobody holds."""
    by_id = {str(t["id"]).upper(): t for t in tasks}
    archived = None
    lines, missing = [], []
    for raw in ids:
        wanted = raw.upper()
        if wanted in by_id:
            lines.append(line(by_id[wanted]))
            continue
        if archived is None:
            archived = {k.upper(): v for k, v in regen.scan_ids().items()}
        for path in archived.get(wanted, []):
            lines.append(f"{wanted} | archiwum | {regen.rel(path)}")
        if wanted not in archived:
            missing.append(raw)
    return lines, missing


def public_read(tasks: list[dict], rejected: list, args: argparse.Namespace,
                statuses: tuple[str, ...]) -> dict:
    """The `--json` object: the tasks the filters keep, in the order of the text answer, and every
    rejected file. Printed ASCII-escaped (json.dumps' default), so no console code page can break
    it on its way to the reader."""
    day = args.date or date.today()
    windows = regen_today.window_map(tasks, day)
    chosen = [t for t in sorted(tasks, key=regen.sort_key) if keep(t, args, statuses)]
    return {
        "version": JSON_VERSION,
        "date": day.isoformat(),
        "tasks": [regen_today.public_task(t, windows) for t in chosen],
        "rejected": regen_today.public_rejected(rejected),
    }


def main(argv=None) -> int:
    args = parse_args(argv)
    statuses = wanted_statuses(args.status)
    try:
        regen.configure(args.root, args.schema)
    except SystemExit as exc:
        print(f"index_query: {exc}", file=sys.stderr)
        return 2
    executors = list(regen.SCHEMA.get("executors") or [])
    if args.executor and args.executor not in executors:
        print(f"index_query: --executor {args.executor!r} is not one of {executors} "
              f"(the contract's `executors`)", file=sys.stderr)
        return 2
    rejected: list = []
    try:
        with redirect_stderr(io.StringIO()):
            tasks = regen.collect_tasks(rejected=rejected)
    except regen.task_header.ContractError as exc:
        # A field validator of the contract that will not load or failed: no answer rather
        # than one from a registry judged by half its rules.
        print(f"index_query: the task contract cannot be used — {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(public_read(tasks, rejected, args, statuses)))
        return 0

    missing: list[str] = []
    if args.id:
        lines, missing = resolve(args.id, tasks)
    else:
        chosen = [t for t in sorted(tasks, key=regen.sort_key) if keep(t, args, statuses)]
        lines = [line(t) for t in chosen]

    if args.count:
        print(len(lines))
    else:
        for text in lines[: args.limit or None]:
            print(text)
    for raw in missing:
        print(f"index_query: {raw} is not held by any task, live or archived", file=sys.stderr)
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
