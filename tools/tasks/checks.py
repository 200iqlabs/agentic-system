#!/usr/bin/env python3
"""
The six checks of the task registry — work leaving the registry's sight with nothing
saying so.

  outside    a task file whose uncommitted change is older than the threshold — a session,
             here or in another repository, wrote it and nobody has committed it, so on the
             other station and in the remote the task still reads as it was
  decision   an open decision no live task links to — a decision file whose `status` is
             the open one (`proposed`), or an open row of a decision register the repository
             declares in its settings; nobody is carrying it to a decision. Carrying is a
             link with the id as its text, or a link to the file — a mention in prose is not
  duty       a recurring duty no live task carries — an entry of an entity's duty register
             (`data/duties.yaml` by default: a statutory duty such as a tax return, or one
             the organisation set itself, such as an access review) whose task is named by no
             entry, does not exist, or whose series has no live occurrence left; a duty whose
             task was deleted, or closed without a successor, is otherwise silent
  recurring  a recurring series whose newest occurrence sits in the archive with `repeat`
             set and no successor — the obligation has dropped out of the registry
  unpicked   a `todo` task whose `start` passed more than the threshold ago — the day it was
             taken on for came and nothing in the task says that anything happened
  waiting    a 🔴 row of a status board that waits on one of our own people — work on our side
             written down as a blocker from outside, so the daily report shows it among the
             outside parties' blockers and the person's own plan never shows it at all; it is a
             task of that person (the operator's decision of 14.10, question 4 of the shortfall review).
             Likewise a live `blocked` task whose `blocked_by` names one of our people other than
             its owner and no live task of theirs: the person hears of it from nowhere else, so
             the task passes to them or names their task

All six fail the same way: a task that does not exist, or does not say what is true,
appears in no report — so it fails by silence, which looks like a quiet week. Each finding
therefore names an owner, and reaches that person where they already read: the daily report
(`regen_today.py --checks <this script>`, which asks the `section` form) and the heartbeat
(the `signal` form) — one computation, two readers.

Where it lives: this repository's foundation (`tools/tasks/`), beside the task generator of
the core rather than inside it. It imports the
core's task modules from `tools/tasks/`, or from its own directory, so it is written to be copied unchanged.

Owners: a task's finding belongs to the task's `owner`; a decision's to the person the
decision names (a decision file's `owner`, a register row's owner pattern or the first owner
named in its open cell), else to the contract's `default_owner`; a duty's to the owner of the
newest occurrence of the series its entry names, else to the contract's `default_owner`; a
waiting row's or task's to the person it waits on, or to the contract's shared owner when it
waits on more than one of our people.

What the waiting check reads, so that anybody can say by hand whether a row is a finding:
  - the rows of the hand-written part of every entity's `status.md` (outside the AUTO
    section) whose first cell — the state marker — holds 🔴;
  - in such a row, the third cell only: the cell the daily report prints after "waiting on"
    for the same row — "Czekamy na" or "Piłka po stronie" on our boards. A person named in the
    item or in the note (who sent what, who decided) is no finding;
  - in that cell, text in parentheses is left out — "Adam (data) · Tomek (meeting date)"
    waits on Tomek, "the client (after Tomek's mail)" waits on nobody of ours;
  - a word names one of our people when it is, ignoring case, that person's contract id, the
    contract's label for it, or a word of the name fields of the people registry entry with
    that id — in its own form or with one of the case endings the settings list. A stem drops
    a final vowel ("Anna" → "Ann-y") and the movable e before a final consonant ("Tomek" →
    "Tomk-a", "Marek" → "Mark-a"). Our people are the contract's owners but its shared
    owner; a registry entry with no such id (a technical one) names nobody;
  - every live task whose `status` is `blocked`; in its `blocked_by`, text in parentheses is
    left out, the rest is split on ";" and each part is read up to its first spaced dash
    (" — ", " – ", " - ") — the waited-on party comes first ("Tomek — SSL mode …"), and a
    person named in the description after it is no finding;
  - a person so named is no finding when they own the task, or the task belongs to the shared
    owner and they share it (`shared_owner_members`, everybody when the contract lists none),
    or `blocked_by` holds the id of a live task they own ("…; handed over in REPO-19").
Where the people registry lies, its list key, its field names and the endings are the settings
file's (`waiting`); without a registry the contract's ids and labels are the names.

A duty entry names its task by the id of any occurrence of the series — the first one is
enough. The successor of a recurring task gets a fresh id, so an entry that had to name the
live occurrence would go stale every cycle; the check finds the series the way the successor
tool does, by its title in one tasks/ directory, archive included, and asks whether any
occurrence of it is live. A closed occurrence not yet archived that carries `repeat` still
carries the duty: its successor is written when the close pass archives it. Where the
register lies, its list key and the field names of an entry are the settings file's
(`duties`), so the script needs no word of the language the register is written in.

Two choices the checks hold to:
  - Tasks with no dates are not a finding. They are the pool, which the monthly pool review
    settles, and their number measures the size of the pool rather than anything skipped.
    What the core promises the review will find again — a start date that passed with
    nothing happening — is the fourth check.
  - A recurring task closed but not yet archived is not a finding either: its successor is
    written when the close pass archives it, and the close pass reports what waits on it.

A series is recognised by its title, as the successor tool recognises it: an occurrence whose
title was changed by hand starts a series of its own in both tools.

Day thresholds live in the linter's configuration (`thresholds.task_checks_outside_days`,
`thresholds.task_checks_start_days`); the settings file names the file and carries the
defaults used where it names nothing. Labels and decision registers are the settings
file's — `checks.yaml` beside this script, or another one laid over it with --config, label
by label like the close pass's; so are the duty registers' place and field names.

Usage:
    tools/py <path-to>/checks.py [list] [--owner ID|all] [--json]
                               [--today YYYY-MM-DD] [--root ROOT] [--schema SCHEMA] [--config CONFIG]
    tools/py <path-to>/checks.py signal  [--owner ID|all] [same options]
    tools/py <path-to>/checks.py section --owner ID|all [same options]
    tools/py <path-to>/checks.py list --check duty [--owner ID|all] [same options]

    list     the findings as text, one line each, after a summary line — every owner's
             unless --owner names one (the shared owner's come along). --json prints them
             as a list.
    signal   the heartbeat's form: {"value": N, "details": {...}, "items": [...]}. The value
             is the findings of --owner — by default the person this station names, and
             everybody's where it names nobody — with the shared owner's; details carry
             the total and the counts per check and per owner.
    section  the daily report's form: {"heading": ..., "lines": [...]} — this person's
             findings and the shared owner's as Markdown lines linked from the registry
             directory, where the report lives, then one line counting everybody else's.
             The report copies them as given.
    --check  narrows any form to the findings of one check — `duty` after writing a duty
             register, to see at once whether every entry is carried; `waiting` after
             rewriting a board or a blocked task, to see that nothing still waits on one of us.

Reads only. Writes nothing, runs no git command that changes anything; exit code 0 whatever
it found, 1 when the task contract or the settings cannot be read.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.parse
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "checks.yaml"
# The task contract beside this script — this repository's, or the core's once it lives there.
DEFAULT_SCHEMA = HERE / "schema.yaml"
# The core's task modules: beside this script, else in `tools/tasks/` of the repository root.
CORE_TASKS = HERE if (HERE / "regen.py").is_file() else HERE.parents[1] / "tools" / "tasks"

sys.path.insert(0, str(CORE_TASKS))
import board_rows  # noqa: E402 — a board's 🔴 row under the contract's `status_columns`
import regen  # noqa: E402 — the task contract, the repository root, the tasks
import station_identity  # noqa: E402 — whose findings, when nobody says
import successor  # noqa: E402 — whether a recurring series is owed its next occurrence
import task_header  # noqa: E402 — reading a header
from board_rows import cells, plain  # noqa: E402 — a table row's cells, a cell as a short title

# The order findings are listed and counted in.
CHECKS = ("outside", "decision", "duty", "recurring", "unpicked", "waiting")

DIVIDER = re.compile(r"^\|(\s*:?-{2,}:?\s*\|)+\s*$")
LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
DECISION_NUMBER = re.compile(r"D(\d+)")
# A drawn decision id, `<entity prefix>-D<NNNN>` — a copy of DRAWN_DECISION_SHAPE (tools/decisions/decisions.py);
# tools/decisions/tests/test_decisions.py holds the copies to it. `decision_unborne_from` is a number of the D series:
# a drawn decision has no place in it and was written after carrying was asked for, so it is always read.
DRAWN_DECISION = re.compile(r"[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\d{4}")
# A task's or an OS task's id in an accepted decision's `implementation` — the same pattern as `TASK_REF` of the decisions
# tool (tools/decisions/decisions.py), which writes the field with `carry --by`.
TASK_REF = re.compile(task_header.ANY_ID_SHAPE)   # either shape; `OS-n` is the first one
OS_TASK_ID = re.compile(r"^id:\s*[\"']?(OS-\d+)[\"']?\s*$", re.M)
# The waiting check: a parenthesised remark (innermost first), a word, and the vowels a stem drops.
PARENTHESES = re.compile(r"\([^()]*\)")
WORD = re.compile(r"\w+")
VOWELS = "aeiouyąęó"
BLOCKED_MARK = "🔴"
# Its task branch: the spaced dash that ends the waited-on party in `blocked_by`, and a task id standing as a word.
PARTY_END = re.compile(r"\s[—–-]\s")
TASK_ID_WORD = re.compile(r"(?<![\w-])" + task_header.ANY_ID_SHAPE + r"(?!\w)")


@dataclass
class Finding:
    check: str
    subject: str
    title: str
    owner: str
    path: str
    detail: str


@dataclass
class Ctx:
    root: Path
    config: dict
    labels: dict
    today: date
    outside_days: int
    start_days: int
    problems: list
    # Word form → one of our people, built by `waiting_vocabulary` once a run.
    vocabulary: dict | None = None

    def label(self, key: str, **values) -> str:
        return str(self.labels[key]).format(**values)


# --- settings --------------------------------------------------------------------------


def load_config(path: Path | None) -> dict:
    """The default settings with a repository's own laid over them, label by label."""
    base = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8")) or {}
    if path and Path(path).resolve() != DEFAULT_CONFIG.resolve():
        own = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        labels = dict(base.get("labels") or {})
        labels.update(own.get("labels") or {})
        base.update(own)
        base["labels"] = labels
    return base


def threshold(root: Path, config: dict, key: str, default_key: str) -> int:
    """A day threshold read from the linter's config — one home for the number."""
    rel_path = config.get("lint_config")
    if rel_path and (root / rel_path).is_file():
        lint = yaml.safe_load((root / rel_path).read_text(encoding="utf-8")) or {}
        value = (lint.get("thresholds") or {}).get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return int(config.get(default_key, 0))


def make_ctx(config: dict, today: date) -> Ctx:
    """The run's context. regen must be configured already — the caller binds the root and
    the contract, so the daily report can hand over the ones it is running with."""
    root = regen.REPO_ROOT
    return Ctx(root=root, config=config, labels=dict(config.get("labels") or {}), today=today,
               outside_days=threshold(root, config, "task_checks_outside_days", "outside_days_default"),
               start_days=threshold(root, config, "task_checks_start_days", "start_days_default"),
               problems=[])


# --- shared readings -------------------------------------------------------------------


def rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(regen.REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def is_empty(value) -> bool:
    return value is None or str(value).strip() == ""


def owner_of(value) -> str:
    """A contract owner, or the default owner when the value names none."""
    value = "" if value is None else str(value).strip()
    if value in regen.OWNERS:
        return value
    return str(regen.SCHEMA.get("default_owner") or "")


def owner_named_in(text: str) -> str | None:
    """The first owner a piece of text names — by id or by label, ignoring case."""
    names = {}
    for owner in regen.OWNERS:
        names[owner.lower()] = owner
        label = regen.OWNER_LABEL.get(owner)
        if label:
            names[str(label).lower()] = owner
    best = None
    for name, owner in names.items():
        m = re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), owner)
    return best[1] if best else None


def id_number(value) -> int:
    m = regen.ID_RE.match(str(value or ""))
    return int(str(value).rsplit("-", 1)[1]) if m else 0


def uncommitted(root: Path) -> list[Path]:
    """Files git reports as changed or untracked in the working directory, as absolute paths.

    `-z` so that a path git would quote (a name outside ASCII) comes through as it is, and
    `--untracked-files=all` so that a new file in a new directory is a file, not a directory.
    """
    try:
        done = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
            cwd=root, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return []
    if done.returncode != 0:
        return []
    out = []
    tokens = done.stdout.decode("utf-8", "replace").split("\0")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        # A rename or copy carries its origin as the next token; only the new path exists.
        if "R" in code or "C" in code:
            i += 1
        if "D" in code:
            continue
        out.append((root / path).resolve())
    return out


def live_tasks(all_tasks: list[dict]) -> list[dict]:
    return [t for t in all_tasks if t.get("status") in regen.LIVE_STATUSES]


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


# The headers of this run, path → what `task_header.read_file` gave. The checks ask for the same
# headers over and over — every task, live and archived, by two checks through `task_series` and
# by the recurring check, every decision twice — and read so, one run parsed 1634 files 4511
# times (15.10.2026). Set by `run` for its own duration only: a header written between two runs
# in one process is read anew, and nothing in a run writes one.
_HEADERS: dict[Path, dict | str] | None = None


def read_header(path: Path) -> dict | str:
    """`task_header.read_file(path)`, read once in a run and handed out again after that."""
    if _HEADERS is None:
        return task_header.read_file(path)
    if path not in _HEADERS:
        _HEADERS[path] = task_header.read_file(path)
    return _HEADERS[path]


# --- the checks ------------------------------------------------------------------------


def check_outside(ctx: Ctx) -> list[Finding]:
    """Task files (not archived) with an uncommitted change older than the threshold.

    The age is the file's: the day it was last written, by whichever session. A change
    younger than the threshold is somebody's work in progress — several sessions work in
    one repository at once — and only one left lying is a finding.
    """
    allowed = {p.resolve() for p in regen.ALLOWED_TASK_DIRS}
    out = []
    for path in uncommitted(ctx.root):
        if path.parent not in allowed or not regen.is_task_file(path) or not path.is_file():
            continue
        days = (ctx.today - date.fromtimestamp(path.stat().st_mtime)).days
        if days <= ctx.outside_days:
            continue
        data = read_header(path)
        if isinstance(data, str):
            out.append(Finding("outside", path.name, path.stem, owner_of(None), rel(path),
                               ctx.label("detail_header_broken", reason=data)))
            continue
        out.append(Finding("outside", str(data.get("id") or path.name),
                           str(data.get("title") or path.stem), owner_of(data.get("owner")),
                           rel(path), ctx.label("detail_outside", days=days)))
    return out


def decision_files(ctx: Ctx) -> list[Path]:
    dirs = [e / "decisions" for e in regen.LAYOUT.folder_entities()]
    dirs += [ctx.root / d for d in (ctx.config.get("decision_dirs") or [])]
    seen, out = set(), []
    for d in dirs:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.md")):
            if f.name.startswith("_") or f.resolve() in seen:
                continue
            seen.add(f.resolve())
            out.append(f)
    return out


def register_rows(ctx: Ctx) -> list[tuple[dict, str, str, str, str, str]]:
    """(register, id, title, date, owner, row text) for every open row of every register."""
    out = []
    for reg in ctx.config.get("decision_registers") or []:
        try:
            path = ctx.root / reg["path"]
            id_col, open_col = int(reg["id_column"]), int(reg["open_column"])
            id_re = re.compile(reg["id_pattern"])
            open_re = re.compile(reg["open_pattern"])
            closed_re = re.compile(reg["closed_pattern"]) if reg.get("closed_pattern") else None
            owner_re = re.compile(reg["owner_pattern"]) if reg.get("owner_pattern") else None
        except (KeyError, TypeError, ValueError, re.error) as exc:
            ctx.problems.append(f"decision register {reg!r}: {exc}")
            continue
        if not path.is_file():
            ctx.problems.append(f"decision register {reg['path']}: no such file")
            continue
        date_col, title_col = reg.get("date_column"), reg.get("title_column")
        for line in read(path).splitlines():
            if not line.lstrip().startswith("|") or DIVIDER.match(line.strip()):
                continue
            row = cells(line)
            if len(row) < max(id_col, open_col):
                continue
            row_id = re.sub(r"[*`]", "", row[id_col - 1]).strip()
            if not id_re.fullmatch(row_id):
                continue
            if closed_re and closed_re.search(line):
                continue
            open_cell = row[open_col - 1]
            if not open_re.search(open_cell):
                continue
            owner = None
            if owner_re:
                m = owner_re.search(open_cell) or owner_re.search(line)
                if m and m.groups():
                    owner = owner_named_in(m.group(1))
            owner = owner or owner_named_in(open_cell) or owner_of(None)
            title = plain(row[int(title_col) - 1]) if title_col and len(row) >= int(title_col) else ""
            when = row[int(date_col) - 1] if date_col and len(row) >= int(date_col) else ""
            out.append((reg, row_id, title, when, owner, line))
    return out


def links(text: str) -> list[tuple[str, str]]:
    """(text, target file name) of every Markdown link in `text` — the text without code or
    emphasis marks, the target cut to its file name, without an anchor and URL-decoded."""
    out = []
    for m in LINK.finditer(text):
        label = re.sub(r"[*`]", "", m.group(1)).strip()
        target = urllib.parse.unquote(m.group(2).split("#", 1)[0]).rstrip("/").rsplit("/", 1)[-1]
        out.append((label, target))
    return out


def check_decisions(ctx: Ctx, live: list[dict]) -> list[Finding]:
    """Open decisions no live task carries.

    Carrying is a link, never a mention. A live task carries a decision when it links to it —
    a link whose text is the decision's id (`[D7](…)`) or whose target is the decision's
    file — and a decision carries itself to a task when it links to a live task the same
    way (`[REPO-123](…)`, or a link to the task's file). An id written in prose carries
    nothing: a sentence that only mentions a decision — a report listing the findings, a
    note about it — must not hide it. Links are read by a pattern, so the rule needs no
    judgement. A closed task carries nothing: its work is over and the decision is still open.
    """
    task_links = [links(read(t["path"])) for t in live]
    live_ids = {str(t["id"]) for t in live}
    live_names = {t["path"].name for t in live}

    def links_a_live_task(text: str) -> bool:
        return any(label in live_ids or target in live_names for label, target in links(text))

    def linked_from_a_task(label: str | None = None, name: str | None = None) -> bool:
        return any((label is not None and text == label) or (name is not None and target == name)
                   for found in task_links for text, target in found)

    open_status = str(ctx.config.get("decision_open_status") or "proposed")
    out = []
    for f in decision_files(ctx):
        data = read_header(f)
        if isinstance(data, str) or str(data.get("status")) != open_status:
            continue
        # A file with a numbered `id` — a register moved to one file per decision — is carried by
        # a link whose text is that id as well, as its row was: `[D7](…)` keeps carrying it.
        decision_id = str(data.get("id") or "").strip() or None
        if linked_from_a_task(label=decision_id, name=f.name) or links_a_live_task(read(f)):
            continue
        when = task_header.as_date(data.get("date"))
        detail = (ctx.label("detail_decision", date=when.isoformat()) if when
                  else ctx.label("detail_decision_undated"))
        out.append(Finding("decision", decision_id or f.stem, str(data.get("title") or f.stem),
                           owner_of(data.get("owner")), rel(f), detail))
    out += unborne_decisions(ctx)
    for reg, row_id, title, when, owner, line in register_rows(ctx):
        if linked_from_a_task(label=row_id) or links_a_live_task(line):
            continue
        detail = (ctx.label("detail_decision", date=when) if when
                  else ctx.label("detail_decision_undated"))
        out.append(Finding("decision", row_id, title or row_id, owner, reg["path"], detail))
    return out


def newest(members: list[tuple[Path, dict]]) -> tuple[Path, dict]:
    """The newest occurrence of a series — by its creation date, then by its number."""
    return max(members, key=lambda m: (task_header.as_date(m[1].get("created")) or date.min,
                                       id_number(m[1].get("id"))))


def unborne_decisions(ctx: Ctx) -> list[Finding]:
    """Accepted decisions whose header does not say what carries them, and those whose header names a task or OS
    task that is in neither the registry nor the OS tasks, live or archived.

    What carries an accepted decision is its `implementation` field alone (the decision route of the
    company and the departments): the ids of the tasks or OS tasks that carry it out — `decisions.py carry
    <id> --by <task>` — or why it needs none — `carry <id> --none "<reason>"`. A link to the decision carries
    nothing: a report, a note or a task's progress links decisions freely and hides none of them. A task or OS task
    that links the decision, or that the decision links, is named in the finding with the command that records it,
    so the person who gets it acts in one step. Only decisions numbered from `decision_unborne_from` on are read:
    the register migrated on 12.10 holds hundreds of accepted decisions written before carrying was asked for. A
    drawn decision id (`<entity prefix>-D<NNNN>`) is always read — it was written after the question."""
    start = ctx.config.get("decision_unborne_from")
    if not isinstance(start, int) or isinstance(start, bool):
        return []
    by_id, _ = task_series()
    carriers = [(task_id, path) for task_id, (path, _) in by_id.items()]
    for folder in ctx.config.get("os_task_dirs") or []:
        for f in sorted((ctx.root / folder).glob("*.md")):
            if f.name.startswith("_"):
                continue
            m = OS_TASK_ID.search(read(f))
            if m:
                carriers.append((m.group(1), f))
    known = {task_id for task_id, _ in carriers}
    by_name = {f.name: task_id for task_id, f in carriers}
    linking: dict[str, list[str]] = {}
    for task_id, f in carriers:
        for label, target in links(read(f)):
            for key in (label, target):
                if task_id not in linking.setdefault(key, []):
                    linking[key].append(task_id)
    out = []
    for f in decision_files(ctx):
        data = read_header(f)
        if isinstance(data, str) or str(data.get("status")) != "accepted":
            continue
        decision_id = str(data.get("id") or "").strip()
        m = DECISION_NUMBER.fullmatch(decision_id)
        if m and int(m.group(1)) < start:
            continue
        if not m and not DRAWN_DECISION.fullmatch(decision_id):
            continue
        when = task_header.as_date(data.get("date"))
        when = when.isoformat() if when else "—"
        value = "" if is_empty(data.get("implementation")) else str(data.get("implementation")).strip()
        if value:
            named = [p.strip() for p in value.split(",")]
            if not all(TASK_REF.fullmatch(p) for p in named):
                continue  # why it needs no task, in words
            missing = [p for p in named if p not in known]
            if not missing:
                continue
            detail = ctx.label("detail_decision_carrier_unknown", date=when, id=decision_id, tasks=", ".join(missing))
        else:
            hints = list(dict.fromkeys(linking.get(decision_id, []) + linking.get(f.name, []) + [
                label if label in known else by_name[target]
                for label, target in links(read(f)) if label in known or target in by_name]))
            detail = (ctx.label("detail_decision_unborne_linked", date=when, id=decision_id, tasks=", ".join(hints))
                      if hints else ctx.label("detail_decision_unborne", date=when, id=decision_id))
        out.append(Finding("decision", decision_id, str(data.get("title") or f.stem),
                           owner_of(data.get("owner")), rel(f), detail))
    return out


def task_series() -> tuple[dict[str, tuple[Path, dict]], dict[tuple[Path, str], list]]:
    """Every task, live and archived: by id, and as series — the occurrences of one title in
    one tasks/ directory, the identity the successor tool gives a series."""
    by_id: dict[str, tuple[Path, dict]] = {}
    series: dict[tuple[Path, str], list[tuple[Path, dict]]] = {}
    for tasks_dir in regen.find_task_dirs():
        for f in list(tasks_dir.glob("*.md")) + list((tasks_dir / regen.ARCHIVE_DIR).glob("*.md")):
            if not regen.is_task_file(f):
                continue
            data = read_header(f)
            if isinstance(data, str) or is_empty(data.get("title")):
                continue
            if not is_empty(data.get("id")):
                by_id.setdefault(str(data["id"]).strip(), (f, data))
            series.setdefault((tasks_dir.resolve(), str(data["title"])), []).append((f, data))
    return by_id, series


def series_carries(members: list[tuple[Path, dict]]) -> bool:
    """Whether a series still carries what it was set up for: an occurrence is live, or the
    newest one is closed but not yet archived with `repeat` set — the close pass writes its
    successor when it archives it."""
    for f, data in members:
        if f.parent.name != regen.ARCHIVE_DIR and data.get("status") in regen.LIVE_STATUSES:
            return True
    f, data = newest(members)
    return f.parent.name != regen.ARCHIVE_DIR and not is_empty(data.get("repeat"))


def duty_settings(ctx: Ctx) -> dict | None:
    """Where a duty register lies in an entity and what its fields are called, or None when the
    settings declare no register."""
    raw = ctx.config.get("duties")
    if not isinstance(raw, dict) or is_empty(raw.get("file")):
        return None
    keys = {"list_key": "duties", "id_field": "id", "title_field": "duty", "task_field": "task"}
    return {"file": str(raw["file"]), **{k: str(raw.get(k) or v) for k, v in keys.items()}}


def check_duties(ctx: Ctx) -> list[Finding]:
    """Entries of duty registers whose duty no live task carries.

    The register is a file at the same place in every folder entity — the company and each
    department included. An entry is carried when the task it names resolves to a series that
    carries (`series_carries`). Three ways it is not: it names no task, the task it names
    exists nowhere — not in a tasks/ directory, not in an archive — or the series has no live
    occurrence left. A register that does not read is a finding of its own: the duties in it
    are as unwatched as one whose task is gone.
    """
    settings = duty_settings(ctx)
    if settings is None:
        return []
    files = [e / settings["file"] for e in regen.LAYOUT.folder_entities()
             if (e / settings["file"]).is_file()]
    if not files:
        return []
    by_id, series = task_series()
    fallback = owner_of(None)
    out = []
    for path in files:
        broken = None
        try:
            data = yaml.safe_load(read(path))
        except yaml.YAMLError as exc:
            data, broken = None, str(exc).splitlines()[0]
        entries = data.get(settings["list_key"]) if isinstance(data, dict) else None
        if broken is None and not isinstance(entries, list):
            broken = f"no list under `{settings['list_key']}`"
        if broken is not None:
            out.append(Finding("duty", path.name, "", fallback, rel(path),
                               ctx.label("detail_duty_broken", reason=broken)))
            continue
        for n, entry in enumerate(entries, 1):
            if not isinstance(entry, dict):
                out.append(Finding("duty", f"#{n}", "", fallback, rel(path),
                                   ctx.label("detail_duty_broken", reason=f"entry {n} is not a mapping")))
                continue
            subject = str(entry.get(settings["id_field"]) or f"#{n}").strip()
            title = str(entry.get(settings["title_field"]) or subject).strip()
            task_id = "" if is_empty(entry.get(settings["task_field"])) else str(entry[settings["task_field"]]).strip()
            if not task_id:
                out.append(Finding("duty", subject, title, fallback, rel(path),
                                   ctx.label("detail_duty_none")))
                continue
            if task_id not in by_id:
                out.append(Finding("duty", subject, title, fallback, rel(path),
                                   ctx.label("detail_duty_unknown", task=task_id)))
                continue
            task_path, task_data = by_id[task_id]
            tasks_dir = task_path.parent.parent if task_path.parent.name == regen.ARCHIVE_DIR \
                else task_path.parent
            members = series[(tasks_dir.resolve(), str(task_data["title"]))]
            if series_carries(members):
                continue
            last_path, last = newest(members)
            key = "detail_duty_dead_archived" if last_path.parent.name == regen.ARCHIVE_DIR \
                else "detail_duty_dead_closed"
            out.append(Finding("duty", subject, title, owner_of(last.get("owner")), rel(path),
                               ctx.label(key, task=task_id, last=str(last.get("id") or last_path.stem))))
    return out


def check_recurring(ctx: Ctx) -> list[Finding]:
    """Recurring series whose newest occurrence is archived with `repeat` set and no successor.

    A series is the occurrences of one title in one tasks/ directory, archive included — the
    same identity the successor tool uses. Only the newest occurrence is asked: every older
    one was followed by it. Whether a successor is owed is the successor tool's own judgement
    (`successor.plan`), so this check cannot disagree with what the close pass would do.
    """
    out = []
    for tasks_dir in regen.find_task_dirs():
        series: dict[str, list[tuple[Path, dict]]] = {}
        for f in list(tasks_dir.glob("*.md")) + list((tasks_dir / regen.ARCHIVE_DIR).glob("*.md")):
            if not regen.is_task_file(f):
                continue
            data = read_header(f)
            if isinstance(data, str) or is_empty(data.get("title")):
                continue
            series.setdefault(str(data["title"]), []).append((f, data))
        for members in series.values():
            if not any(not is_empty(d.get("repeat")) for _, d in members):
                continue
            path, data = newest(members)
            if path.parent.name != regen.ARCHIVE_DIR or is_empty(data.get("repeat")):
                continue
            try:
                successor.plan(path, ctx.today)
                detail = ctx.label("detail_recurring_owed")
            except successor.Outcome as outcome:
                if outcome.word == "SKIP":
                    continue
                reason = outcome.message.split(": ", 1)[-1]
                detail = ctx.label("detail_recurring_error", reason=reason)
            out.append(Finding("recurring", str(data.get("id") or path.stem), str(data["title"]),
                               owner_of(data.get("owner")), rel(path), detail))
    return out


def check_unpicked(ctx: Ctx, live: list[dict]) -> list[Finding]:
    """`todo` tasks whose `start` passed more than the threshold ago."""
    out = []
    for t in sorted(live, key=lambda x: (str(x.get("start") or ""), id_number(x.get("id")))):
        if t.get("status") != "todo":
            continue
        start = task_header.as_date(t.get("start"))
        if start is None:
            continue
        days = (ctx.today - start).days
        if days <= ctx.start_days:
            continue
        out.append(Finding("unpicked", str(t["id"]), str(t["title"]), owner_of(t.get("owner")),
                           rel(t["path"]), ctx.label("detail_unpicked", start=start.isoformat(),
                                                     days=days)))
    return out


def our_people(ctx: Ctx, settings: dict) -> dict[str, set[str]]:
    """Our people — the contract's owners but its shared owner — each with the names a board
    may call them by: the id, the contract's label, and the words of the name fields of the
    people registry entry with that id, when the settings point to a registry that exists."""
    shared = regen.SCHEMA.get("shared_owner")
    people = {o: {str(o), str(regen.OWNER_LABEL.get(o) or o)} for o in regen.OWNERS if o != shared}
    rel_path = settings.get("people")
    if is_empty(rel_path) or not (ctx.root / str(rel_path)).is_file():
        return people
    try:
        data = yaml.safe_load(read(ctx.root / str(rel_path)))
    except yaml.YAMLError as exc:
        ctx.problems.append(f"people registry {rel_path}: {str(exc).splitlines()[0]}")
        return people
    entries = data.get(str(settings.get("list_key") or "people")) if isinstance(data, dict) else None
    if not isinstance(entries, list):
        ctx.problems.append(f"people registry {rel_path}: no list under `{settings.get('list_key') or 'people'}`")
        return people
    unset = str(settings.get("unset") or "").strip()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        person = str(entry.get(str(settings.get("id_field") or "id")) or "").strip()
        if person not in people:
            continue  # not one of the contract's people — a technical entry names nobody
        for field in settings.get("name_fields") or []:
            value = entry.get(str(field))
            if isinstance(value, str) and value.strip() and value.strip() != unset:
                people[person].update(WORD.findall(value))
    return people


def word_forms(name: str, endings: list[str]) -> set[str]:
    """A name's own form and, when the settings list case endings, its stems with each of them:
    the name itself, without a final vowel, and without the movable e before a final consonant."""
    name = name.lower()
    if not endings:
        return {name}
    stems = {name}
    if len(name) > 2 and name[-1] in VOWELS:
        stems.add(name[:-1])
    if len(name) > 3 and name[-2] == "e" and name[-1] not in VOWELS:
        stems.add(name[:-2] + name[-1])
    return {name} | {stem + ending.lower() for stem in stems for ending in endings}


def waiting_vocabulary(ctx: Ctx) -> dict[str, str]:
    """Every word form that names one of our people → that person; built once and kept on the context."""
    if ctx.vocabulary is None:
        settings = ctx.config.get("waiting") if isinstance(ctx.config.get("waiting"), dict) else {}
        endings = [str(e) for e in (settings.get("endings") or []) if not is_empty(e)]
        vocabulary: dict[str, str] = {}
        for person, names in our_people(ctx, settings).items():
            for name in names:
                for word in WORD.findall(name):
                    for form in word_forms(word, endings):
                        vocabulary.setdefault(form, person)
        ctx.vocabulary = vocabulary
    return ctx.vocabulary


def without_parentheses(text: str) -> str:
    while PARENTHESES.search(text):
        text = PARENTHESES.sub(" ", text)
    return text


def people_named(ctx: Ctx, text: str) -> list[str]:
    """Our people a piece of text names, in the order it names them — parenthesised remarks left out."""
    vocabulary = waiting_vocabulary(ctx)
    named: list[str] = []
    for word in WORD.findall(without_parentheses(text).lower()):
        person = vocabulary.get(word)
        if person and person not in named:
            named.append(person)
    return named


def waiting_owner(named: list[str]) -> str:
    """Whose a waiting finding is: the one person it waits on, or the shared owner when it waits on several."""
    shared = regen.SCHEMA.get("shared_owner")
    return named[0] if len(named) == 1 or shared not in regen.OWNERS else shared


def waited_on(ctx: Ctx, task: dict, live_tasks: list[dict]) -> list[str]:
    """Our people a `blocked` task waits on who would hear of it from nowhere: named as the party in its
    `blocked_by` (the module's header says which words), not its owner nor — for a shared task — one who shares it,
    and with no live task of theirs named there by id. Works on any header dict; `live_tasks` are the headers the
    ids resolve against, of which only the live ones count."""
    if str(task.get("status") or "").strip() != "blocked" or is_empty(task.get("blocked_by")):
        return []
    text = str(task["blocked_by"])
    owner = str(task.get("owner") or "").strip()
    exempt = {owner}
    shared = regen.SCHEMA.get("shared_owner")
    if shared and owner == shared:
        exempt.update(regen.SCHEMA.get("shared_owner_members") or [o for o in regen.OWNERS if o != shared])
    parties = " ; ".join(PARTY_END.split(part, 1)[0] for part in without_parentheses(text).split(";"))
    named = [p for p in people_named(ctx, parties) if p not in exempt]
    ids = set(TASK_ID_WORD.findall(text))
    if named and ids:
        theirs = {str(t.get("owner") or "").strip() for t in live_tasks
                  if t.get("status") in regen.LIVE_STATUSES and str(t.get("id") or "").strip() in ids}
        named = [p for p in named if p not in theirs]
    return named


def waiting_on_our_person(ctx: Ctx, task: dict, live_tasks: list[dict]) -> Finding | None:
    """The waiting finding of one task header (`waited_on`), or None — what the commit hook asks of a staged task."""
    named = waited_on(ctx, task, live_tasks)
    if not named:
        return None
    path = task.get("path")
    who = ", ".join(owner_label(p) for p in named)
    # A client's own settings file is kept through updates and may predate this label: fall back
    # to the board row's detail rather than fail the whole report.
    detail = (ctx.label("detail_waiting_task", who=who, owner=owner_label(str(task.get("owner") or "").strip()))
              if "detail_waiting_task" in ctx.labels else ctx.label("detail_waiting", who=who))
    return Finding("waiting", str(task.get("id") or (Path(path).name if path else "")),
                   str(task.get("title") or ""), waiting_owner(named), rel(Path(path)) if path else "", detail)


def check_waiting(ctx: Ctx, live: list[dict]) -> list[Finding]:
    """🔴 rows of a board's hand-written part whose waiting-on cell names one of our people, and
    live `blocked` tasks waiting on one of our people who does not own them.

    A 🔴 row says the ball is with an outside party. When the cell the daily report prints as
    "waiting on" names one of us, the work is ours and the person's own report never shows it —
    it belongs in a task file of that person, and the row leaves the board. A blocked task is the
    same thing in a task file: the person it waits on is not its owner, so nothing reaches them —
    the task passes to them, or names their task. What is read, and how a word names a person, is
    spelt out in the module's header.
    """
    out = []
    # A contract naming the row's cells (D6) reads a row by the one rule of board_rows; without it,
    # a 🔴 in the first cell, the topic in the second, the party in the third — as always.
    columns = regen.SCHEMA.get("status_columns")
    for entity in regen.LAYOUT.folder_entities():
        board = entity / "status.md"
        if not board.is_file():
            continue
        for line in regen.manual_part(read(board)):
            stripped = line.strip()
            if not stripped.startswith("|") or DIVIDER.match(stripped):
                continue
            if columns:
                found = board_rows.blocked_row(stripped, columns)
                if found is None:
                    continue
                topic, party = found
            else:
                row = cells(stripped)
                if len(row) < 3 or BLOCKED_MARK not in row[0]:
                    continue
                topic, party = row[1], row[2]
            # The whole party cell: the report may cut it (status_cell_max_chars), the check does not.
            named = people_named(ctx, party)
            if not named:
                continue
            who = ", ".join(owner_label(p) for p in named)
            out.append(Finding("waiting", entity.name, plain(topic), waiting_owner(named), rel(board),
                               ctx.label("detail_waiting", who=who)))
    for t in live:
        found = waiting_on_our_person(ctx, t, live)
        if found:
            out.append(found)
    return out


def run(ctx: Ctx, all_tasks: list[dict] | None = None) -> list[Finding]:
    """Every finding of the six checks, whoever owns it — each header read once (`read_header`)."""
    global _HEADERS
    if all_tasks is None:
        all_tasks = regen.collect_tasks()
    live = live_tasks(all_tasks)
    _HEADERS = {}
    try:
        found = check_outside(ctx) + check_decisions(ctx, live) + check_duties(ctx) \
            + check_recurring(ctx) + check_unpicked(ctx, live) + check_waiting(ctx, live)
    finally:
        _HEADERS = None
    rank = {c: i for i, c in enumerate(CHECKS)}
    return sorted(found, key=lambda f: (rank[f.check], f.owner, f.path, f.subject))


def for_owner(found: list[Finding], owner: str) -> list[Finding]:
    """One person's findings, with the shared owner's — or everybody's for `all`."""
    if owner == "all":
        return list(found)
    shared = regen.SCHEMA.get("shared_owner")
    keep = {owner} | ({shared} if shared else set())
    return [f for f in found if f.owner in keep]


def counts(found: list[Finding]) -> dict:
    return {c: sum(1 for f in found if f.check == c) for c in CHECKS}


def owner_label(owner: str) -> str:
    return str(regen.OWNER_LABEL.get(owner, owner))


def text_line(ctx: Ctx, f: Finding) -> str:
    return ctx.label("line", check=ctx.label(f"check_{f.check}"), subject=f.subject,
                     title=f.title, owner=owner_label(f.owner), detail=f.detail, path=f.path)


def report_line(ctx: Ctx, f: Finding) -> str:
    """A finding as a line of the daily report, linked from the folder of the report's own
    file (`_today.md`, `regen.today_file()`)."""
    href = regen.link_from(regen.today_file(), regen.REPO_ROOT / f.path)
    return ctx.label("report_line", check=ctx.label(f"check_{f.check}"), subject=f.subject,
                     title=regen.link_text(f.title), href=href, owner=owner_label(f.owner),
                     detail=f.detail)


def section(ctx: Ctx, found: list[Finding], owner: str) -> dict:
    """The daily report's section: this person's findings and the shared owner's, then one
    line counting everybody else's, then whatever the settings could not be read for."""
    mine = for_owner(found, owner)
    lines = [report_line(ctx, f) for f in mine] or [ctx.label("report_empty")]
    others: dict[str, int] = {}
    for f in found:
        if f not in mine:
            others[f.owner] = others.get(f.owner, 0) + 1
    if others:
        who = ", ".join(f"{owner_label(o)} {n}" for o, n in sorted(others.items()))
        lines.append(ctx.label("report_others", n=sum(others.values()), who=who))
    lines += [f"- [!] {problem}" for problem in ctx.problems]
    return {"heading": ctx.label("report_heading"), "lines": lines}


def summary(ctx: Ctx, found: list[Finding]) -> str:
    parts = [ctx.label("summary_part", check=ctx.label(f"check_{c}"), n=n)
             for c, n in counts(found).items()]
    return ctx.label("summary", n=len(found), counts=" · ".join(parts))


# --- the command -----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The six checks of the task registry.")
    parser.add_argument("command", nargs="?", default="list", choices=("list", "signal", "section"))
    parser.add_argument("--check", choices=CHECKS, default=None,
                        help="only the findings of this check (default: all six)")
    parser.add_argument("--owner", default=None,
                        help="whose findings, or `all` (list: default all; signal and section: default "
                             "the person this station names, else all)")
    parser.add_argument("--json", action="store_true", help="list: print the findings as JSON")
    parser.add_argument("--today", type=date.fromisoformat, default=None,
                        help="the day the checks are made on, YYYY-MM-DD (default: today)")
    parser.add_argument("--root", default=None, help="repository root (default: git toplevel, else cwd)")
    parser.add_argument("--schema", default=None,
                        help="path to schema.yaml (default: the one next to this script, else the core's)")
    parser.add_argument("--config", default=None,
                        help="the repository's settings (default: checks.yaml next to this script)")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", newline="\n")
        except (AttributeError, ValueError):
            pass

    try:
        schema = args.schema or (DEFAULT_SCHEMA if DEFAULT_SCHEMA.is_file() else None)
        regen.configure(args.root, schema)
        config_path = Path(args.config) if args.config else None
        if config_path and not config_path.is_absolute():
            config_path = regen.REPO_ROOT / config_path
        config = load_config(config_path)
    except (SystemExit, OSError, KeyError, TypeError, yaml.YAMLError) as exc:
        print(f"checks: cannot load the task contract or the settings — {exc}", file=sys.stderr)
        return 1
    # A task whose header is broken is the generator's and the linter's to report; here it
    # is simply not a task, and its complaint would only bury the findings.
    regen.REPORT_FOR = ()

    ctx = make_ctx(config, args.today or date.today())
    try:
        found = run(ctx)
    except task_header.ContractError as exc:
        # A field validator of the contract that will not load or fails: raised at the first
        # header collect_tasks() judges, so past the loading above — the same one line.
        print(f"checks: cannot load the task contract or the settings — {exc}", file=sys.stderr)
        return 1
    if args.check:
        found = [f for f in found if f.check == args.check]

    owner = args.owner
    if args.command in ("signal", "section") and owner is None:
        try:
            owner, _ = station_identity.resolve_owner(None, regen.SCHEMA, regen.REPO_ROOT)
        except station_identity.StationError:
            owner = None
    owner = owner or "all"
    if owner != "all" and owner not in regen.OWNERS:
        parser.error(f"--owner {owner!r} is not one of {list(regen.OWNERS) + ['all']}")
    mine = for_owner(found, owner)

    if args.command == "section":
        print(json.dumps(section(ctx, found, owner), ensure_ascii=False))
        return 0

    if args.command == "signal":
        by_owner: dict[str, int] = {}
        for f in found:
            by_owner[f.owner] = by_owner.get(f.owner, 0) + 1
        # Flat fields beside the nested ones: the heartbeat fills its detail line from
        # `details` by name, and a template cannot reach into a mapping.
        payload = {
            "value": len(mine),
            "details": {"person": owner, "person_label": owner_label(owner), "total": len(found),
                        **counts(mine), "outside_days": ctx.outside_days,
                        "start_days": ctx.start_days, "problems_count": len(ctx.problems),
                        "by_check": counts(mine), "all_by_check": counts(found),
                        "by_owner": by_owner, "problems": ctx.problems},
            "items": [dict(asdict(f), kind=ctx.label(f"check_{f.check}"),
                           owner_label=owner_label(f.owner)) for f in mine],
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    if args.json:
        print(json.dumps([asdict(f) for f in mine], ensure_ascii=False, indent=2))
        return 0
    if not mine:
        print(ctx.label("none"))
    else:
        print(summary(ctx, mine))
        for f in mine:
            print(text_line(ctx, f))
    for problem in ctx.problems:
        print(f"  [!] {problem}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
