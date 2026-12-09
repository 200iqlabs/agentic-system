#!/usr/bin/env python3
"""Check a night plan: check_night_plan.py <plan.md> --phase evening|morning [--name-pattern P].

`--name-pattern` is the plan's file name with `{date}` where the date stands, the last part of
the skill's `plan_path` setting (default `night-{date}.md`); a deployment that names its plans
otherwise passes its own (task example-department-3512, point 1).

Exit 0 - the plan has the shape of the skill's output contract; 1 - findings, one per line;
2 - the file cannot be read, or the name pattern is not a file name with `{date}` once.
"""
import argparse
import re
import sys
from pathlib import Path

COLUMNS = ["ID", "Zakres", "Wykonawca", "Fala", "Stan", "Wynik"]
STATES = {"planned", "running", "done", "waiting", "failed"}
QUOTED = re.compile("[„“\"][^”\"]+[”\"]")
DEFAULT_NAME = "night-{date}.md"
DATE = r"\d{4}-\d{2}-\d{2}"


def name_re(pattern):
    """The file-name pattern as a regular expression: `{date}` is YYYY-MM-DD, the rest literal."""
    if pattern.count("{date}") != 1 or "/" in pattern or "\\" in pattern:
        raise ValueError(f"name pattern {pattern!r} must be a file name with `{{date}}` once")
    before, after = pattern.split("{date}")
    return re.compile(re.escape(before) + DATE + re.escape(after))


def sections(text):
    """Heading of level 2 -> its body."""
    parts = re.split(r"(?m)^## +(.+?)\s*$", text)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def cells(line):
    inner = re.sub(r"^\||(?<!\\)\|$", "", line.strip())
    return [c.strip() for c in re.split(r"(?<!\\)\|", inner)]


def check(text, phase, name, pattern=DEFAULT_NAME):
    out = []
    if not name_re(pattern).fullmatch(name):
        out.append(f"file name is not {pattern.replace('{date}', 'YYYY-MM-DD')}")
    head = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not head or not re.search(r"(?m)^description: *\S", head.group(1)):
        out.append("no `description` in the header")
    sec = sections(text)
    items = [line for line in sec.get("Zgody", "").splitlines() if line.startswith("- ")]
    if not any(QUOTED.search(line) for line in items):
        out.append("`## Zgody` holds no item with the person's words in quotation marks")
    table = [line for line in sec.get("Zadania", "").splitlines() if line.startswith("|")]
    if not table or cells(table[0]) != COLUMNS:
        return out + ["`## Zadania` has no table with the columns " + " | ".join(COLUMNS)]
    separator = cells(table[1]) if len(table) > 1 else []
    if len(separator) != len(COLUMNS) or not all(re.fullmatch(r":?-+:?", c) for c in separator):
        return out + ["`## Zadania` has no separator row under the column names"]
    rows = [cells(line) for line in table[2:]]
    if not rows:
        out.append("`## Zadania` has no task")
    seen = set()
    for row in rows:
        if len(row) != len(COLUMNS):
            out.append(f"{row[0]}: {len(row)} cells instead of {len(COLUMNS)}")
            continue
        task, scope, executor, wave, state, result = row
        if not task or task in seen:
            out.append(f"id empty or repeated: {task!r}")
        seen.add(task)
        if not scope or not executor:
            out.append(f"{task}: no scope or no executor")
        if not re.fullmatch(r"[1-9]\d*", wave):
            out.append(f"{task}: wave is not a number")
        if state not in STATES:
            out.append(f"{task}: state {state!r} is not one of {', '.join(sorted(STATES))}")
        elif phase == "morning":
            if state in {"planned", "running"}:
                out.append(f"{task}: still {state} in the morning")
            elif result in {"", "—", "-"}:
                out.append(f"{task}: {state} with no result")
    if phase == "morning":
        lines = sec.get("Rano", "").splitlines()
        for task in sorted(t for t in seen if t):
            mention = re.compile(r"(?<![\w-])" + re.escape(task) + r"(?![\w-])")
            if not any(mention.search(line) for line in lines):
                out.append(f"{task}: no line in `## Rano`")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--phase", choices=["evening", "morning"], required=True)
    parser.add_argument("--name-pattern", default=DEFAULT_NAME,
                        help="the plan's file name with {date} (default: %(default)s)")
    args = parser.parse_args(argv)
    try:
        name_re(args.name_pattern)
    except ValueError as err:
        print(err, file=sys.stderr)
        return 2
    try:
        text = args.plan.read_text(encoding="utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError) as err:
        print(f"cannot read {args.plan}: {err}", file=sys.stderr)
        return 2
    found = check(text, args.phase, args.plan.name, args.name_pattern)
    print("\n".join(found) if found else "OK")
    return 1 if found else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
