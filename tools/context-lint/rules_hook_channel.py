#!/usr/bin/env python3
"""rules_hook_channel — does each rules store still fit the session-start hook that carries it?

A check of this repository, wired into the linter through `external_checks` in
`tools/context-lint/config.yaml` (the template's linter cannot know about `tools/rules/`).

Claude Code gets the compact view of every store that binds in every session — the foundation
store at the root and the company store — from SessionStart hooks in `.claude/settings.json`,
one hook per store. Each runs `tools/rules/view.py ... --max-chars N`: past N the view stops at a
rule boundary and ends with a line counting the rules that did not fit. That line reaches the
agent and nobody else — the person who accepts the next rule never learns that the store has
outgrown its channel. This check is the signal for that person.

It reads each hook's command from `.claude/settings.json` — the one home of both the filters and
the limit N — and runs that very command with `--stats` added, so the view says what it does at
its limit, counted exactly as the hook cuts (a rule has to fit together with the line naming the
cut):

    rules cut           WARN  the rules past the cut reach the session only as a count — or, with the
                              view's `--index`, by id only (`indexed` in its stats)
    over warn_at * N    WARN  the headroom is running out; the finding says how many rules fit
    otherwise           nothing

An overflow is a warning, not an error (04.10, the company layer): rules may
go past the limit — the order of the view (raised by hand, then by counter) puts the least often
met last, the heartbeat signal of rules left out of the hook reports it, and the agent decides
with the person what to raise, shorten or move to a deeper home.

`--signal` prints, instead of findings, the heartbeat's JSON for that signal: `value` — the rules
cut across all hooks, `items` — one per hook with its home and count. The parser and the measurement are this file's; the signal reuses them.

Output follows the linter's text format (level, check, path, message, tab-separated) and exit
convention (0 clean or warnings only, 1 with an ERROR, 2 when the check itself could not run).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys

CHECK = "channel"
SETTINGS = ".claude/settings.json"  # reported path: repository-relative, forward slashes on every OS
VIEW_SCRIPT = "tools/rules/view.py"
PROJECT_DIR_TOKENS = ("${CLAUDE_PROJECT_DIR:-.}", "${CLAUDE_PROJECT_DIR}", "$CLAUDE_PROJECT_DIR")
ENV_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)


class MeasureError(RuntimeError):
    """The view could not be run or did not say what it does."""


def emit(level: str, path: str, message: str) -> None:
    print(f"{level}\t{CHECK}\t{path}\t{message}")


def read_settings(root: str) -> dict:
    with open(os.path.join(root, SETTINGS), encoding="utf-8") as fh:
        return json.load(fh)


def view_hooks(settings: dict) -> list[str]:
    """Commands of SessionStart hooks that render the rules view."""
    commands = []
    for group in (settings.get("hooks") or {}).get("SessionStart") or []:
        for hook in (group or {}).get("hooks") or []:
            command = str((hook or {}).get("command") or "")
            if VIEW_SCRIPT in command:
                commands.append(command)
    return commands


def split_command(command: str, root: str) -> tuple[list[str], int | None]:
    """The hook's argv for this machine, with `--max-chars` taken out and returned apart."""
    for token in PROJECT_DIR_TOKENS:
        command = command.replace(token, root)
    argv = shlex.split(command)
    # A variable the hook sets for its program (`TOOLS_PY_REMEMBER=1 tools/py …`) is not the program;
    # the ones the hooks set speak only to `tools/py`, which is not started here (below).
    while argv and ENV_WORD.fullmatch(argv[0]):
        argv.pop(0)
    limit = None
    kept: list[str] = []
    skip = False
    for i, arg in enumerate(argv):
        if skip:
            skip = False
            continue
        if arg == "--max-chars" and i + 1 < len(argv):
            limit, skip = int(argv[i + 1]), True
        elif arg.startswith("--max-chars="):
            limit = int(arg.split("=", 1)[1])
        else:
            kept.append(arg)
    # Whatever interpreter the hook spells (`python`, `python3`, or the repository's `tools/py`
    # launcher), run the one running us. `tools/py` is a shell script: Windows cannot start it
    # as a program (WinError 193), so leaving it in place broke this check on Windows stations.
    if kept and (os.path.basename(kept[0]).startswith("python")
                 or os.path.basename(kept[0]) == "py"):
        kept[0] = sys.executable
    return kept, limit


def homes_of(argv: list[str]) -> list[str]:
    """The `--home` values the hook asks for — how a finding names the store."""
    return [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "--home"] + \
        [arg.split("=", 1)[1] for arg in argv if arg.startswith("--home=")]


def measure(argv: list[str], limit: int, root: str) -> dict:
    """What the hook's own view does at its limit: the view run with `--stats`."""
    proc = subprocess.run(argv + ["--max-chars", str(limit), "--stats"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=root)
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()
        raise MeasureError(f"{VIEW_SCRIPT} exited {proc.returncode}: {tail[-1] if tail else 'no message'}")
    try:
        return json.loads(proc.stdout)
    except ValueError as exc:
        raise MeasureError(f"{VIEW_SCRIPT} --stats printed no JSON: {exc}") from exc


def store_label(argv: list[str], stats: dict) -> str:
    homes = stats.get("homes") or homes_of(argv)
    return "the rules store " + ", ".join(f"`{h}`" for h in homes) if homes else "the rules view"


def check(root: str, warn_at: float) -> int:
    try:
        settings = read_settings(root)
    except (OSError, ValueError) as exc:
        print(f"cannot read {SETTINGS}: {exc}", file=sys.stderr)
        return 2

    commands = view_hooks(settings)
    if not commands:
        emit("WARN", SETTINGS, f"no SessionStart hook runs {VIEW_SCRIPT} — the rule stores that bind in "
             "every session reach Claude Code only through the instruction in AGENTS.md")
        return 0

    for command in commands:
        argv, limit = split_command(command, root)
        if limit is None:
            emit("WARN", SETTINGS, f"the SessionStart hook running {VIEW_SCRIPT} for "
                 f"{', '.join(homes_of(argv)) or 'every store'} has no --max-chars — its output is "
                 "unbounded, and past Claude Code's limit on hook output only a preview enters the session")
            continue
        try:
            stats = measure(argv, limit, root)
        except MeasureError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        label = store_label(argv, stats)
        size, rules, cut = stats["chars"], stats["rules"], stats["cut"]
        if cut:
            indexed = stats.get("indexed") or 0
            reach = ("they reach the session only as a count" if not indexed else
                     "they reach the session by id only" if indexed == cut else
                     f"{indexed} of them reach the session by id only, the rest only as a count")
            emit("WARN", SETTINGS, f"the compact view of {label} leaves out {cut} of its {rules} rules at the "
                 f"{limit} characters the SessionStart hook admits — {reach}; the order of the "
                 "view puts the least often met last; raise, shorten or move rules to a deeper home with the "
                 "person (tools/rules/README.md)")
        elif size > warn_at * limit:
            emit("WARN", SETTINGS, f"the compact view of {label} ({rules} rules) uses {size} of the "
                 f"{limit} characters the SessionStart hook admits ({size * 100 // limit}%) — about "
                 f"{stats.get('room') or 0} more rules of average length fit before the hook starts cutting")
    return 0


def signal(root: str) -> int:
    """The heartbeat's `rules-past-hook` signal: rules the hooks leave out, per store."""
    try:
        settings = read_settings(root)
    except (OSError, ValueError) as exc:
        print(f"cannot read {SETTINGS}: {exc}", file=sys.stderr)
        return 2
    items, total, hooks, unbounded = [], 0, 0, 0
    for command in view_hooks(settings):
        argv, limit = split_command(command, root)
        hooks += 1
        if limit is None:
            unbounded += 1
            continue
        try:
            stats = measure(argv, limit, root)
        except MeasureError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        total += stats["cut"]
        items.append({"home": ", ".join(stats.get("homes") or homes_of(argv)), "cut": stats["cut"],
                      "rules": stats["rules"], "chars": stats["chars"], "limit": limit})
    print(json.dumps({"value": total,
                      "details": {"hooks": hooks, "unbounded": unbounded,
                                  "stores": "; ".join(f"{i['home']} {i['rules'] - i['cut']}/{i['rules']} "
                                                      f"({i['chars']}/{i['limit']} zn.)" for i in items)},
                      "items": [i for i in items if i["cut"]]}, ensure_ascii=False))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=os.getcwd(), help="repository root (default: cwd)")
    ap.add_argument("--warn-at", type=float, default=0.9,
                    help="share of the hook's limit past which a WARN is reported")
    ap.add_argument("--signal", action="store_true",
                    help="print the heartbeat signal of rules left out of the hooks, as JSON")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    return signal(root) if args.signal else check(root, args.warn_at)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    sys.exit(main(sys.argv[1:]))
