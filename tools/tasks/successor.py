#!/usr/bin/env python3
"""
Successor of a recurring task — created when the task closes, not proposed.

A task carrying `repeat` (a cadence of the contract's `repeats`; without the key monthly |
quarterly | yearly) is owed its next occurrence once
it closes. This tool writes that occurrence: one file, next to the closed one, with a
fresh id, the window reset and the due date moved to the nearest cycle not already past
at closing.

What it holds to:
  - the next occurrence cannot start while the previous one is open: the input must be
    `status: done` with a date in `closed`, and nothing is written while a live
    occurrence of the same series (same `title`, same `repeat`) sits in the same tasks/
    directory;
  - a late closing creates exactly one successor, for the nearest cycle not already past
    at closing — never one per missed cycle;
  - a second run on the same input writes nothing: every occurrence gets a file name of
    its own (a cycle suffix), and a file under that name — live or already archived —
    means the successor was made before.

The contract's `successor` key (task_header.successor_settings) may change two things:
  - `name: plain` gives the successor the predecessor's own file name, with no cycle suffix.
    The name is then the same for every occurrence, so the predecessor must be in the archive
    first — the close pass archives it in a commit of its own before it writes the successor,
    and so git keeps the move a move (change skille-fundamentu-dla-instancji, D1; R12). A
    second run is then recognised by the series, not the name: nothing is written while the
    archive holds an occurrence of the series, other than the input, created on or after the
    input's closing day.
  - `reset` names further fields the successor starts empty, beside `start`, `closed` and
    `blocked_by` (RESET_EMPTY) — a deployment's stage of a task, its past reminders.

Usage:
    tools/py <path-to>/successor.py <task-file> [--root ROOT] [--schema SCHEMA]
                                  [--today YYYY-MM-DD] [--dry-run]

    <task-file>  a closed task, in `<entity>/tasks/` or already in `<entity>/tasks/_archive/`.
                 The successor is written into `<entity>/tasks/` either way.
    --root       Repository root the id is allocated from. Default: as regen.py.
    --schema     Task contract. Default: as regen.py (the schema.yaml beside this script).
    --today      The date the successor is created on. Default: today, local time.
    --dry-run    Print the path and the header that would be written; write nothing.

One outcome line, starting with the outcome word:
    CREATED <path> <id>         stdout, exit 0 — one file written
    WOULD-CREATE <path> <id>    stdout, exit 0 — --dry-run; the header follows
    SKIP <path>: <reason>       stdout, exit 0 — nothing to do, nothing written
    ERROR <path>: <reason>      stderr, exit 1 — nothing written

Writes one file or none. Regenerates no index, leaves the closed task alone, runs no git.
"""

from __future__ import annotations

import argparse
import calendar
import re
import sys
from datetime import date
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import regen  # noqa: E402 — the task contract, the repository root and id allocation
import task_header  # noqa: E402 — reading a task's header and judging it

# Months between two occurrences live in one table, task_header.REPEAT_MONTHS, which also
# bounds what a contract's `repeats` may list. The cadences a task may carry are the
# contract's `repeats`, and without the key the three this tool always knew
# (task_header.DEFAULT_REPEATS): a cadence outside them gets no successor, so a misspelt one
# is named instead of the series simply stopping.

# The cycle suffix this tool puts at the end of a successor's file name, one per cadence.
# Matched strictly, at the very end of the stem, and only for the task's own cadence: a
# number that merely looks like a year in some other position is part of the name. The
# cadences of whole years share the yearly suffix: their cycle starts on 1 January.
YEAR_SUFFIX_RE = re.compile(r"-(?P<y>(?:19|20)\d{2})$")
SUFFIX_RE = {
    "monthly": re.compile(r"-(?P<y>\d{4})-(?P<m>0[1-9]|1[0-2])$"),
    "quarterly": re.compile(r"-(?P<y>\d{4})-q(?P<q>[1-4])$"),
    "yearly": YEAR_SUFFIX_RE,
    "biennial": YEAR_SUFFIX_RE,
    "triennial": YEAR_SUFFIX_RE,
}

# Header fields the successor starts empty, when the predecessor carries them at all.
RESET_EMPTY = ("start", "closed", "blocked_by")

KEY_LINE_RE = re.compile(r"^(?P<key>[A-Za-z_][\w-]*):(?P<rest>.*)$")
# A ticked Markdown task-list item: `- [x]`, `* [X]`, `+ [x]`, `1. [x]`, any indentation.
CHECKED_BOX_RE = re.compile(r"^(?P<lead>[ \t]*(?:[-*+]|\d+[.)])[ \t]+)\[[xX]\]")
FENCE_RE = re.compile(r"^[ \t]*(?P<fence>```|~~~)")


class Outcome(Exception):
    """Ends the run with one outcome line. Nothing is written once one is raised."""

    def __init__(self, word: str, message: str):
        super().__init__(message)
        self.word = word
        self.message = message


def skip(message: str) -> Outcome:
    return Outcome("SKIP", message)


def fail(message: str) -> Outcome:
    return Outcome("ERROR", message)


# --- dates and cycles ------------------------------------------------------------------


def add_months(d: date, months: int) -> date:
    """`d` moved by whole months, the day clamped to the last day of the target month."""
    years, month0 = divmod(d.month - 1 + months, 12)
    year = d.year + years
    day = min(d.day, calendar.monthrange(year, month0 + 1)[1])
    return date(year, month0 + 1, day)


def successor_due(due: date, closed: date, repeat: str) -> date:
    """The first of `due + k·step` (k = 1, 2, …) that is not before `closed`.

    Months are always added to the original due, never to the previous candidate: chaining
    would carry a clamp forward (31 Jan → 28 Feb → 28 Mar), adding to the original does not
    (31 Jan → 28 Feb, 31 Mar). A task closed on time or early gets one period more; a task
    closed three cycles late gets one successor, in the nearest cycle not past at closing.
    """
    step = task_header.REPEAT_MONTHS[repeat]
    k = 1
    while True:
        candidate = add_months(due, k * step)
        if candidate >= closed:
            return candidate
        k += 1


def cycle_start(repeat: str, d: date) -> date:
    """First day of the cycle `d` falls in."""
    if repeat == "monthly":
        return date(d.year, d.month, 1)
    if repeat == "quarterly":
        return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
    return date(d.year, 1, 1)


def cycle_suffix(repeat: str, d: date) -> str:
    if repeat == "monthly":
        return f"-{d.year:04d}-{d.month:02d}"
    if repeat == "quarterly":
        return f"-{d.year:04d}-q{(d.month - 1) // 3 + 1}"
    return f"-{d.year:04d}"


def split_suffix(stem: str, repeat: str) -> tuple[str, date | None]:
    """(stem without this tool's cycle suffix, first day of the cycle it named)."""
    m = SUFFIX_RE[repeat].search(stem)
    if not m:
        return stem, None
    year = int(m["y"])
    if repeat == "monthly":
        start = date(year, int(m["m"]), 1)
    elif repeat == "quarterly":
        start = date(year, 3 * (int(m["q"]) - 1) + 1, 1)
    else:
        start = date(year, 1, 1)
    return stem[: m.start()], start


def successor_stem(stem: str, repeat: str, due: date | None, today: date) -> str:
    """The successor's file name without `.md`.

    The predecessor's stem, one trailing cycle suffix stripped, the successor's cycle
    appended — taken from its due date, or from the day it is created when it has none.
    One exception keeps names unique: the cycle is never the predecessor's own or an
    earlier one. Without it, a due-less task closed in the month it was created (or one
    whose due was moved back by hand) would produce its predecessor's own name, and the
    run would see "already exists" and never create the occurrence.
    """
    base, own_cycle = split_suffix(stem, repeat)
    cycle = cycle_start(repeat, due if due is not None else today)
    if own_cycle is not None and cycle <= own_cycle:
        cycle = add_months(own_cycle, task_header.REPEAT_MONTHS[repeat])
    return base + cycle_suffix(repeat, cycle)


# --- the task file ---------------------------------------------------------------------


def read_task(path: Path) -> tuple[str, list[str], list[str], dict] | str:
    """(opening line, header lines, closing line + body, header data), or why not.

    Read, split and parsed by task_header — the same reading the generator and the linter
    do — with the lines kept, because the successor is written by rewriting them.
    """
    text, why = task_header.read_text(path)
    if text is None:
        return why
    parts = task_header.split_lines(text)
    if parts is None:
        return task_header.read(text)
    opening, header, rest = parts
    data = task_header.load("".join(header))
    if isinstance(data, str):
        return data
    return opening, header, rest, data


def eol_of(line: str) -> str:
    return line[len(line.rstrip("\r\n")):] or "\n"


def is_continuation(line: str) -> bool:
    """A line that belongs to the value of the top-level key above it."""
    return line[:1] in (" ", "\t", "-")


def value_extents(header: list[str]) -> list[tuple[str, int, int]]:
    """(key, first line, end line exclusive) of every top-level key in the header.

    A value runs on over indented lines and `- item` lines; a blank line belongs to it only
    when the value continues after it. A comment at column 0 belongs to nobody.
    """
    out = []
    for i, line in enumerate(header):
        m = KEY_LINE_RE.match(line.rstrip("\r\n"))
        if not m:
            continue
        j = i + 1
        while j < len(header):
            if header[j].strip():
                if not is_continuation(header[j]):
                    break
                j += 1
                continue
            k = j
            while k < len(header) and not header[k].strip():
                k += 1
            if k < len(header) and is_continuation(header[k]):
                j = k
                continue
            break
        out.append((m["key"], i, j))
    return out


def comment_start(rest: str) -> int | None:
    """Index in `rest` (the text after `key:`) where a trailing YAML comment begins.

    The index points at the whitespace before `#`. A quoted value is skipped whole, so a
    `#` inside quotes is text, not a comment. None when there is no comment, or when the
    quote does not close on this line.
    """
    body_at = len(rest) - len(rest.lstrip(" \t"))
    body = rest[body_at:]
    if body.startswith("#"):
        return 0
    pos = body_at
    if body[:1] == '"':
        i = 1
        while i < len(body):
            if body[i] == "\\":
                i += 2
                continue
            if body[i] == '"':
                break
            i += 1
        else:
            return None
        pos = body_at + i + 1
    elif body[:1] == "'":
        i = 1
        while i < len(body):
            if body[i] == "'":
                if body[i + 1:i + 2] == "'":
                    i += 2
                    continue
                break
            i += 1
        else:
            return None
        pos = body_at + i + 1
    m = re.search(r"[ \t]#", rest[pos:])
    return pos + m.start() if m else None


def rewrite_line(key: str, rest: str, new_value: str, eol: str) -> str:
    """`key: <new_value>` keeping the old value's quote style and the trailing comment.

    The comment keeps its column when the new value is short enough, so an aligned block
    of commented fields stays aligned.
    """
    c = comment_start(rest)
    old_value = (rest[:c] if c is not None else rest).strip()
    quote = old_value[:1] if new_value and old_value[:1] in ('"', "'") else ""
    line = f"{key}:" + (f" {quote}{new_value}{quote}" if new_value else "")
    if c is not None:
        tail = rest[c:]
        comment = tail.lstrip(" \t")
        hash_col = len(key) + 1 + c + (len(tail) - len(comment))
        line = line.ljust(hash_col) if len(line) < hash_col else line + " "
        line += comment
    return line + eol


def rewrite_header(header: list[str], new_values: dict[str, str]) -> list[str]:
    """The header with the values of `new_values`' keys replaced, every other line as is."""
    out = list(header)
    for key, first, end in reversed(value_extents(header)):
        if key not in new_values:
            continue
        line = header[first]
        rest = KEY_LINE_RE.match(line.rstrip("\r\n"))["rest"]
        if end - first == 1:
            new = rewrite_line(key, rest, new_values[key], eol_of(line))
        else:
            # A value spread over several lines: replaced whole, its comments with it.
            value = new_values[key]
            new = f"{key}:" + (f" {value}" if value else "") + eol_of(line)
        out[first:end] = [new]
    return out


def uncheck_boxes(lines: list[str]) -> tuple[list[str], int]:
    """Body lines with ticked task-list items unticked, fenced code left alone."""
    out, fence, count = [], None, 0
    for line in lines:
        m = FENCE_RE.match(line)
        if m:
            if fence is None:
                fence = m["fence"]
            elif m["fence"] == fence:
                fence = None
            out.append(line)
            continue
        if fence is None:
            line, n = CHECKED_BOX_RE.subn(r"\g<lead>[ ]", line, count=1)
            count += n
        out.append(line)
    return out, count


def normalised(data: dict) -> dict:
    """Header values compared as text: dates as ISO strings, an empty string as no value."""
    out = {}
    for key, value in data.items():
        if isinstance(value, date):
            value = value.isoformat()
        if value == "":
            value = None
        out[key] = value
    return out


def is_empty(value) -> bool:
    return value is None or str(value).strip() == ""


# --- the run ---------------------------------------------------------------------------


def display(path: Path) -> str:
    try:
        return path.resolve().relative_to(regen.REPO_ROOT).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def live_occurrence(live_dir: Path, source: Path, title, repeat) -> Path | None:
    """A task in `live_dir` that continues the same series and is not closed yet."""
    for f in sorted(live_dir.glob("*.md")):
        if not regen.is_task_file(f) or f.resolve() == source.resolve():
            continue
        parsed = read_task(f)
        if isinstance(parsed, str):
            continue
        data = parsed[3]
        if (data.get("title") == title and data.get("repeat") == repeat
                and str(data.get("status")) != "done"):
            return f
    return None


def base_stem(stem: str, task_id) -> str:
    """The stem without the `-<id>` the close pass adds when the archive held the name already
    (close.id_name) — the name the task had while it was live."""
    tid = re.sub(r"[^a-z0-9]+", "-", str(task_id or "").lower()).strip("-")
    return stem[: -len(tid) - 1] if tid and stem.endswith("-" + tid) and len(stem) > len(tid) + 1 else stem


def series_stem(path: Path, data: dict) -> str:
    """The name a series keeps from one occurrence to the next: the file's stem without the
    `-<id>` the close pass adds in the archive and without a cycle suffix of any cadence."""
    stem = base_stem(path.stem, data.get("id"))
    for pattern in dict.fromkeys(SUFFIX_RE.values()):
        m = pattern.search(stem)
        if m:
            return stem[: m.start()]
    return stem


def same_series(path: Path, data: dict, title, stem: str) -> bool:
    """Whether a task continues the series of that title and that series stem. Either is
    enough: people retitle an occurrence, and the names of two cadences differ."""
    return data.get("title") == title or series_stem(path, data) == stem


def archived_occurrence(archive: Path, source: Path, title, since: date, stem: str = "") -> Path | None:
    """An occurrence of the series in the archive, other than `source`, created on `since` or
    later — the successor of `source`, made and closed already. The series is the title or the
    series stem, never `repeat`: the occurrence that ended the series had its `repeat` cleared,
    and a run on the one before must not start the series again."""
    if not archive.is_dir():
        return None
    for f in sorted(archive.glob("*.md")):
        if not regen.is_task_file(f) or f.resolve() == source.resolve():
            continue
        parsed = read_task(f)
        if isinstance(parsed, str):
            continue
        data = parsed[3]
        if not same_series(f, data, title, stem):
            continue
        try:
            created = task_header.as_date(data.get("created"))
        except Exception:  # noqa: BLE001 — a date that is not one belongs to no series check
            continue
        if created is not None and created >= since:
            return f
    return None


def plan(source: Path, today: date, as_archived: Path | None = None) -> dict:
    """Everything the successor is, computed and checked. Raises Outcome instead.

    `as_archived` — the place in the archive the close pass is about to move `source` to: the
    file is read where it lies and judged as if it lay there. The pass checks a plain-named
    successor this way before its archive commit, so a task whose successor cannot be made
    is not archived without one (successor_settings, close.commit_successors)."""
    where = display(source)
    place = as_archived or source
    if not source.is_file():
        raise fail(f"{where}: no such file")
    parsed = read_task(source)
    if isinstance(parsed, str):
        raise fail(f"{where}: {parsed}")
    opening, header, rest, data = parsed

    repeat = data.get("repeat")
    if is_empty(repeat):
        raise skip(f"{where}: no `repeat` — not a recurring task, nothing to do")
    repeats = regen.SCHEMA.get("repeats")
    allowed = list(repeats) if repeats is not None else list(task_header.DEFAULT_REPEATS)
    if not isinstance(repeat, str) or repeat not in allowed:
        raise fail(f"{where}: `repeat: {repeat}` is not one of {allowed}")

    # A task the generator would refuse gets no successor: the successor would carry the
    # same fault into the next cycle. The rules are task_header's, the generator's own.
    problems = [message for _, message in task_header.problems(data, regen.SCHEMA)]
    if data.get("id") and not regen.ID_RE.match(str(data["id"])):
        problems.append("an identifier under another prefix usually means the wrong --schema")
    if str(data.get("status")) != "done":
        problems.append(f"`status: {data.get('status')}` — only a closed task (`done`) has a "
                        "successor; the next occurrence cannot start while this one is open")
    elif is_empty(data.get("closed")):
        problems.append("the closing date decides the successor's cycle")
    if problems:
        raise fail(f"{where}: " + "; ".join(problems))
    # Both valid by now: problems() names a date that is not one, and a `done` task without
    # a `closed` date has been refused just above.
    closed = task_header.as_date(data["closed"])
    due = None if is_empty(data.get("due")) else task_header.as_date(data["due"])

    archive_dir = regen.ARCHIVE_DIR
    live_dir = place.parent.parent if place.parent.name == archive_dir else place.parent
    if live_dir.name != regen.SCHEMA["entity_dir_name"]:
        raise fail(f"{where}: not in a `{regen.SCHEMA['entity_dir_name']}/` directory "
                   f"(or its `{archive_dir}/`) — no place to put a successor")

    # The id comes from scanning --root. If that scan does not know the predecessor, the
    # new number would come from some other sequence and collide where nothing reports it.
    ids = regen.scan_ids()
    if str(data["id"]) not in ids:
        raise fail(f"{where}: `{data['id']}` is not among the tasks under {regen.REPO_ROOT} "
                   "— wrong --root or --schema? The new id would come from another sequence")

    name_mode, extra_reset = task_header.successor_settings(regen.SCHEMA)
    reset = tuple(dict.fromkeys(RESET_EMPTY + extra_reset))
    new_due = successor_due(due, closed, repeat) if due is not None else None
    if name_mode == "plain":
        if place.parent.name != archive_dir:
            raise fail(f"{where}: with `successor.name: plain` the successor takes this file's "
                       f"name — archive the closed task first (the close pass does), then run "
                       f"this on the file in `{archive_dir}/`")
        name = base_stem(place.stem, data.get("id")) + place.suffix
        # Checked before the move, the name is still the source's own: that file is no other.
        existing = [p for p in [live_dir / name] if p.resolve() != source.resolve()]
    else:
        name = successor_stem(source.stem, repeat, new_due, today) + source.suffix
        existing = [live_dir / name, live_dir / archive_dir / name]
    target = live_dir / name
    for path in existing:
        if path.exists():
            raise skip(f"{where}: successor already exists — {display(path)}")
    other = live_occurrence(live_dir, source, data.get("title"), repeat)
    if other is not None:
        raise skip(f"{where}: a live occurrence of the series already exists — "
                   f"{display(other)}")
    if name_mode == "plain":
        made = archived_occurrence(live_dir / archive_dir, place, data.get("title"), closed,
                                   series_stem(place, data))
        if made is not None:
            raise skip(f"{where}: the series went on already — {display(made)}")

    # Under `id_scheme: entity-random` the successor is born in the predecessor's entity — the
    # entity of the directory it is written to — and its number is drawn under that prefix.
    try:
        new_id = regen.next_id(ids, live_dir.parent)
    except Exception as exc:  # noqa: BLE001 — id_alloc.IdError, imported only under entity-random
        if type(exc).__name__ != "IdError":
            raise
        raise fail(f"{where}: no identifier for the successor — {exc}") from None
    new_values = {"id": new_id, "status": "todo", "created": today.isoformat()}
    if new_due is not None:
        new_values["due"] = new_due.isoformat()
    for key in reset:
        if not is_empty(data.get(key)):
            new_values[key] = ""
    new_header = rewrite_header(header, new_values)

    # The rewrite touches text, so check it against what it was meant to do: the reset
    # fields hold their new values, and every other field reads exactly as before.
    expected = dict(data, id=new_id, status="todo", created=today)
    for key in reset:
        if key in expected:
            expected[key] = None
    if new_due is not None:
        expected["due"] = new_due
    got = task_header.load("".join(new_header))
    if isinstance(got, str) or list(got) != list(expected) or normalised(got) != normalised(expected):
        raise fail(f"{where}: the header could not be rewritten without changing other "
                   "fields — create the successor by hand")

    body, unchecked = uncheck_boxes(rest[1:])
    return {
        "target": target,
        "id": new_id,
        "header": new_header,
        "text": opening + "".join(new_header) + rest[0] + "".join(body),
        "body_lines": len(body),
        "unchecked": unchecked,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create the next occurrence of a closed recurring task.")
    parser.add_argument("task", help="the closed task file (in tasks/ or tasks/_archive/)")
    parser.add_argument("--root", default=None,
                        help="repository root (default: git toplevel, else cwd)")
    parser.add_argument("--schema", default=None,
                        help="path to schema.yaml (default: the one next to regen.py)")
    parser.add_argument("--today", type=date.fromisoformat, default=None,
                        help="creation date of the successor, YYYY-MM-DD (default: today)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print what would be created, write nothing")
    args = parser.parse_args(argv)
    today = args.today or date.today()
    source = Path(args.task)

    regen.errors.clear()
    try:
        regen.configure(args.root, args.schema)
    except regen.ContractExit as exc:
        print(f"ERROR {source}: cannot load the task contract — {exc}", file=sys.stderr)
        return 2
    except (SystemExit, OSError, KeyError, TypeError, yaml.YAMLError) as exc:
        print(f"ERROR {source}: cannot load the task contract — {exc}", file=sys.stderr)
        return 1

    try:
        result = plan(source, today)
    except task_header.ContractError as exc:
        # A field validator that will not load or failed: nothing is written, and a pass that
        # archives the task gets no successor-less archive either (close.py stops on it).
        print(f"ERROR {display(source)}: the task contract cannot be used — {exc}", file=sys.stderr)
        return 2
    except Outcome as outcome:
        return report(outcome)
    try:
        if args.dry_run:
            print(f"WOULD-CREATE {display(result['target'])} {result['id']}")
            print("---")
            print("".join(result["header"]).rstrip("\r\n").replace("\r\n", "\n"))
            print("---")
            print(f"(body: {result['body_lines']} line(s) carried over, "
                  f"{result['unchecked']} checkbox(es) unticked — nothing written)")
            return 0
        try:
            with open(result["target"], "x", encoding="utf-8", newline="") as fh:
                fh.write(result["text"])
        except FileExistsError:
            # Created between the check and the write — by a parallel run on the same task.
            raise skip(f"{display(source)}: successor already exists — "
                       f"{display(result['target'])}")
        print(f"CREATED {display(result['target'])} {result['id']}")
        return 0
    except Outcome as outcome:
        return report(outcome)


def report(outcome: Outcome) -> int:
    """The outcome line of a run, and its exit code: 1 for an ERROR, else 0."""
    if outcome.word == "ERROR":
        print(f"ERROR {outcome.message}", file=sys.stderr)
        return 1
    print(f"{outcome.word} {outcome.message}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
