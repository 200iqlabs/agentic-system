"""
The one reading of a status board's hand-written 🔴 row and closed 🟢 row, for a task contract that
names the row's cells (`status_columns`, D6) — and the two cell helpers the registry checks always used.
The closed row is read by `green_row` and dated by `green_row_day` (the section below `blocked_row`).

Three tools read 🔴 rows: the daily report (`regen_today.py`), the registry checks
(`checks.py`, the `waiting` check) and the public read of the report (`regen_today.py --json`).
Without the contract's `status_columns` each keeps its own rule, as before: the report takes a
🔴 anywhere in the row, the topic from cell 1 and the party from cell 2; the checks take a 🔴 in
cell 0. With the key all of them read a row through `blocked_row` here:

  - the cells are numbered from zero between the outer `|`, split on every `|` not escaped as
    `\\|` (`cells`);
  - a row is a blocker only with the mark 🔴 in the state cell;
  - the topic and the party it waits on come from the cells the contract names, uncut.

`cut` shortens a cell for the report under `status_cell_max_chars`; the checks recognise our
people in the whole party cell, before any cut, and print the topic through `plain`.

Imports nothing of the registry and binds nothing: the contract's numbers are passed in.
"""

from __future__ import annotations

import re
from datetime import date

CELL_SPLIT = re.compile(r"(?<!\\)\|")
BLOCKED_MARK = "🔴"
ELLIPSIS = "…"


def cells(line: str) -> list[str]:
    """The cells of a table row, stripped: the outer `|` dropped, split on every `|` that is not
    escaped as `\\|` — an escaped pipe stays inside its cell."""
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|") and not inner.endswith("\\|"):
        inner = inner[:-1]
    return [c.strip() for c in CELL_SPLIT.split(inner)]


def plain(text: str, limit: int = 90) -> str:
    """A table cell as a short title: emphasis and code marks dropped, cut at a word."""
    text = re.sub(r"[*`]", "", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:—-") + "…"


def cut(text: str, limit: int) -> str:
    """`text` no longer than `limit` characters, the `…` that marks a cut counted in: cut at the
    last word boundary that leaves room for it, or — when the first word alone is longer than
    the room — in the middle of that word. A limit of 0 (or below) is no limit."""
    if limit <= 0 or len(text) <= limit:
        return text
    room = limit - len(ELLIPSIS)
    # A boundary at `room` itself counts: the character after the kept part may be the space.
    window = text[:room + 1]
    boundary = max(window.rfind(" "), window.rfind("\t"))
    head = text[:boundary].rstrip(" ,;:—-\t") if boundary > 0 else ""
    if not head:
        head = text[:room]
    return head + ELLIPSIS


def blocked_row(line: str, columns: dict) -> tuple[str, str] | None:
    """(topic, party) of a 🔴 row under the contract's `status_columns` — {state, topic,
    waiting_on}, cell numbers from zero — or None when the line is no blocker: not a table row,
    no 🔴 in the state cell, or no topic. A row too short for the party cell waits on nobody
    named (an empty party). Both cells uncut."""
    stripped = line.strip()
    if not stripped.startswith("|"):
        return None
    row = cells(stripped)
    state, topic, party = columns["state"], columns["topic"], columns["waiting_on"]
    if state >= len(row) or BLOCKED_MARK not in row[state]:
        return None
    if topic >= len(row) or not row[topic]:
        return None
    return row[topic], (row[party] if party < len(row) else "")


# --- the closed (🟢) row -------------------------------------------------------------------
#
# The close pass (`close.py`: the surplus, the age of a row, the row it writes), `close.py pending`,
# the linter (#16 the number of closed rows, #17 the length of one) and the length standard
# (`text_length.py`) read a closed row. Without `status_columns` each keeps the rule it had — the
# pass a 🟢 at the start of cell 0, the linter and the standard cell 0 equal to 🟢. With the key all
# of them read it here: a row is closed with the mark 🟢 in the state cell, the topic is the topic
# cell, and the day of the row is `green_row_day`.

CLOSED_MARK = "🟢"
ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
# A reference to a task file in a row: the target of a Markdown link, or a path in backticks — the
# shape a `ref` column of some boards holds (`tasks/_archive/<file>.md`).
LINK_REF = re.compile(r"\]\(([^)\s]+\.md)\)")
CODE_REF = re.compile(r"`([^`\s]+\.md)`")


def green_row(line: str, columns: dict) -> list[str] | None:
    """The cells of a closed row under the contract's `status_columns` — the mark 🟢 anywhere in
    the state cell (`🟢`, `🟢 DONE`) — or None when the line is not a table row or its state cell
    holds no 🟢. Unlike a 🔴 row it needs no topic: an empty topic is still a closed row to count."""
    stripped = line.strip()
    if not stripped.startswith("|"):
        return None
    row = cells(stripped)
    state = columns["state"]
    if state >= len(row) or CLOSED_MARK not in row[state]:
        return None
    return row


def task_refs(line: str) -> list[str]:
    """The task files a row refers to, in the order they stand: link targets and backtick paths
    ending in `.md`, each once."""
    found = sorted([(m.start(), m.group(1)) for m in LINK_REF.finditer(line)]
                   + [(m.start(), m.group(1)) for m in CODE_REF.finditer(line)])
    out: list[str] = []
    for _, ref in found:
        if ref not in out:
            out.append(ref)
    return out


def iso_date(text: str) -> date | None:
    """The first valid ISO date (YYYY-MM-DD) in `text`, or None."""
    for m in ISO_DATE.finditer(text):
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            continue
    return None


def green_row_day(line: str, columns: dict, header: list[str], date_columns,
                  closed_of) -> date | None:
    """The day a closed row speaks of under `status_columns`, in this order:

      1. `closed` of the task the row refers to (`closed_of(ref)` — a link or a backtick path,
         the first that answers);
      2. an ISO date in a cell whose header is one of `date_columns` (compared case-folded) —
         where the close pass writes the day of a row it adds;
      3. an ISO date in the state cell.

    Never the first date anywhere in the row: in the topic it is often a deadline, not the day
    the thing closed. None when none of the three answers."""
    row = cells(line.strip())
    for ref in task_refs(line):
        day = closed_of(ref)
        if day:
            return day
    wanted = {str(c).casefold() for c in date_columns or []}
    for i, name in enumerate(header):
        if i < len(row) and name.strip().casefold() in wanted:
            day = iso_date(row[i])
            if day:
                return day
    state = columns["state"]
    return iso_date(row[state]) if state < len(row) else None
