#!/usr/bin/env python3
"""A decision has one home, its file; the register table is a view generated from the files.

    tools/py tools/decisions/decisions.py migrate --registry PATH [--dry-run]
    tools/py tools/decisions/decisions.py view    --registry PATH [--full] [--stdout]
    tools/py tools/decisions/decisions.py view    --all
    tools/py tools/decisions/decisions.py check   --registry PATH
    tools/py tools/decisions/decisions.py check   --all
    tools/py tools/decisions/decisions.py new     --registry PATH --title TITLE --origin KIND [--origin-event REF]
                                                  [--status accepted|proposed]
                                                  [--owner ID] [--date YYYY-MM-DD] [--section NAME=TEXT]...
                                                  [--id ID] [--prefix D]
    tools/py tools/decisions/decisions.py where   --registry PATH ID
    tools/py tools/decisions/decisions.py list    (--registry PATH | --all) [--status binding|carried|open|closed|live|all]
                                                  [--match WORDS] [--since YYYY-MM-DD] [--limit N] [--count] [--lead N]
    tools/py tools/decisions/decisions.py carried [--apply]
    tools/py tools/decisions/decisions.py adopt   --registry PATH [--dry-run]
    tools/py tools/decisions/decisions.py stage                       # the pre-commit hook
    tools/py tools/decisions/decisions.py verify  [--ref REF]

Every command also takes --root ROOT (default: this repository) and --config; those naming
a register take --decisions DIR (default: `decisions/` beside the register's folder) and,
for migrate, --migration.

`migrate` turns a register written as one Markdown table into one file per decision — the
core's header (title, status, date, superseded_by) plus `id` and, for an open decision,
`owner`; one section per column after the date — and rewrites the register as a view: the
hand-written intro from the migration settings, the generated tables between the AUTO
markers, the register's old tail. Nothing is written until every file has been rendered,
read back and turned into a row identical to the one it came from.

`view` regenerates the tables between the markers; `--full` gives the old table's shape
instead (to stdout with `--stdout`). It refuses while the view holds a row no file backs —
a row written by hand into a generated view would be lost — and `adopt` moves such rows
into files. `check` reports what `view` would change, every malformed file and every origin that
is missing or wrong. `list` reads decisions through a filter, one line each — what an agent uses instead of
a whole view, which shows only the accepted decisions that bind today's work (`*_rows_in_view`). `carried`
finds the accepted decisions whose tasks are all done and marks them `implemented_on`. `new` writes a decision file under the next free number, which the
tool of decision numbers gives (tools/decision-number/), with where the decision came from — `origin` from --origin and the
event it rests on, `source_event`, from --origin-event. `where` finds the file of an id. Under
`id_scheme: entity-random` in the settings `new` gives a drawn id instead, `<entity prefix>-D<NNNN>`, under the
prefix of the entity whose `decisions/` the decision goes to; every command reads both shapes whatever the scheme.

With --all, `view` and `check` take every view instead of one: a decisions folder
`<entity>/decisions/` whose view lies at `<entity>/<view>` (`view` in the settings) and holds
the AUTO markers. `stage` is the pre-commit hook's: for every decisions folder the commit
touches it regenerates the view from what the commit holds (the git index — every view and
decision file of it, since a successor named by number may lie in another entity), stages the
views that changed, and regenerates the same views in the working tree for the eye; it never
blocks the commit. `verify` names the views of a commit (HEAD by default) that a regeneration
from that commit would change — what the check of indexes left unrecomputed reads.

A superseded decision names its successor in `superseded_by` by a file name of its own folder
or by a number of the series, which may lie in any entity's folder; a number no decision
file of the series holds is what `check` reports. A decision that stopped holding with nothing to
replace it is `withdrawn`, with the day in `withdrawn_on`.

A decision file is read in the new shape only: the header keys `decided_by`, `origin`, `source_event`,
`implementation`, `implemented_on` and the sections Decision, Reason, Author, Source. A file still in the old shape (Polish
keys and section names, `old_shape` in the settings) is a malformed file: every command that reads it names it and the
command that migrates it, and none passes over it silently.

Exit codes: 0 — done (check: nothing to report); 1 — refused, or check found something;
2 — the command or the settings cannot be used. Description: tools/decisions/README.md.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NUMBER_TOOL = ROOT / "tools" / "decision-number"
# The task registry generator: its git helpers, index snapshot and staging are what `stage` and
# `verify` run on, as for the task registry and the catalogs.
TASKS_TOOL = ROOT / "tools" / "tasks"
DEFAULT_CONFIG = HERE / "config.yaml"
# The length standard of the texts the system writes: its module and its settings.
TEXT_LENGTH = HERE.parent / "context-lint" / "text_length.py"
TEXT_LENGTH_SETTINGS = TEXT_LENGTH.with_name("text_length.yaml")

# The core's four (FOUNDATION.md → Decisions); `withdrawn` — stopped holding, and no decision replaced it.
STATUSES = ("accepted", "proposed", "superseded", "withdrawn")
# The statuses of a decision that no longer holds: the view may leave their rows out (`closed_rows_in_view`).
CLOSED_STATUSES = ("superseded", "withdrawn")
CELL_SPLIT = re.compile(r"(?<!\\)\|")
DIVIDER = re.compile(r"^\|(\s*:?-+:?\s*\|)+\s*$")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# A Markdown link: [label](target "optional title"). Targets here never hold spaces or parentheses.
LINK = re.compile(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(([^()\s]+)((?:\s+\"[^\"]*\")?)\)")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
# The leading bold sentence of a cell, after an optional parenthetical note.
LEAD_BOLD = re.compile(r"\s*(?:\([^)]*\)\s*)?\*\*(.+?)\*\*")
SECTION = re.compile(r"^## (.+?)\s*$")
# A task's id, as `implementation` names the work that carries an accepted decision out.
# Either shape of a task id: `<PREFIX>-<n>` or `<entity prefix>-NNNN`.
# `<entity prefix>-NNNN` — a copy of task_header.ENTITY_RANDOM_SHAPE (tools/tasks/task_header.py); tools/tasks/test_id_alloc.py holds the copies to it.
TASK_REF = re.compile(r"(?:[A-Z][A-Z0-9]*-\d+|[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-\d{4})")
HEADER_ID = re.compile(r"^id:\s*[\"']?([A-Z][A-Z0-9]*-\d+|[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-\d{4})[\"']?\s*$", re.M)
# A decision file's `id` line, read without the rest of the header — the numbers of the series, and a drawn id
# as well: the value is taken whatever its shape.
DECISION_ID_LINE = re.compile(r"^id:[ \t]*[\"']?([^\"'\s]+)[\"']?[ \t]*$", re.M)
# How a new decision gets its id — `id_scheme` in the settings. `sequential` (the default, no key): the next number
# of the repository's one series, `D<n>`. `entity-random`: `<entity prefix>-D<NNNN>`, NNNN drawn from 1000–9999 under the
# prefix of the entity whose `decisions/` the decision goes to (tools/decision-number/, `draw_for`). Both shapes are read
# whatever the scheme.
ID_SCHEMES = ("sequential", "entity-random")
SEQUENTIAL, ENTITY_RANDOM = ID_SCHEMES
# The entity prefix — a copy of task_header.ENTITY_PREFIX_SHAPE (tools/tasks/task_header.py) — and a drawn decision id.
# The tools that read a decision's id without this module carry DRAWN_DECISION_SHAPE as a copy;
# tools/decisions/tests/test_decisions.py holds the copies to it.
ENTITY_PREFIX_SHAPE = r"[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*"
DRAWN_DECISION_SHAPE = r"[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\d{4}"
DRAWN_DIGITS = 4
DRAWN_ID = re.compile(rf"{ENTITY_PREFIX_SHAPE}-[A-Z]+\d{{{DRAWN_DIGITS}}}")
TRANSLIT = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")


class Refused(Exception):
    """The command must not write; the message says why."""


class Unusable(Exception):
    """The command or its settings cannot be used."""


# --- settings ---------------------------------------------------------------------------------

@dataclass
class Settings:
    root: Path
    registry: Path
    decisions: Path
    config: dict
    # The files the series is read from when a successor is named by number — None: the working tree.
    paths: list | None = None
    # {number: [decision files]} of the series, read once, and only when a number has to be resolved.
    held: dict | None = field(default=None, repr=False)

    def series_held(self) -> dict:
        """{number: [decision files holding it]} over every folder of the series — what a successor named by a
        number outside this folder resolves against."""
        if self.held is None:
            self.held = series_numbers(self.root, self.config, self.paths)
        return self.held

    @property
    def columns(self) -> list[str]:
        return list(self.config["columns"])

    @property
    def sections(self) -> list[str]:
        """The section headings of a decision file, in order — one per column of the old table after the date
        (`columns`), which only `migrate`, `adopt` and `view --full` still read as a table."""
        return list(self.config["sections"])

    @property
    def groups(self) -> list[dict]:
        return list(self.config["groups"])

    @property
    def letter(self) -> str:
        """The prefix of the first group — the one a drawn id carries after its entity prefix."""
        return str(self.groups[0]["prefix"])

    @property
    def id_re(self) -> re.Pattern:
        """An id of either shape: a group's prefix and a number (`R7`), or the first group's prefix and
        four digits under an entity prefix. Group 1 is the group's prefix, group 2 the number, as before."""
        prefixes = "|".join(re.escape(g["prefix"]) for g in self.groups)
        drawn = rf"{ENTITY_PREFIX_SHAPE}-(?={re.escape(self.letter)}\d{{{DRAWN_DIGITS}}}(?!\d))"
        return re.compile(rf"(?:{drawn})?({prefixes})(\d+)")

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()

    def schema(self) -> dict:
        path = self.root / self.config.get("schema", "tools/tasks/schema.yaml")
        try:
            return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return {}


def load_config(args) -> tuple[Path, dict]:
    """(the root, the settings) — what every command reads before it knows which register."""
    root = Path(args.root).resolve() if args.root else ROOT
    try:
        config = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise Unusable(f"settings {args.config}: {exc}")
    for key in ("columns", "sections", "groups", "status_labels", "markers", "title_section"):
        if key not in config:
            raise Unusable(f"settings {args.config}: no `{key}`")
    if len(config["sections"]) != len(config["columns"]) - 2:
        raise Unusable(f"settings {args.config}: `sections` names one section for each column of the old table after "
                       "the date")
    return root, config


def load_settings(args) -> Settings:
    root, config = load_config(args)
    if not args.registry:
        raise Unusable("--registry names the view (view and check take --all instead)")
    registry = root / args.registry
    decisions = root / args.decisions if args.decisions else registry.parent.parent / "decisions"
    return Settings(root=root, registry=registry, decisions=decisions, config=config)


# --- text helpers -----------------------------------------------------------------------------

def split_row(line: str) -> list[str] | None:
    s = line.strip()
    if not (s.startswith("|") and s.endswith("|")) or s.endswith("\\|") or len(s) < 2:
        return None
    return [c.strip() for c in CELL_SPLIT.split(s[1:-1])]


def row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def escape_cell(text: str) -> str:
    return CELL_SPLIT.sub(r"\\|", text)


def flatten(text: str) -> str:
    """A section as one table cell: its non-empty lines joined by a space."""
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


def plain(text: str) -> str:
    text = LINK.sub(lambda m: m.group(1), text)
    text = re.sub(r"[*`]", "", text)
    return " ".join(text.split())


def cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = text[:limit]
    if " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:—–-(") + "…"


def title_from(cell: str, limit: int) -> str:
    """The cell's leading bold sentence, or its start when there is none or the bold part is only
    a label ("Reguła:", "Reguła sesji:") — cut at a word."""
    m = LEAD_BOLD.match(cell)
    lead = plain(m.group(1)) if m else ""
    if not lead or lead.endswith(":") or len(lead) < 20:
        lead = plain(cell)
    return cut(lead, limit)


def slugify(text: str, limit: int) -> str:
    s = text.translate(TRANSLIT)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    if len(s) > limit:
        s = s[:limit]
        if "-" in s:
            s = s.rsplit("-", 1)[0]
    return s or "decyzja"


def move_links(text: str, src_dir: str, dst_dir: str) -> str:
    """Rewrite every relative link target written from `src_dir` so it resolves from `dst_dir`
    (both relative to the root). Web addresses, anchors and absolute paths stay as written."""
    if src_dir == dst_dir:
        return text

    def fix(m: re.Match) -> str:
        label, target, title = m.group(1), m.group(2), m.group(3)
        if SCHEME.match(target) or target.startswith(("#", "/")):
            return m.group(0)
        path, sep, anchor = target.partition("#")
        if not path:
            return m.group(0)
        moved = posixpath.relpath(posixpath.normpath(posixpath.join(src_dir, path)), dst_dir)
        if path.endswith("/") and not moved.endswith("/"):
            moved += "/"
        return f"[{label}]({moved}{sep}{anchor}{title})"

    return LINK.sub(fix, text)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def number(decision_id: str) -> int:
    m = re.search(r"\d+$", decision_id)
    return int(m.group(0)) if m else 0


def is_drawn(decision_id: str) -> bool:
    """Whether the id is a drawn one, `<entity prefix>-D<NNNN>`, not a number of the series."""
    return bool(DRAWN_ID.fullmatch(decision_id or ""))


def id_order(decision_id: str) -> tuple:
    """The numbers of the series first, by number; drawn ids after them, by id — they have no order of their own."""
    return (1, 0, decision_id) if is_drawn(decision_id) else (0, number(decision_id), "")


def view_order(d) -> tuple:
    """A view's and a listing's order: the numbers of the series by number, then the drawn ids by date and id — a drawn
    number says nothing of when the decision was taken."""
    return (1, 0, d.date, d.id) if is_drawn(d.id) else (0, number(d.id), "", "")


def id_scheme(config: dict) -> str:
    """The settings' `id_scheme` — `sequential` when absent; any other value is unusable, never read as `sequential`."""
    value = config.get("id_scheme")
    if value in (None, ""):
        return SEQUENTIAL
    if value not in ID_SCHEMES:
        raise Unusable(f"settings: `id_scheme: {value}` is not one of {', '.join(ID_SCHEMES)}")
    return str(value)


def as_day(value) -> str:
    """A header's day as YYYY-MM-DD — YAML reads an unquoted one as a date — or the text as written."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value or "").strip()


# --- decision files ---------------------------------------------------------------------------

@dataclass
class Decision:
    id: str
    title: str
    status: str
    date: str
    sections: dict
    owner: str = ""
    # The decisions that replaced it: a file name of its own folder without .md, or a number of the series, which
    # may lie in any entity's folder.
    superseded_by: list = field(default_factory=list)
    # The day a withdrawn decision stopped holding, YYYY-MM-DD — withdrawn: nothing replaced it.
    withdrawn_on: str = ""
    # Who decided it — the station's person when it became accepted, or whom --decided-by names; `owner` stays
    # the person who was to decide it.
    decided_by: str = ""
    # What carries an accepted decision, and nothing else does: the tasks that carry it out, by id
    # (`carry --by`), or why it needs none — a standing rule, say (`carry --none`).
    implementation: str = ""
    # The day an accepted decision was carried out: every task `implementation` names is done (`carried --apply` writes
    # it). The view an agent reads leaves such a decision out — the mechanism that carries it out says it.
    implemented_on: str = ""
    # Where it came from: `origin` — one of `origin.kinds` in the settings (incident, measurement,
    # direction) — and `source_event`, the event it rests on: an entry of the events ledger, a task's or an OS
    # task's id, or a file of the repository. Written by `new`, checked by `check`; older files are not filled in.
    origin: str = ""
    source_event: str = ""
    path: Path | None = None
    problems: list = field(default_factory=list)


def render_decision(d: Decision, sections: list[str]) -> str:
    out = ["---", f"id: {d.id}", f"title: {json.dumps(d.title, ensure_ascii=False)}",
           f"status: {d.status}", f"date: {d.date}"]
    if d.owner:
        out.append(f"owner: {d.owner}")
    if d.decided_by:
        out.append(f"decided_by: {d.decided_by}")
    if d.origin:
        out.append(f"origin: {d.origin}")
    if d.source_event:
        out.append(f"source_event: {json.dumps(d.source_event, ensure_ascii=False)}")
    if d.implementation:
        out.append(f"implementation: {json.dumps(d.implementation, ensure_ascii=False)}")
    if d.implemented_on:
        out.append(f"implemented_on: {d.implemented_on}")
    if d.superseded_by:
        by = d.superseded_by
        out.append("superseded_by: " + (by[0] if len(by) == 1 else "[" + ", ".join(by) + "]"))
    if d.withdrawn_on:
        out.append(f"withdrawn_on: {d.withdrawn_on}")
    out.append("---")
    for name in sections + [s for s in d.sections if s not in sections]:
        out += ["", f"## {name}"]
        text = d.sections.get(name, "")
        if text:
            out += ["", text]
    return "\n".join(out) + "\n"


def parse_decision(text: str, path: Path | None, settings: Settings) -> Decision:
    d = Decision(id="", title="", status="", date="", sections={}, path=path)
    if not text.startswith("---\n"):
        d.problems.append("no header")
        return d
    end = text.find("\n---\n", 3)
    if end < 0:
        d.problems.append("header not closed")
        return d
    try:
        header = yaml.safe_load(text[4:end]) or {}
    except yaml.YAMLError as exc:
        d.problems.append(f"header does not parse: {str(exc).splitlines()[0]}")
        return d
    if not isinstance(header, dict):
        d.problems.append("header is not a mapping")
        return d
    d.id = str(header.get("id") or "")
    d.title = str(header.get("title") or "")
    d.status = str(header.get("status") or "")
    d.date = str(header.get("date") or "")
    d.owner = str(header.get("owner") or "")
    d.decided_by = str(header.get("decided_by") or "")
    d.implementation = str(header.get("implementation") or "")
    d.implemented_on = as_day(header.get("implemented_on"))
    d.origin = str(header.get("origin") or "")
    d.source_event = str(header.get("source_event") or "")
    by = header.get("superseded_by")
    d.superseded_by = [str(x) for x in by] if isinstance(by, list) else ([str(by)] if by else [])
    d.withdrawn_on = as_day(header.get("withdrawn_on"))
    current, buf = None, {}
    for line in text[end + 5:].split("\n"):
        m = SECTION.match(line)
        if m:
            current = m.group(1)
            if current in buf:
                d.problems.append(f"section `{current}` twice")
            buf[current] = []
            continue
        if current is None:
            if line.strip():
                d.problems.append("text before the first section")
            continue
        buf[current].append(line)
    d.sections = {k: "\n".join(v).strip() for k, v in buf.items()}
    old = old_shape_problem(header, d.sections, path, settings)
    if old:
        d.problems.append(old)
    for key in ("id", "title", "status", "date"):
        if not getattr(d, key):
            d.problems.append(f"no `{key}`")
    if d.id and not settings.id_re.fullmatch(d.id):
        d.problems.append(f"id `{d.id}` is not a known prefix and a number")
    if d.status and d.status not in STATUSES:
        d.problems.append(f"status `{d.status}` is not one of {', '.join(STATUSES)}")
    if d.date and not ISO_DATE.fullmatch(d.date):
        d.problems.append(f"date `{d.date}` is not YYYY-MM-DD")
    if d.status == "superseded" and not d.superseded_by:
        d.problems.append("superseded without superseded_by")
    if d.status == "withdrawn" and not d.withdrawn_on:
        d.problems.append("withdrawn without withdrawn_on")
    if d.withdrawn_on and not ISO_DATE.fullmatch(d.withdrawn_on):
        d.problems.append(f"withdrawn_on `{d.withdrawn_on}` is not YYYY-MM-DD")
    if d.implemented_on and not ISO_DATE.fullmatch(d.implemented_on):
        d.problems.append(f"implemented_on `{d.implemented_on}` is not YYYY-MM-DD")
    if d.implemented_on and d.status != "accepted":
        d.problems.append("implemented_on on a decision that is not accepted")
    title_section = settings.config["title_section"]
    if not d.sections.get(title_section) and not (old and title_section not in d.sections):
        d.problems.append(f"no `{title_section}` section")
    return d


def old_shape_names(config: dict) -> dict:
    """The names a decision file had before the third round of English names: `header_keys` and `sections`
    map each old name to its new one, `origin_kinds` the old kinds of `origin`, `migration` is the command that moves a
    file to the new shape (`{path}` — the file). Only the check for the old shape reads them: the tool reads and writes
    the new names alone."""
    old = config.get("old_shape") or {}
    return {"header_keys": dict(old.get("header_keys") or {}), "sections": dict(old.get("sections") or {}),
            "origin_kinds": dict(old.get("origin_kinds") or {}), "migration": str(old.get("migration") or "")}


def old_shape_problem(header: dict, sections: dict, path: Path | None, settings: Settings) -> str:
    """What says a decision file is still in the old shape — Polish header keys or section names — and the command that
    moves it to the new one; "" for a file in the new shape. A file in the old shape is reported, never read as if it
    were in the new one and never passed over: a view that dropped it would hide a decision."""
    old = old_shape_names(settings.config)
    keys = [f"`{k}` (now `{v}`)" for k, v in old["header_keys"].items() if k in header]
    names = [f"`{k}` (now `{v}`)" for k, v in old["sections"].items() if k in sections]
    if not (keys or names):
        return ""
    shown = "<file>"
    if path is not None:
        try:
            shown = settings.rel(path)
        except ValueError:
            shown = str(path)
    parts = []
    if keys:
        parts.append("header key " + ", ".join(keys))
    if names:
        parts.append("section " + ", ".join(names))
    command = old["migration"].format(path=shown) if old["migration"] else "(the settings name no migration command)"
    return f"old shape — {'; '.join(parts)}; migrate it: {command}"


def load_decisions(settings: Settings) -> tuple[list[Decision], list[str]]:
    """(the decision files of one folder, what is wrong with them). A successor named by a file name must name a
    file of this folder; one named by a number is not judged here — the series is one for the whole repository, so a
    number another entity holds is resolved by `check` over every folder of the series, while a folder's view
    is regenerated from that folder alone, inside a snapshot of the git index too."""
    decisions, problems = [], []
    if settings.decisions.is_dir():
        for path in sorted(settings.decisions.glob("*.md")):
            if path.name.startswith("_"):
                continue
            d = parse_decision(path.read_text(encoding="utf-8"), path, settings)
            decisions.append(d)
            problems += [f"{settings.rel(path)}: {p}" for p in d.problems]
    seen, stems = {}, {d.path.stem for d in decisions}
    for d in decisions:
        if d.id and d.id in seen:
            problems.append(f"{settings.rel(d.path)}: id {d.id} also in {settings.rel(seen[d.id].path)}")
        seen.setdefault(d.id, d)
        for stem in d.superseded_by:
            if stem not in stems and not settings.id_re.fullmatch(stem):
                problems.append(f"{settings.rel(d.path)}: superseded_by `{stem}` names no file in "
                                f"{settings.rel(settings.decisions)}")
    return decisions, problems


def unresolved_successors(decisions: list[Decision], settings: Settings) -> list[str]:
    """A successor named by a number that neither this folder nor any other folder of the series holds —
    what `check` adds to the problems of `load_decisions`."""
    stems, ids = {d.path.stem for d in decisions}, {d.id for d in decisions}
    problems = []
    for d in decisions:
        for successor in d.superseded_by:
            if successor in stems or successor in ids or not settings.id_re.fullmatch(successor):
                continue
            if not settings.series_held().get(successor):
                problems.append(f"{settings.rel(d.path)}: superseded_by `{successor}` names no decision of the series")
    return problems


# --- rows of the old table --------------------------------------------------------------------

def read_table(text: str, columns: list[str]) -> tuple[list[str], list[tuple[int, str, list]], list[str]]:
    """(lines before the header row, (line number, line, cells) of every row, lines after the
    last row). Blank lines inside the table are skipped when a row follows them."""
    lines = text.split("\n")
    header = row(columns)
    h = next((i for i, line in enumerate(lines) if line.strip() == header), None)
    if h is None:
        raise Refused(f"no header row {header!r} — the register is not a table in this shape")
    if h + 1 >= len(lines) or not DIVIDER.match(lines[h + 1].strip()):
        raise Refused("the header row has no divider under it")
    rows, last, i = [], h + 1, h + 2
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("|"):
            rows.append((i + 1, line, split_row(line)))
            last, i = i, i + 1
            continue
        if not line.strip():
            j = i
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].strip().startswith("|"):
                i = j
                continue
        break
    return lines[:h], rows, lines[last + 1:]


def owner_named_in(text: str, schema: dict) -> str:
    """The first owner the text names — by id or by label, ignoring case (tools/tasks/checks.py)."""
    names = {}
    for owner in schema.get("owners") or []:
        names[str(owner).lower()] = str(owner)
        label = (schema.get("owner_labels") or {}).get(owner)
        if label:
            names[str(label).lower()] = str(owner)
    best = None
    for name, owner in names.items():
        m = re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), owner)
    return best[1] if best else ""


def owner_of_row(cell: str, settings: Settings, schema: dict) -> str:
    pattern = settings.config.get("owner_pattern")
    if pattern:
        m = re.search(pattern, cell)
        if m and m.groups():
            found = owner_named_in(m.group(1), schema)
            if found:
                return found
    return owner_named_in(cell, schema) or str(schema.get("default_owner") or "")


def flags(cells: list[str], line: str, settings: Settings) -> tuple[bool, bool]:
    """(open, closed) by the patterns of the settings — the reading of tools/tasks/checks.py."""
    cfg = settings.config
    closed = bool(cfg.get("closed_pattern") and re.search(cfg["closed_pattern"], line))
    col = settings.columns.index(cfg["open_column"]) if cfg.get("open_column") else None
    is_open = bool(col is not None and cfg.get("open_pattern")
                   and re.search(cfg["open_pattern"], cells[col]) and not closed)
    return is_open, closed


def decision_from_row(cells: list[str], settings: Settings, src_dir: str, dst_dir: str) -> Decision:
    cfg = settings.config
    sections = {name: move_links(cells[i + 2], src_dir, dst_dir) for i, name in enumerate(settings.sections)}
    title = title_from(cells[2 + settings.sections.index(cfg["title_section"])], int(cfg.get("title_max_chars", 150)))
    return Decision(id=cells[0], title=title, status="accepted", date=cells[1], sections=sections)


def full_row(d: Decision, settings: Settings, src_dir: str, dst_dir: str) -> str:
    cells = [d.id, d.date] + [escape_cell(move_links(flatten(d.sections.get(name, "")), src_dir, dst_dir))
                              for name in settings.sections]
    return row(cells)


def check_rows(rows, settings: Settings) -> list[str]:
    problems, seen = [], set()
    for line_no, line, cells in rows:
        if cells is None or len(cells) != len(settings.columns):
            problems.append(f"line {line_no}: {0 if cells is None else len(cells)} cells, "
                            f"not {len(settings.columns)}")
            continue
        if not settings.id_re.fullmatch(cells[0]):
            problems.append(f"line {line_no}: id `{cells[0]}` is not a known prefix and a number")
        elif cells[0] in seen:
            problems.append(f"line {line_no}: id {cells[0]} twice")
        seen.add(cells[0])
        if not ISO_DATE.fullmatch(cells[1]):
            problems.append(f"line {line_no}: date `{cells[1]}` is not YYYY-MM-DD")
    return problems


def assign_slugs(decisions: list[Decision], taken: set[str], settings: Settings) -> None:
    limit = int(settings.config.get("slug_max_chars", 60))
    for d in sorted(decisions, key=lambda x: (group_index(x.id, settings), id_order(x.id))):
        slug = slugify(d.title, limit)
        if slug in taken:
            slug = f"{slug}-{d.id.lower()}"
        taken.add(slug)
        d.path = settings.decisions / f"{slug}.md"


def group_index(decision_id: str, settings: Settings) -> int:
    m = settings.id_re.fullmatch(decision_id)
    prefixes = [g["prefix"] for g in settings.groups]
    return prefixes.index(m.group(1)) if m else len(prefixes)


# --- the view ---------------------------------------------------------------------------------

def owner_label(owner: str, schema: dict) -> str:
    return str((schema.get("owner_labels") or {}).get(owner) or owner or "—")


def link_to(target: Path, settings: Settings) -> str:
    return posixpath.relpath(settings.rel(target), settings.rel(settings.registry.parent))


def status_label(d: Decision, labels: dict, schema: dict, by: str) -> str:
    """A decision's status as the view and the series register word it (`status_labels` in the settings); `by` —
    the successors of a superseded one, as the caller shows them."""
    if d.status == "proposed":
        return labels["proposed"].format(owner=owner_label(d.owner, schema))
    if d.status == "superseded":
        return labels["superseded"].format(by=by)
    if d.status == "withdrawn":
        return str(labels.get("withdrawn") or "withdrawn {on}").format(on=d.withdrawn_on)
    return labels.get(d.status, d.status)


def successor_link(name: str, by_stem: dict, by_id: dict, settings: Settings) -> str:
    """A successor in the view: a link to its file — a file name of this folder, a number this folder holds, or a
    number another folder of the series holds — or the name as written when no single file holds it."""
    target = by_stem.get(name) or (by_id.get(name) if settings.id_re.fullmatch(name) else None)
    if target is not None:
        return f"[{target.id}]({link_to(target.path, settings)})"
    if settings.id_re.fullmatch(name):
        files = settings.series_held().get(name) or []
        if len(files) == 1:
            return f"[{name}]({link_to(files[0], settings)})"
    return name


def render_region(decisions: list[Decision], settings: Settings) -> str:
    cfg, schema = settings.config, settings.schema()
    start, end = cfg["markers"]
    by_stem = {d.path.stem: d for d in decisions}
    by_id = {}
    for d in decisions:
        by_id.setdefault(d.id, d)
    labels = cfg["status_labels"]
    # The view an agent reads shows the accepted decisions that bind today's work, however old.
    # Left out, each by its own setting: the decisions that no longer hold (superseded, withdrawn), the open ones —
    # nobody accepted them, a person looks at them — and the accepted ones already carried out (`implemented_on`). Their
    # files and the series register keep them; `list` prints them. A settings file without a key keeps those rows.
    hide = {"closed": cfg.get("closed_rows_in_view") is False, "open": cfg.get("open_rows_in_view") is False,
            "carried": cfg.get("carried_rows_in_view") is False}

    def left_out(d: Decision) -> str:
        if d.status in CLOSED_STATUSES:
            return d.status if hide["closed"] else ""
        if d.status == "proposed":
            return "open" if hide["open"] else ""
        return "carried" if d.implemented_on and hide["carried"] else ""

    out = [start]
    for g in settings.groups:
        members = sorted((d for d in decisions if (m := settings.id_re.fullmatch(d.id)) and m.group(1) == g["prefix"]),
                         key=view_order)
        if not members:
            continue
        closed = [d for d in members if left_out(d)]
        members = [d for d in members if d not in closed]
        out += ["", f"## {g['heading']}", ""]
        if g.get("note"):
            out += [g["note"], ""]
        out += [row(["#", settings.columns[1], cfg.get("status_column", "Stan"), g["column"]]), "|---|---|---|---|"]
        for d in members:
            by = ", ".join(successor_link(s, by_stem, by_id, settings) for s in d.superseded_by) \
                if d.status == "superseded" else ""
            status = status_label(d, labels, schema, by)
            title = escape_cell(d.title.replace("[", "\\[").replace("]", "\\]"))
            out.append(row([d.id, d.date, status, f"[{title}]({link_to(d.path, settings)})"]))
        if closed:
            counts = {k: sum(1 for d in closed if left_out(d) == k) for k in (*CLOSED_STATUSES, "open", "carried")}
            out += ["", str(cfg["closed_note"]).format(registry=settings.rel(settings.registry), **counts)]
    out += ["", end]
    return "\n".join(out)


def render_full(decisions: list[Decision], settings: Settings) -> str:
    src, dst = settings.rel(settings.decisions), settings.rel(settings.registry.parent)
    ordered = sorted(decisions, key=lambda d: (group_index(d.id, settings), view_order(d)))
    lines = [row(settings.columns), "|" + "---|" * len(settings.columns)]
    lines += [full_row(d, settings, src, dst) for d in ordered]
    return "\n".join(lines) + "\n"


def region_bounds(text: str, settings: Settings) -> tuple[int, int] | None:
    start, end = settings.config["markers"]
    s, e = text.find(start), text.find(end)
    if s < 0 or e < 0 or e < s or text.count(start) != 1 or text.count(end) != 1:
        return None
    return s, e + len(end)


def linked_file(cell: str, settings: Settings) -> Path | None:
    """The file a view's title cell links to, resolved from the view's folder; None for no relative link."""
    m = LINK.search(cell)
    if not m or SCHEME.match(m.group(2)) or m.group(2).startswith(("#", "/")):
        return None
    return (settings.registry.parent / m.group(2).partition("#")[0]).resolve()


def foreign_rows(text: str, decisions: list[Decision], settings: Settings) -> tuple[list[str], list[list[str]]]:
    """Rows of the view no file backs: (descriptions, cells of those in the old table's shape). A generated row
    whose number no file holds, but whose title links to a decision file, is backed by that file: the file was
    renumbered (the git synchronisation rewrites its `id` and leaves the generated rows alone), and the row
    comes back regenerated under the new number."""
    backed = {d.id for d in decisions}
    files = {d.path.resolve() for d in decisions if d.path}
    described, adoptable = [], []
    for no, line in enumerate(text.split("\n"), 1):
        cells = split_row(line)
        if not cells or not settings.id_re.fullmatch(cells[0]):
            continue
        if len(cells) == len(settings.columns):
            described.append(f"line {no}: row {cells[0]} in the old table's shape — written by hand")
            if cells[0] not in backed:
                adoptable.append(cells)
        elif cells[0] not in backed and linked_file(cells[-1], settings) not in files:
            described.append(f"line {no}: row {cells[0]} has no decision file")
    return described, adoptable


def compose_view(text: str, decisions: list[Decision], settings: Settings) -> str:
    bounds = region_bounds(text, settings)
    if bounds is None:
        raise Refused(f"{settings.rel(settings.registry)} has no single pair of AUTO markers — "
                      "it is not a generated view yet (migrate first)")
    return text[:bounds[0]] + render_region(decisions, settings) + text[bounds[1]:]


def regenerated(settings: Settings) -> tuple[str, str] | None:
    """(the view as it stands, the view regenerated from the files), or None for a file that is no generated
    view (a register not migrated yet). Refused, as `view` refuses, when a decision file is malformed or the view
    holds a row no file backs — regenerating would lose that row."""
    text = settings.registry.read_text(encoding="utf-8")
    if region_bounds(text, settings) is None:
        return None
    decisions, problems = load_decisions(settings)
    if problems:
        raise Refused("decision files are malformed — fix them first:\n  " + "\n  ".join(problems))
    foreign, _ = foreign_rows(text, decisions, settings)
    if foreign:
        raise Refused("the view holds rows no decision file backs — `adopt` moves rows in the old "
                      "table's shape into files; anything else goes to a file by hand:\n  " + "\n  ".join(foreign))
    return text, compose_view(text, decisions, settings)


# --- every view: found from the decisions folders ---------------------------------------------

def say(message: str) -> None:
    print(message, file=sys.stderr)


def check_title_length(title: str) -> None:
    """The title of a new decision stays within the length standard: over the
    limit it is refused where the variant blocks (`a`, `b`) and only said under `report`, and
    nothing is written either way before this returns. No standard beside the tool, or one that
    does not load, leaves the title as it is — the linter (check #34) is the other net."""
    try:
        spec = importlib.util.spec_from_file_location("decisions_text_length", TEXT_LENGTH)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        settings = module.read_settings(str(TEXT_LENGTH_SETTINGS))
    except Exception:   # noqa: BLE001 — no standard here is no reason to refuse a decision
        return
    limit = settings.limit(module.DECISION_TITLE)
    if len(title) <= limit:
        return
    text = (f"the title is {len(title)} characters and the limit is {limit} — shorten it to a headline; "
            "the reasoning belongs under `Decision`")
    if settings.variant == "report":
        say(f"warning: {text}")
        return
    raise Unusable(text)


def view_setting(config: dict) -> str:
    view = str(config.get("view") or "")
    if not view or view.startswith("/") or ".." in view.split("/"):
        raise Unusable("settings: `view` names where a decisions folder's view lies, relative to its entity")
    return view


def is_decision_path(path: str) -> bool:
    """A file a decisions folder holds — `<entity>/decisions/<name>.md`; `_` files aside, as load_decisions."""
    parts = path.split("/")
    return len(parts) >= 2 and parts[-2] == "decisions" and parts[-1].endswith(".md") and not parts[-1].startswith("_")


def views_in(touched, present, config: dict) -> list[tuple[str, str]]:
    """(view, decisions folder) for every folder `touched` names — by one of its decision files or by its view —
    that holds decision files among `present` and has its view at `<entity>/<view>` among them too. A folder with
    no view beside it (a tool folder named `decisions`, the example entity, decisions nobody tabulates) is no
    register and is left alone."""
    view = view_setting(config)
    present = set(present)
    held = {posixpath.dirname(p) for p in present if is_decision_path(p)}
    folders = set()
    for p in touched:
        if is_decision_path(p):
            folders.add(posixpath.dirname(p))
        elif p == view or p.endswith("/" + view):
            folders.add(posixpath.join(p[:-len(view)].rstrip("/"), "decisions"))
    found = []
    for folder in sorted(folders & held):
        path = posixpath.join(posixpath.dirname(folder), view)
        if path in present:
            found.append((path, folder))
    return found


# --- the series register: every decision of the repository in one generated file ------------

def series_setting(config: dict) -> str | None:
    """The series register's path from the root, or None when the settings name none."""
    path = str(config.get("series_register") or "")
    if not path:
        return None
    if path.startswith("/") or ".." in path.split("/"):
        raise Unusable("settings: `series_register` is a path inside the repository, from its root")
    return path


def series_members(root: Path, config: dict, paths) -> list[tuple[str, Settings, list]]:
    """(entity, settings, decisions) for every generated view among `paths` — the folders the series counts."""
    out = []
    for view, folder in views_in(paths, paths, config):
        settings = Settings(root=root, registry=root / view, decisions=root / folder, config=config)
        if region_bounds(settings.registry.read_text(encoding="utf-8"), settings) is None:
            continue  # a register not migrated yet: a table, not a view
        decisions, problems = load_decisions(settings)
        if problems:
            raise Refused(f"{view}: decision files are malformed — fix them first:\n  " + "\n  ".join(problems))
        out.append((posixpath.basename(posixpath.dirname(folder)), settings, decisions))
    return out


def render_series(root: Path, config: dict, paths, current: str) -> str:
    """The series register's text: the hand-written part of `current` kept, the generated part rebuilt — a row
    per decision of every view, with its number, date, entity, status and title linking to its file. The git
    synchronisation and the tool of decision numbers read these rows as the one register of the series,
    so a decision of the company and one of a department never hold the same number unnoticed."""
    rel = series_setting(config)
    series = Settings(root=root, registry=root / rel, decisions=(root / rel).parent, config=config)
    members = series_members(root, config, paths)
    held: dict = {}
    for _, settings, decisions in members:
        for d in decisions:
            held.setdefault(d.id, []).append(settings.rel(d.path))
    twice = {k: v for k, v in held.items() if len(v) > 1}
    if twice:
        raise Refused("one number in two decision files — the git synchronisation renumbers such a pair:\n  "
                      + "\n  ".join(f"{k}: {', '.join(v)}" for k, v in sorted(twice.items())))
    labels, schema = config["status_labels"], series.schema()
    everything = [(entity, d) for entity, _, decisions in members for d in decisions]
    by_stem = {(d.path.parent, d.path.stem): d for _, d in everything}
    start, end = config["markers"]
    out = [start]
    for g in series.groups:
        rows = sorted(((e, d) for e, d in everything
                       if (m := series.id_re.fullmatch(d.id)) and m.group(1) == g["prefix"]),
                      key=lambda pair: view_order(pair[1]))
        if not rows:
            continue
        out += ["", f"## {g['heading']}", ""]
        out += [row(["#", series.columns[1], config.get("series_entity_column", "Encja"),
                     config.get("status_column", "Stan"), g["column"]]), "|---|---|---|---|---|"]
        for entity, d in rows:
            # A successor's number: a file name of the decision's own folder gives that file's id, a number is itself.
            by = ", ".join(by_stem[(d.path.parent, x)].id if (d.path.parent, x) in by_stem else x
                           for x in d.superseded_by) if d.status == "superseded" else ""
            status = status_label(d, labels, schema, by)
            title = escape_cell(d.title.replace("[", "\\[").replace("]", "\\]"))
            out.append(row([d.id, d.date, entity, status, f"[{title}]({link_to(d.path, series)})"]))
    out += ["", end]
    region = "\n".join(out)
    bounds = region_bounds(current, series) if current else None
    if bounds is None:
        head = str(config.get("series_intro") or "").rstrip("\n")
        return f"{head}\n\n{region}\n"
    s, e = bounds
    return current[:s] + region + current[e:]


def regenerate_series(root: Path, config: dict, write: bool = True) -> tuple[str, bool] | None:
    """(the register's path, whether it changed) — None when the settings name no series register."""
    rel = series_setting(config)
    if rel is None:
        return None
    paths = working_paths(root, config)
    if not series_members(root, config, paths):
        return None
    path = root / rel
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    new = render_series(root, config, paths, current)
    if write and new != current:
        write_text(path, new)
    return rel, new != current


def series_ids(root: Path, config: dict) -> dict[str, str]:
    """{number: file} of every decision file of every view in the working tree — what `new` checks a number against
    before it writes, so a number held by another entity's file is refused even when the series register is behind."""
    held = {}
    paths = working_paths(root, config)
    for view, folder in views_in(paths, paths, config):
        settings = Settings(root=root, registry=root / view, decisions=root / folder, config=config)
        decisions, _ = load_decisions(settings)
        for d in decisions:
            if d.id:
                held.setdefault(d.id, settings.rel(d.path))
    return held


def series_numbers(root: Path, config: dict, paths=None) -> dict[str, list[Path]]:
    """{number: [decision files holding it]} over every folder of the series — a decisions folder whose generated
    view lies at `view`, the folders the series register counts — among `paths` (default: the working tree). Only the
    `id` line of each header is read, without the checks of `load_decisions`: a successor named by a number is
    resolved here, over the whole repository, while one folder's decisions are loaded alone."""
    try:
        paths = working_paths(root, config) if paths is None else list(paths)
        found = views_in(paths, paths, config)
    except Unusable:
        return {}
    held: dict = {}
    for view, folder in found:
        settings = Settings(root=root, registry=root / view, decisions=root / folder, config=config)
        try:
            if region_bounds(settings.registry.read_text(encoding="utf-8"), settings) is None:
                continue  # a register not migrated yet: a table, not a view, and not counted by the series
        except (OSError, UnicodeDecodeError):
            continue
        for path in sorted(settings.decisions.glob("*.md")):
            if path.name.startswith("_"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            end = text.find("\n---\n", 3)
            m = DECISION_ID_LINE.search(text[4:end]) if text.startswith("---\n") and end > 0 else None
            if m:
                held.setdefault(m.group(1), []).append(path)
    return held


def cmd_carry(args, root: Path, config: dict) -> int:
    """Say in an accepted decision's header what carries it — the tasks that carry it out (`--by`), or
    why it needs none (`--none`). That field alone carries an accepted decision; a link to it carries nothing,
    so the check of accepted decisions nothing carries (tools/tasks/checks.py) reads it and nothing else.
    The decision is found by its number among every view's decisions folder; the header gets one line, replacing
    the one it had, and the rest of the file stays as it is."""
    reason = " ".join(str(args.none or "").split())
    by = list(dict.fromkeys(x.strip() for item in (args.by or []) for x in item.split(",") if x.strip()))
    if bool(reason) == bool(by):
        raise Unusable("say what carries the decision: --by <task ids>, or --none \"<why it needs none>\"")
    if by:
        bad = [x for x in by if not TASK_REF.fullmatch(x)]
        if bad:
            raise Unusable(f"--by takes the ids of tasks (REPO-123), not {', '.join(bad)}")
        missing = [x for x in by if x not in carrier_ids(root, config)]
        if missing:
            raise Refused(f"no task, live or archived, holds {', '.join(missing)}")
        value = ", ".join(by)
    else:
        if carried_by(reason) is not None:
            raise Unusable("--none takes why the decision needs no task, in words; a task's id goes to --by")
        value = reason
    paths = working_paths(root, config)
    found = []
    for view, folder in views_in(paths, paths, config):
        settings = Settings(root=root, registry=root / view, decisions=root / folder, config=config)
        decisions, _ = load_decisions(settings)
        found += [(settings, d) for d in decisions if d.id == args.id]
    if not found:
        raise Refused(f"no decision file holds {args.id}")
    if len(found) > 1:
        raise Refused(f"{args.id} is held by {len(found)} files — the series register refuses that; renumber first")
    settings, d = found[0]
    if d.status != "accepted":
        raise Refused(f"{args.id} is {d.status} — only an accepted decision is carried or not")
    text = d.path.read_text(encoding="utf-8")
    end = text.find("\n---\n", 3)
    head = [line for line in text[4:end].split("\n") if not line.startswith("implementation:")]
    head.append(f"implementation: {json.dumps(value, ensure_ascii=False)}")
    new = "---\n" + "\n".join(head) + text[end:]
    if parse_decision(new, d.path, settings).problems:
        raise Refused(f"{settings.rel(d.path)} would not read back — left as it was")
    write_text(d.path, new)
    was = f" (was: {d.implementation})" if d.implementation else ""
    print(f"{args.id} carried by {value}: {settings.rel(d.path)}{was}" if by
          else f"{args.id} needs no task: {settings.rel(d.path)}{was}")
    return 0


def cmd_decided_by(args, root: Path, config: dict) -> int:
    """How many accepted decisions name who decided them (`decided_by`), and how many of those somebody other than
    the person who was to decide them (`owner`) decided — per that person. Information, not a
    signal to fix: a partner deciding in the other's stead is how a two-person company works."""
    paths = working_paths(root, config)
    named, other = 0, {}
    for view, folder in views_in(paths, paths, config):
        settings = Settings(root=root, registry=root / view, decisions=root / folder, config=config)
        decisions, _ = load_decisions(settings)
        for d in decisions:
            if d.status != "accepted" or not d.decided_by or (args.since and d.date < args.since):
                continue
            named += 1
            if d.owner and d.owner != d.decided_by:
                other.setdefault(d.owner, []).append((d.id, d.decided_by))
    if args.json:
        print(json.dumps({"named": named, "other": sum(len(v) for v in other.values()),
                          "by_owner": {k: [{"id": i, "decided_by": r} for i, r in v] for k, v in sorted(other.items())}},
                         ensure_ascii=False))
        return 0
    print(f"accepted decisions naming who decided them: {named}")
    print(f"decided by somebody other than the person who was to decide: {sum(len(v) for v in other.values())}")
    for owner, items in sorted(other.items()):
        print(f"  {owner}: {len(items)} — " + ", ".join(f"{i} ({r})" for i, r in items))
    return 0


def cmd_series(args, root: Path, config: dict) -> int:
    """Regenerate the series register — or, with --check, say whether it is in step with the decision files."""
    if series_setting(config) is None:
        raise Unusable("settings: no `series_register`")
    done = regenerate_series(root, config, write=not args.check)
    if done is None:
        print("no decision views — no series register to keep")
        return 0
    rel, changed = done
    if args.check:
        print(f"{rel}: the series register differs from the decision files — run `series`" if changed
              else f"series register up to date: {rel}")
        return 1 if changed else 0
    print(f"series register regenerated: {rel}" if changed else f"series register up to date: {rel}")
    return 0


def listed_files(root: Path) -> list[str]:
    """The working tree's files from the root — git's list, tracked and untracked with the ignored left out, when the
    root is a repository; a walk otherwise."""
    try:
        listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                capture_output=True, check=True).stdout.decode("utf-8", "surrogateescape").split("\0")
    except (OSError, subprocess.CalledProcessError):
        listed = []
        for folder, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            listed += [Path(folder, f).relative_to(root).as_posix() for f in filenames]
    return [p for p in listed if p]


def working_paths(root: Path, config: dict) -> list[str]:
    """The working tree's files that can be decision files or views."""
    view = view_setting(config)
    return [p for p in listed_files(root) if (is_decision_path(p) or p == view or p.endswith("/" + view))
            and (root / p).is_file()]


def carried_by(value: str) -> list[str] | None:
    """The tasks and OS tasks an accepted decision's `implementation` names — None when it holds, instead, why the decision
    needs none."""
    parts = [p.strip() for p in str(value or "").split(",")]
    return parts if parts and all(TASK_REF.fullmatch(p) for p in parts) else None


def carrier_ids(root: Path, config: dict) -> set[str]:
    """The id of every task in the working tree, live and archived: a Markdown file in a folder that
    `carrier_folders` names, or in that folder's `_archive/`."""
    return set(carrier_states(root, config))


_CARRIER_STATES: dict = {}


def carrier_states(root: Path, config: dict) -> dict[str, dict]:
    """{id: {"status": the header's status, "closed": its day or "", "archived": in `_archive/`}} for every task and OS
    task, as `carrier_ids` finds them — what says whether a decision has been carried out. Read once per
    root and settings."""
    key = (str(root.resolve()), json.dumps(config.get("carrier_folders"), sort_keys=True))
    if key in _CARRIER_STATES:
        return _CARRIER_STATES[key]
    names = set(config.get("carrier_folders") or ["tasks"])
    ids: dict[str, dict] = {}
    for p in listed_files(root):
        parts = p.split("/")
        if not p.endswith(".md") or len(parts) < 2 or parts[-1].startswith("_"):
            continue
        folder = parts[-3] if parts[-2] == "_archive" and len(parts) >= 3 else parts[-2]
        if folder not in names:
            continue
        try:
            with open(root / p, encoding="utf-8") as fh:
                head = fh.read(4000)
        except (OSError, UnicodeDecodeError):
            continue
        end = head.find("\n---", 3)
        block = head[:end] if head.startswith("---") and end > 0 else ""
        m = HEADER_ID.search(block)
        if m:
            status = re.search(r"^status:[ \t]*[\"']?(\w+)", block, re.M)
            closed = re.search(r"^closed:[ \t]*[\"']?(\d{4}-\d{2}-\d{2})", block, re.M)
            ids[m.group(1)] = {"status": status.group(1) if status else "", "closed": closed.group(1) if closed else "",
                               "archived": parts[-2] == "_archive"}
    _CARRIER_STATES[key] = ids
    return ids


def carried_out(d: Decision, states: dict[str, dict]) -> str | None:
    """The day an accepted decision's tasks were all done — None while any task is live or unknown, and for a
    decision whose `implementation` is a reason or empty (a standing rule, or one nobody classified)."""
    refs = carried_by(d.implementation) if d.status == "accepted" else None
    if not refs:
        return None
    days = []
    for ref in refs:
        info = states.get(ref)
        if not info or not (info["status"] == "done" or info["archived"]):
            return None
        days.append(info["closed"])
    return max(days) or date.today().isoformat()


def station_person(settings: Settings) -> str:
    """The person this station names (`person:` in the station file, or STATION_PERSON) when the task contract knows
    them — empty otherwise: nobody is named as having decided on a guess."""
    if str(TASKS_TOOL) not in sys.path:
        sys.path.insert(0, str(TASKS_TOOL))
    try:
        import station_identity  # noqa: PLC0415 — only the commands that accept a decision need it
        _, person = station_identity.find_identity(settings.root)
    except Exception:  # noqa: BLE001 — no station is an answer, not a failure
        return ""
    owners = settings.schema().get("owners") or []
    return person if person and (not owners or person in owners) else ""


def decider(explicit: str | None, settings: Settings) -> str:
    """Who decided a decision being accepted: whom --decided-by names, checked against the task contract, or the
    station's person."""
    if explicit:
        owners = settings.schema().get("owners") or []
        if owners and explicit not in owners:
            raise Unusable(f"--decided-by `{explicit}` is not a person of the task contract ({', '.join(owners)})")
        return explicit
    return station_person(settings)


# --- where a decision came from -------------------------------------------------

EVENT_ID = re.compile(r"EV-\d{8}T\d{6}\.\d{3}Z-[a-z][a-z0-9-]{0,35}")
EVENT_LINE_ID = re.compile(r'"id":\s*"(EV-[^"]+)"')


def origin_setting(config: dict) -> dict:
    """The settings of a decision's origin: `kinds`, the closed alphabet; `event_required`, the kinds that name the
    event they rest on; `required_from`, the first number whose file must carry an origin; `ledger_contract`, the
    events ledger's contract, which says where the ledger lies."""
    origin = config.get("origin")
    if not isinstance(origin, dict) or not origin.get("kinds"):
        raise Unusable("settings: no `origin` with its `kinds` — where a decision came from")
    kinds = [str(k) for k in origin["kinds"]]
    need = [str(k) for k in origin.get("event_required") or []]
    if not set(need) <= set(kinds):
        raise Unusable(f"settings: `origin.event_required` names kinds outside `origin.kinds` ({', '.join(kinds)})")
    return {**origin, "kinds": kinds, "event_required": need}


def origin_required(decision_id: str, settings: Settings) -> bool:
    """Whether a decision of this number must carry its origin: the same prefix as `required_from` and a number from
    it on. Files written before the field existed are not filled in. A drawn id came after the field, so
    every one carries it."""
    if is_drawn(decision_id) and settings.id_re.fullmatch(decision_id):
        return True
    start = str(origin_setting(settings.config).get("required_from") or "")
    have, first = settings.id_re.fullmatch(decision_id or ""), settings.id_re.fullmatch(start)
    return bool(have and first and have.group(1) == first.group(1) and int(have.group(2)) >= int(first.group(2)))


class OriginEvents:
    """What a decision's `source_event` may name, read once per run and only when asked: the entries of the
    events ledger, the tasks and OS tasks of the working tree (live and archived), and the repository's files."""

    def __init__(self, root: Path, config: dict):
        self.root, self.config = root, config
        self._events: set[str] | None = None
        self._tasks: set[str] | None = None

    def events(self) -> set[str]:
        if self._events is None:
            contract = self.root / str(origin_setting(self.config).get("ledger_contract") or "tools/events/schema.yaml")
            try:
                folder = str((yaml.safe_load(contract.read_text(encoding="utf-8")) or {})["events_dir"]).strip("/")
            except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
                raise Unusable(f"the events ledger's contract {contract} does not say where the ledger lies: {exc}")
            self._events = set()
            for p in listed_files(self.root):
                if p.startswith(folder + "/") and p.endswith(".jsonl"):
                    try:
                        self._events.update(EVENT_LINE_ID.findall((self.root / p).read_text(encoding="utf-8")))
                    except (OSError, UnicodeDecodeError):
                        continue
        return self._events

    def tasks(self) -> set[str]:
        if self._tasks is None:
            self._tasks = carrier_ids(self.root, self.config)
        return self._tasks

    def problem(self, ref: str) -> str | None:
        """Why the reference names no event — None when it does."""
        ref = ref.strip()
        if EVENT_ID.fullmatch(ref):
            return None if ref in self.events() else f"no entry {ref} in the events ledger"
        if TASK_REF.fullmatch(ref):
            return None if ref in self.tasks() else f"no task, live or archived, holds {ref}"
        path = posixpath.normpath(ref.split("#", 1)[0]) if ref.split("#", 1)[0] else ""
        if path and not path.startswith(("/", "../")) and path != ".." and not SCHEME.match(path):
            here = posixpath.dirname(path)
            twins = [path]
            if posixpath.basename(here) == "tasks":
                twins.append(posixpath.join(here, "_archive", posixpath.basename(path)))
            elif posixpath.basename(here) == "_archive" and posixpath.basename(posixpath.dirname(here)) == "tasks":
                twins.append(posixpath.join(posixpath.dirname(here), posixpath.basename(path)))
            if any((self.root / p).is_file() for p in twins):
                return None
        return (f"`{ref}` is neither an entry of the events ledger (EV-…), a task's id (REPO-123) "
                "nor a file of the repository, from its root")


def origin_problems(d: Decision, settings: Settings, events: OriginEvents) -> list[str]:
    """What is wrong with a decision's origin: missing where its number requires one, a kind outside the alphabet, an
    incident or a measurement with no event, an event that names nothing. A file with no origin and a number below
    `required_from` is fine — the field is not filled in backwards."""
    origin = origin_setting(settings.config)
    kinds, need = origin["kinds"], origin["event_required"]
    out = []
    if not d.origin:
        if origin_required(d.id, settings):
            out.append(f"no `origin` — a decision from {origin.get('required_from')} on says where it came from: "
                       f"{' · '.join(kinds)}")
        if d.source_event:
            out.append("`source_event` with no `origin`")
    elif d.origin not in kinds:
        out.append(f"`origin` `{d.origin}` is not one of {', '.join(kinds)}{renamed_kind(d.origin, settings.config)}")
    elif d.origin in need and not d.source_event:
        out.append(f"`origin: {d.origin}` with no `source_event` — the event it rests on: an entry of "
                   "the events ledger, a task's id or a file")
    if d.source_event:
        why = events.problem(d.source_event)
        if why:
            out.append(f"`source_event`: {why}")
    return out


def renamed_kind(kind: str, config: dict) -> str:
    """The hint " (the old name of `<new>`)" for a kind of `origin` that had a Polish name before 22.10.2026, so a stale
    command or file says what to write instead; "" for any other value."""
    new = old_shape_names(config)["origin_kinds"].get(kind)
    return f" (the old name of `{new}`)" if new else ""

def git_tool(root: Path, config: dict):
    """The task registry generator bound to the root — its git helpers, index snapshot and staging, which the
    catalogs' hook uses the same way (tools/catalog/catalog.py)."""
    if str(TASKS_TOOL) not in sys.path:
        sys.path.insert(0, str(TASKS_TOOL))
    import regen  # noqa: PLC0415 — only `stage` and `verify` need it
    regen.configure(root, root / str(config.get("schema", "tools/tasks/schema.yaml")))
    return regen


def staged_paths(regen) -> list[str]:
    """Every path the commit adds, changes, deletes or moves — both ends of a move."""
    records = regen.git("diff", "--cached", "--name-status", "-M", "-z").split(b"\0")
    paths, i = [], 0
    while i < len(records):
        status = records[i].decode("ascii", "replace")
        i += 1
        if not status:
            continue
        for _ in range(2 if status[0] in "RC" else 1):
            if i < len(records):
                paths.append(records[i].decode("utf-8", "surrogateescape"))
                i += 1
    return paths


def write_snapshot(regen, entries: dict, found: list[tuple[str, str]], config: dict, into: Path) -> None:
    """The files the views are regenerated from, as `entries` (the index or a commit) hold them: each view, its
    decision files, the task contract the owners' labels come from, and every `.gitattributes`, which `git add`
    reads from the snapshot when it stages the result."""
    schema = str(config.get("schema", "tools/tasks/schema.yaml"))
    views = {v for v, _ in found}
    folders = tuple(f + "/" for _, f in found)
    wanted = [p for p in entries if p in views or p.startswith(folders) or p == schema
              or p.rsplit("/", 1)[-1] == ".gitattributes"]
    regen.write_snapshot(into, wanted, entries)


def snapshot_every(regen, entries: dict, config: dict, into: Path) -> None:
    """Every view and decision file `entries` hold, with the series register, the task contract and every
    `.gitattributes`, written under `into` — the one snapshot both the views a commit touches and the series
    register are regenerated from. Every view, not only those a commit touches: the series counts them all
   , and a successor named by number may lie in any entity's folder, so a view regenerated from
    the snapshot comes out as it does from the same files in the working tree."""
    write_snapshot(regen, entries, views_in(list(entries), entries, config), config, into)
    rel = series_setting(config)
    if rel is not None and rel in entries:
        regen.write_snapshot(into, [rel], entries)


def stale_in_snapshot(found: list[tuple[str, str]], config: dict, snap: Path, where: str,
                      paths: list[str]) -> tuple[dict, list[str]]:
    """({view: regenerated text} for the views a regeneration changes, [views that cannot be regenerated]), from the
    snapshot `snapshot_every` wrote; `paths` — what the snapshot holds, which a successor named by number is
    resolved against (read once for every view, and only when one names such a successor)."""
    fresh, refused, held = {}, [], None
    for view, folder in found:
        settings = Settings(root=snap, registry=snap / view, decisions=snap / folder, config=config,
                            paths=paths, held=held)
        try:
            pair = regenerated(settings)
        except Refused as exc:
            say(f"decisions: {view} {where} cannot be regenerated — {exc}")
            refused.append(view)
            continue
        finally:
            held = settings.held
        if pair and pair[1] != pair[0]:
            fresh[view] = pair[1]
    return fresh, refused


def series_in_snapshot(entries: dict, config: dict, snap: Path, where: str) -> tuple[str, str | None, bool] | None:
    """(the series register's path, its text regenerated from what `entries` hold — None when that is the text they
    hold already —, whether it cannot be regenerated) — None when the settings name no series register or `entries`
    hold no view. Read from the snapshot `snapshot_every` wrote, which holds every view and decision file of
    `entries`, not only those a commit touches."""
    rel = series_setting(config)
    if rel is None:
        return None
    if not views_in(list(entries), entries, config):
        return None
    path = snap / rel
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        new = render_series(snap, config, list(entries), current)
    except Refused as exc:
        say(f"decisions: {rel} {where} cannot be regenerated — {exc}")
        return rel, None, True
    return rel, (new if new != current else None), False


# --- commands ---------------------------------------------------------------------------------

def cmd_migrate(args, settings: Settings) -> int:
    try:
        mig = yaml.safe_load(Path(args.migration).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise Unusable(f"migration settings {args.migration}: {exc}")
    if not settings.registry.is_file():
        raise Unusable(f"no register at {settings.rel(settings.registry)}")
    text = settings.registry.read_text(encoding="utf-8")
    if region_bounds(text, settings) is not None or settings.config["markers"][0] in text:
        raise Refused(f"{settings.rel(settings.registry)} already has AUTO markers — migrated before")
    prefix, rows, tail = read_table(text, settings.columns)
    problems = check_rows(rows, settings)
    if problems:
        raise Refused("the table cannot be migrated:\n  " + "\n  ".join(problems))

    # Statuses: every flagged row classified, every classified row flagged.
    proposed = [str(x) for x in mig.get("proposed") or []]
    superseded = {str(k): [str(x) for x in (v if isinstance(v, list) else [v])]
                  for k, v in (mig.get("superseded") or {}).items()}
    partial = [str(x) for x in mig.get("partial") or []]
    flagged_open, flagged_closed = set(), set()
    for _, line, cells in rows:
        is_open, closed = flags(cells, line, settings)
        if is_open:
            flagged_open.add(cells[0])
        if closed:
            flagged_closed.add(cells[0])
    ids = {cells[0] for _, _, cells in rows}
    listed = set(proposed) | set(superseded) | set(partial)
    if len(listed) != len(proposed) + len(superseded) + len(partial):
        problems.append("a row is listed under two statuses in the migration settings")
    for i in sorted((flagged_open | flagged_closed) - listed, key=number):
        problems.append(f"{i}: the row reads as {'open' if i in flagged_open else 'replaced'} "
                        "and the migration settings do not classify it")
    for i in sorted(set(proposed) - flagged_open, key=number):
        problems.append(f"{i}: listed as proposed, but the row does not read as open")
    for i in sorted((set(superseded) | set(partial)) - flagged_closed, key=number):
        problems.append(f"{i}: listed as replaced, but the row says nothing of the kind")
    for i, by in superseded.items():
        problems += [f"{i}: superseded by {b}, which is not in the register" for b in by if b not in ids]
    if problems:
        raise Refused("the migration settings do not match the register:\n  " + "\n  ".join(problems))

    src, dst = settings.rel(settings.registry.parent), settings.rel(settings.decisions)
    schema = settings.schema()
    open_col = settings.columns.index(settings.config["open_column"])
    decisions, original = [], {}
    for _, line, cells in rows:
        d = decision_from_row(cells, settings, src, dst)
        if d.id in proposed:
            d.status, d.owner = "proposed", owner_of_row(cells[open_col], settings, schema)
        elif d.id in superseded:
            d.status = "superseded"
        decisions.append(d)
        original[d.id] = row(cells)

    existing, _ = load_decisions(settings)
    clash = sorted({d.id for d in existing} & ids, key=number)
    if clash:
        raise Refused(f"decision files with these ids exist already: {', '.join(clash)}")
    assign_slugs(decisions, {d.path.stem for d in existing}, settings)
    stem_of = {d.id: d.path.stem for d in decisions}
    for d in decisions:
        if d.status == "superseded":
            d.superseded_by = [stem_of[b] for b in superseded[d.id]]

    # Render, read back, rebuild the rows — and compare before anything is written.
    rendered = {d.id: render_decision(d, settings.sections) for d in decisions}
    back = []
    for d in decisions:
        r = parse_decision(rendered[d.id], d.path, settings)
        problems += [f"{d.id}: {p}" for p in r.problems]
        if (r.id, r.status, r.date, r.owner, r.superseded_by, r.withdrawn_on) != \
                (d.id, d.status, d.date, d.owner, d.superseded_by, d.withdrawn_on):
            problems.append(f"{d.id}: the header does not read back as written")
        if full_row(r, settings, dst, src) != original[d.id]:
            problems.append(f"{d.id}: the row rebuilt from the file differs from the register's row")
        back.append(r)
    if problems:
        raise Refused("the files would not reproduce the register:\n  " + "\n  ".join(problems[:20]))

    intro = str(mig.get("intro") or "").format(
        decisions=posixpath.relpath(dst, src) + "/", registry=settings.rel(settings.registry))
    while tail and not tail[0].strip():
        tail = tail[1:]
    head = intro if intro.strip() else "\n".join(prefix)
    view = head.rstrip("\n") + "\n\n" + render_region(back, settings) + "\n"
    if tail:
        view += "\n" + "\n".join(tail)

    counts = {s: sum(1 for d in decisions if d.status == s) for s in STATUSES}
    summary = (f"{len(decisions)} decisions → {settings.rel(settings.decisions)}/ "
               f"(accepted {counts['accepted']}, proposed {counts['proposed']}, superseded {counts['superseded']}); "
               f"every row rebuilt from its file is identical; view {settings.rel(settings.registry)}: "
               f"{len(text.encode())} → {len(view.encode())} bytes")
    if args.dry_run:
        print("dry run — nothing written: " + summary)
        return 0
    for d in decisions:
        write_text(d.path, rendered[d.id])
    write_text(settings.registry, view)
    print("migrated: " + summary)
    return 0


def cmd_view(args, settings: Settings) -> int:
    decisions, problems = load_decisions(settings)
    if problems:
        raise Refused("decision files are malformed — fix them first:\n  " + "\n  ".join(problems))
    if args.full:
        out = render_full(decisions, settings)
        if args.stdout:
            sys.stdout.write(out)
            return 0
        raise Unusable("--full prints the old table's shape and needs --stdout; the view keeps its compact tables")
    text = settings.registry.read_text(encoding="utf-8")
    foreign, _ = foreign_rows(text, decisions, settings)
    if foreign:
        raise Refused("the view holds rows no decision file backs — `adopt` moves rows in the old "
                      "table's shape into files; anything else goes to a file by hand:\n  " + "\n  ".join(foreign))
    new = compose_view(text, decisions, settings)
    if args.stdout:
        sys.stdout.write(new)
        return 0
    if new == text:
        print(f"view up to date: {settings.rel(settings.registry)} ({len(decisions)} decisions)")
        return 0
    write_text(settings.registry, new)
    print(f"view regenerated: {settings.rel(settings.registry)} ({len(decisions)} decisions)")
    return 0


_ORIGIN_EVENTS: dict[str, OriginEvents] = {}


def origin_events(settings: Settings) -> OriginEvents:
    """One reader of the events an origin may name per root, so `check --all` reads the ledger and the tasks once."""
    key = str(settings.root.resolve())
    if key not in _ORIGIN_EVENTS or _ORIGIN_EVENTS[key].config is not settings.config:
        _ORIGIN_EVENTS[key] = OriginEvents(settings.root, settings.config)
    return _ORIGIN_EVENTS[key]


def cmd_check(args, settings: Settings) -> int:
    decisions, problems = load_decisions(settings)
    problems += unresolved_successors(decisions, settings)
    events = origin_events(settings)
    states = carrier_states(settings.root, settings.config) if any(d.implemented_on for d in decisions) else {}
    for d in decisions:
        if not d.problems:
            problems += [f"{settings.rel(d.path)}: {p}" for p in origin_problems(d, settings, events)]
            if d.implemented_on and not carried_out(d, states):
                problems.append(f"{settings.rel(d.path)}: `implemented_on` while a task `implementation` names is not done — "
                                "remove the line or finish the task")
    if not settings.registry.is_file():
        problems.append(f"no view at {settings.rel(settings.registry)}")
    else:
        text = settings.registry.read_text(encoding="utf-8")
        foreign, _ = foreign_rows(text, decisions, settings)
        problems += foreign
        if region_bounds(text, settings) is None:
            problems.append(f"{settings.rel(settings.registry)}: no single pair of AUTO markers")
        elif not foreign and compose_view(text, decisions, settings) != text:
            problems.append(f"{settings.rel(settings.registry)}: the view differs from the files — run `view`")
    if getattr(args, "lint", False):
        for p in problems:
            print(lint_line(p, settings.rel(settings.registry)))
    else:
        for p in problems:
            print(p)
        print(f"{len(decisions)} decision files, {len(problems)} problems")
    return 1 if problems else 0


LINT_CHECK = "decision-views"
LINT_PATH = re.compile(r"([^\s:]+\.(?:md|ya?ml)): (.+)", re.S)


def lint_line(problem: str, fallback: str) -> str:
    """A problem of `check` as the linter's external finding — LEVEL, check, path, message, tab-separated (the
    linter's `external_checks`, tools/context-lint/README.md); a problem that names no file speaks of the view."""
    m = LINT_PATH.fullmatch(problem.strip())
    path, message = (m.group(1), m.group(2)) if m else (fallback, problem.strip())
    return "\t".join(("ERROR", LINT_CHECK, path, " ".join(message.split())))


def next_id(settings: Settings, prefix: str, held: dict | None = None) -> str:
    """The next free number of `prefix`, from the tool of decision numbers — one count, over the view in the
    working tree, in HEAD and on origin as last fetched and over the decision files, for this tool and for every role
    that asks the tool of decision numbers; two counts would drift apart. It fetches nothing: a number taken
    on another station after the last fetch is renumbered by the sync. A source it could not read is a warning. Under
    `id_scheme: entity-random` the id is drawn instead (`drawn_id`)."""
    if str(NUMBER_TOOL) not in sys.path:
        sys.path.insert(0, str(NUMBER_TOOL))
    import decision_number  # noqa: PLC0415 — the tool of decision numbers; it puts the sync tool's modules on the path

    if id_scheme(settings.config) == ENTITY_RANDOM:
        return drawn_id(settings, prefix, held, decision_number)
    try:
        series = series_setting(settings.config)
        register = series if series and (settings.root / series).is_file() else settings.rel(settings.registry)
        found, report = decision_number.number_for(settings.root, register, prefix,
                                                   folder=settings.rel(settings.decisions))
    except decision_number.Refused as exc:
        raise Unusable(str(exc)) from None
    if found is None:
        raise Refused("no free number could be counted:\n  " + "\n  ".join(report.splitlines()))
    for line in report.splitlines():
        if line.startswith("warning:"):
            print(line, file=sys.stderr)
    # The company's tool counts the files beside the register it reads — the series register's folder, which holds
    # none — so the decision files of every view are counted here too: a file no register shows yet keeps its number.
    top = max((number(i) for i in (held or {})
               if (m := settings.id_re.fullmatch(i)) and m.group(1) == prefix and not is_drawn(i)), default=0)
    if number(found) <= top:
        say(f"warning: a decision file holds {prefix}{top}, beyond the registers — the number is {prefix}{top + 1}")
        found = f"{prefix}{top + 1}"
    return found


def drawn_id(settings: Settings, prefix: str, held: dict | None, decision_number) -> str:
    """A drawn id `<entity prefix>-D<NNNN>` for a decision of this folder's entity: the entity is the folder that
    holds `decisions/` — the company, a department, a project or a collection entity, or `registry` for a decision of
    no entity — and its prefix comes from tools/tasks/id_alloc.py, as a task's does. The tool of decision numbers draws
    it free in the series register's three copies and in every decision file; `held` — the ids of every view's files
    read here — is checked too. A source it could not read is a warning."""
    if prefix != settings.letter:
        raise Unusable(f"--prefix {prefix}: under `id_scheme: entity-random` only the series {settings.letter} takes new "
                       f"decisions, drawn as `<entity prefix>-{settings.letter}NNNN`")
    series = series_setting(settings.config)
    register = series if series and (settings.root / series).is_file() else settings.rel(settings.registry)
    entity = settings.rel(settings.decisions.parent)
    try:
        found, report = decision_number.draw_for(settings.root, register, prefix, entity,
                                                 contract=settings.config.get("schema"), taken=set(held or {}))
    except decision_number.Refused as exc:
        raise Refused(f"no id can be drawn for a decision of `{entity}` — {exc}") from None
    for line in report.splitlines():
        if line.startswith("warning:"):
            print(line, file=sys.stderr)
    return found



def first_view(settings: Settings) -> str:
    """The view an entity gets with its first decision: a new entity has none, and nothing else writes it."""
    start, end = settings.config["markers"]
    name = settings.registry.parent.parent.name
    return (f"---\ndescription: The view of {name}'s decisions, generated from decisions/ by tools/decisions — open it "
            f"for the list; never edit it by hand.\n---\n\n# {name} — decisions (generated view)\n\n{start}\n{end}\n")


def cmd_new(args, settings: Settings) -> int:
    first = not settings.registry.exists() and settings.registry.as_posix().endswith("/" + view_setting(settings.config))
    text = (first_view(settings) if first
            else settings.registry.read_text(encoding="utf-8") if settings.registry.is_file() else "")
    if region_bounds(text, settings) is None:
        raise Refused(f"{settings.rel(settings.registry)} is not a generated view yet — until the migration "
                      "a decision is a row of its table, written as before")
    decisions, problems = load_decisions(settings)
    if problems:
        raise Refused("decision files are malformed — fix them first:\n  " + "\n  ".join(problems))
    if args.status == "proposed" and not args.owner:
        raise Unusable("a proposed decision names who decides it: --owner")
    if args.decided_by and args.status != "accepted":
        raise Unusable("--decided-by names who decided an accepted decision; a proposed one names who decides: --owner")
    origin = origin_setting(settings.config)
    if not args.origin:
        raise Unusable(f"where did the decision come from? --origin {'|'.join(origin['kinds'])}; "
                       f"{' and '.join(origin['event_required']) or 'none'} also name the event it rests on with "
                       "--origin-event — an entry of the events ledger (EV-…), a task's id (REPO-123, OS-45) or a "
                       "file of the repository; any other names one only when there is one")
    if args.origin not in origin["kinds"]:
        raise Unusable(f"--origin `{args.origin}` is not one of {', '.join(origin['kinds'])}"
                       f"{renamed_kind(args.origin, settings.config)}")
    event = " ".join(str(args.origin_event or "").split())
    if args.origin in origin["event_required"] and not event:
        raise Unusable(f"a decision from {args.origin} names the event it rests on: --origin-event — an entry of the "
                       "events ledger (EV-…), a task's id (REPO-123, OS-45) or a file of the repository")
    if event:
        why = origin_events(settings).problem(event)
        if why:
            raise Refused(f"--origin-event: {why}")
    sections = {name: "" for name in settings.sections}
    for item in args.section or []:
        name, sep, value = item.partition("=")
        if not sep or name not in sections:
            new = old_shape_names(settings.config)["sections"].get(name)
            raise Unusable(f"--section `{item}`: NAME=TEXT, NAME one of {', '.join(settings.sections)}"
                           + (f" — `{name}` is the old name of `{new}`" if sep and new else ""))
        sections[name] = value.strip()
    title = " ".join(args.title.split())
    check_title_length(title)
    decided = decider(args.decided_by, settings) if args.status == "accepted" else ""
    if args.id and not settings.id_re.fullmatch(args.id):
        raise Unusable(f"id `{args.id}` is not a known prefix and a number")
    if not args.id:
        try:
            regenerate_series(settings.root, settings.config)
        except Refused as exc:
            raise Refused(f"the series register does not regenerate, so no number can be counted safely — {exc}") from None
    elsewhere = series_ids(settings.root, settings.config)
    decision_id = args.id or next_id(settings, args.prefix, elsewhere)
    if not settings.id_re.fullmatch(decision_id):
        raise Unusable(f"id `{decision_id}` is not a known prefix and a number")
    if decision_id in {d.id for d in decisions}:
        raise Refused(f"{decision_id} has a file already")
    if decision_id in elsewhere:
        raise Refused(f"{decision_id} is held by {elsewhere[decision_id]} already — one series of numbers covers "
                      "the whole repository")
    if args.status == "accepted" and not decided:
        say("warning: the station names no person — `decided_by` stays empty; --decided-by <id> names who decided")
    d = Decision(id=decision_id, title=title, status=args.status, date=args.date or date.today().isoformat(),
                 sections=sections, owner=args.owner or "", decided_by=decided, origin=args.origin,
                 source_event=event)
    assign_slugs([d], {x.path.stem for x in decisions}, settings)
    write_text(d.path, render_decision(d, settings.sections))
    decisions.append(parse_decision(d.path.read_text(encoding="utf-8"), d.path, settings))
    new = compose_view(text, decisions, settings)
    foreign, _ = foreign_rows(text, decisions, settings)
    if not foreign and (first or new != text):
        settings.registry.parent.mkdir(parents=True, exist_ok=True)
        write_text(settings.registry, new)
    try:
        regenerate_series(settings.root, settings.config)
    except Refused as exc:
        say(f"the series register was not regenerated — {exc}")
    print(settings.rel(d.path))
    print(f"{decision_id} written to {settings.rel(d.path)} — fill its sections, then run `view` before the commit"
          + (" (the view was not regenerated: it holds rows no file backs)" if foreign else ""))
    return 0


def cmd_accept(args, settings: Settings) -> int:
    """A proposed decision becomes accepted: `status` changes and `decided_by` names who decided it — the station's
    person, or whom --decided-by names; `owner` stays the person who was to decide it. The view and
    the series register are regenerated, as after `new`."""
    text = settings.registry.read_text(encoding="utf-8") if settings.registry.is_file() else ""
    if region_bounds(text, settings) is None:
        raise Refused(f"{settings.rel(settings.registry)} is not a generated view")
    decisions, problems = load_decisions(settings)
    if problems:
        raise Refused("decision files are malformed — fix them first:\n  " + "\n  ".join(problems))
    found = [d for d in decisions if d.id == args.id]
    if not found:
        raise Refused(f"no decision file of this view holds {args.id}")
    d = found[0]
    if d.status != "proposed":
        raise Refused(f"{args.id} is {d.status} — only a proposed decision is accepted")
    decided = decider(args.decided_by, settings)
    if not decided:
        raise Unusable("the station names no person the task contract knows — --decided-by <id> names who decided")
    body = d.path.read_text(encoding="utf-8")
    end = body.find("\n---\n", 3)
    head = [line for line in body[4:end].split("\n") if not line.startswith(("status:", "decided_by:"))]
    at = next((i + 1 for i, line in enumerate(head) if line.startswith("date:")), len(head))
    head[at:at] = ["status: accepted"]
    owner_at = next((i + 1 for i, line in enumerate(head) if line.startswith("owner:")), len(head))
    head[owner_at:owner_at] = [f"decided_by: {decided}"]
    new_body = "---\n" + "\n".join(head) + body[end:]
    parsed = parse_decision(new_body, d.path, settings)
    if parsed.problems or parsed.status != "accepted":
        raise Refused(f"{settings.rel(d.path)} would not read back — left as it was")
    write_text(d.path, new_body)
    decisions = [parsed if x.id == d.id else x for x in decisions]
    view = compose_view(text, decisions, settings)
    foreign, _ = foreign_rows(text, decisions, settings)
    if not foreign and view != text:
        write_text(settings.registry, view)
    try:
        regenerate_series(settings.root, settings.config)
    except Refused as exc:
        say(f"the series register was not regenerated — {exc}")
    print(f"{args.id} accepted, decided by {decided}: {settings.rel(d.path)}")
    return 0


def cmd_where(args, settings: Settings) -> int:
    decisions, _ = load_decisions(settings)
    for d in decisions:
        if d.id == args.id:
            print(settings.rel(d.path))
            return 0
    print(f"{args.id}: no decision file in {settings.rel(settings.decisions)}", file=sys.stderr)
    return 1


# What a decision is to `list` and to the view: binding (accepted, not yet carried out), carried (accepted, `implemented_on`),
# open (proposed), superseded, withdrawn. The names a person types are groups of these.
LIST_KINDS = ("binding", "carried", "open", "superseded", "withdrawn")
LIST_STATUS_GROUPS = {
    "binding": ("binding",), "carried": ("carried",), "open": ("open",), "closed": CLOSED_STATUSES,
    "live": ("binding", "carried", "open"), "all": LIST_KINDS,
    "accepted": ("binding", "carried"), "proposed": ("open",), "superseded": ("superseded",), "withdrawn": ("withdrawn",),
}


def list_statuses(value: str) -> tuple[str, ...]:
    value = value.lower()
    if value in LIST_STATUS_GROUPS:
        return LIST_STATUS_GROUPS[value]
    raise Unusable(f"--status {value!r}: one of {', '.join(LIST_STATUS_GROUPS)}")


def list_kind(d: Decision) -> str:
    if d.status == "accepted":
        return "carried" if d.implemented_on else "binding"
    return "open" if d.status == "proposed" else d.status


def lead_of(d: Decision, section: str, limit: int) -> str:
    """The first sentence of a decision's Decision section, emphasis marks off, cut at a word to `limit` characters —
    what the decision settles, for a reader that would otherwise open the file."""
    text = " ".join(str(d.sections.get(section, "")).replace("**", "").split())
    cut = re.search(r"(?<=[.!?])\s", text)
    sentence = text[:cut.start()] if cut else text
    if len(sentence) <= limit:
        return sentence
    return sentence[:limit].rsplit(" ", 1)[0].rstrip(",;:—-") + "…"


def cmd_list(args, root: Path, config: dict) -> int:
    """Decisions through a filter, one line each — `<id> | <date> | <state> | <title> | <file>` (`<entity> |` before
    the title with --all): what an agent reads instead of a whole view. `binding` — the default — is
    what the view shows; `open`, `carried` and `closed` are what it leaves out. `--match` words must all occur in the
    title or the Decision section; `--lead N` adds a line with the first sentence of the Decision section, up to N
    characters."""
    statuses = list_statuses(args.status)
    members: list[tuple[str, Settings, list]]
    if args.all:
        if args.registry or args.decisions:
            raise Unusable("--all finds every view itself: no --registry or --decisions with it")
        paths = working_paths(root, config)
        members = series_members(root, config, paths)
    elif args.registry:
        settings = load_settings(args)
        decisions, problems = load_decisions(settings)
        if problems:
            raise Refused("decision files are malformed — fix them first:\n  " + "\n  ".join(problems))
        members = [("", settings, decisions)]
    else:
        raise Unusable("--registry names the view (or --all for every view)")
    words = [w for w in (args.match or "").lower().split() if w]
    rows = []
    for entity, settings, decisions in members:
        labels, schema = settings.config["status_labels"], settings.schema()
        for d in decisions:
            if list_kind(d) not in statuses or (args.since and d.date < args.since):
                continue
            text = f"{d.title} {d.sections.get(settings.config['title_section'], '')}".lower()
            if any(w not in text for w in words):
                continue
            stems = {(x.path.parent, x.path.stem): x.id for x in decisions}
            by = ", ".join(stems.get((d.path.parent, x), x) for x in d.superseded_by) if d.status == "superseded" else ""
            state = status_label(d, labels, schema, by)
            if list_kind(d) == "carried":
                state = str(labels.get("carried") or "accepted, carried out {on}").format(on=d.implemented_on)
            cells = [d.id, d.date, state]
            cells += [entity] if args.all else []
            lead = lead_of(d, settings.config["title_section"], args.lead) if args.lead else ""
            rows.append((group_index(d.id, settings), view_order(d), entity,
                         cells + [d.title, settings.rel(d.path)], lead))
    rows.sort(key=lambda r: r[:3])
    if args.count:
        print(len(rows))
        return 0
    for *_, cells, lead in rows[: args.limit or None]:
        print(" | ".join(flatten(c) for c in cells))
        if lead:
            print(f"  ↳ {lead}")
    return 0


def cmd_carried(args, root: Path, config: dict) -> int:
    """The accepted decisions whose `implementation` names tasks that are all done and that `implemented_on` does not yet mark —
    the ones carried out since. Prints `<id> | <day> | <tasks> | <file>`; `--apply` writes
    `implemented_on: <the day the last task was closed>` into each header, one line, the rest of the file as it is. The
    view an agent reads leaves such a decision out. A decision whose `implementation` is a reason (a standing rule) or empty
    is never marked: nothing says it was carried out."""
    states = carrier_states(root, config)
    paths = working_paths(root, config)
    found = []
    for view, folder in views_in(paths, paths, config):
        settings = Settings(root=root, registry=root / view, decisions=root / folder, config=config)
        if region_bounds(settings.registry.read_text(encoding="utf-8"), settings) is None:
            continue
        decisions, _ = load_decisions(settings)
        for d in decisions:
            day = None if d.implemented_on else carried_out(d, states)
            if day:
                found.append((view_order(d), d, settings, day))
    for _, d, settings, day in sorted(found, key=lambda x: (x[0], x[1].id)):
        if args.apply:
            text = d.path.read_text(encoding="utf-8")
            end = text.find("\n---\n", 3)
            head = [line for line in text[4:end].split("\n") if not line.startswith("implemented_on:")]
            at = max((i for i, line in enumerate(head) if line.startswith("implementation:")), default=len(head) - 1)
            head.insert(at + 1, f"implemented_on: {day}")
            new = "---\n" + "\n".join(head) + text[end:]
            if parse_decision(new, d.path, settings).problems:
                raise Refused(f"{settings.rel(d.path)} would not read back — left as it was")
            write_text(d.path, new)
        print(f"{d.id} | {day} | {d.implementation} | {settings.rel(d.path)}")
    if not found:
        print("nothing newly carried out")
    elif not args.apply:
        print(f"{len(found)} decision(s); `carried --apply` marks them, `view --all` then leaves them out of the views")
    return 0


def cmd_adopt(args, settings: Settings) -> int:
    text = settings.registry.read_text(encoding="utf-8")
    if region_bounds(text, settings) is None:
        raise Refused(f"{settings.rel(settings.registry)} is not a generated view — migrate it instead")
    decisions, problems = load_decisions(settings)
    if problems:
        raise Refused("decision files are malformed — fix them first:\n  " + "\n  ".join(problems))
    foreign, adoptable = foreign_rows(text, decisions, settings)
    if not adoptable:
        print("nothing to adopt" + (":\n  " + "\n  ".join(foreign) if foreign else ""))
        return 1 if foreign else 0
    src, dst = settings.rel(settings.registry.parent), settings.rel(settings.decisions)
    schema = settings.schema()
    open_col = settings.columns.index(settings.config["open_column"])
    new, refused = [], []
    for cells in adoptable:
        line = row(cells)
        is_open, closed = flags(cells, line, settings)
        if closed:
            refused.append(f"{cells[0]}: the row says it replaces or was replaced — a person settles the statuses")
            continue
        d = decision_from_row(cells, settings, src, dst)
        if is_open:
            d.status, d.owner = "proposed", owner_of_row(cells[open_col], settings, schema)
        new.append(d)
    if refused:
        raise Refused("rows not adopted:\n  " + "\n  ".join(refused))
    assign_slugs(new, {d.path.stem for d in decisions}, settings)
    rendered = [(d, render_decision(d, settings.sections)) for d in new]
    adopted_ids = {d.id for d in new}
    kept = [line for line in text.split("\n")
            if not ((c := split_row(line)) and len(c) == len(settings.columns) and c[0] in adopted_ids)]
    all_decisions = decisions + [parse_decision(r, d.path, settings) for d, r in rendered]
    view = compose_view("\n".join(kept), all_decisions, settings)
    if args.dry_run:
        print("dry run — would adopt: " + ", ".join(f"{d.id} → {settings.rel(d.path)}" for d in new))
        return 0
    for d, r in rendered:
        write_text(d.path, r)
    write_text(settings.registry, view)
    print("adopted: " + ", ".join(f"{d.id} → {settings.rel(d.path)}" for d in new))
    return 0


def cmd_all(args, root: Path, config: dict) -> int:
    """`view` or `check` for every view of the working tree — what the git synchronisation runs after it
    renumbered a decision, since a renumbering rewrites the file's `id` and leaves the generated rows alone."""
    if args.registry or args.decisions or getattr(args, "full", False) or getattr(args, "stdout", False):
        raise Unusable("--all finds every view itself and works on it in place: "
                       "no --registry, --decisions, --full or --stdout with it")
    paths = working_paths(root, config)
    command = cmd_view if args.cmd == "view" else cmd_check
    worst, seen, held = 0, 0, None
    for view, folder in views_in(paths, paths, config):
        # The numbers of the series are read once for every view, and only when a successor is named by number.
        settings = Settings(root=root, registry=root / view, decisions=root / folder, config=config,
                            paths=paths, held=held)
        if region_bounds(settings.registry.read_text(encoding="utf-8"), settings) is None:
            continue  # a register not migrated yet: a table, not a view
        seen += 1
        lint = args.cmd == "check" and getattr(args, "lint", False)
        if args.cmd == "check" and not lint:
            print(f"{view}:")
        try:
            code = command(args, settings)
        except Refused as exc:
            if lint:
                print(lint_line(f"refused: {exc}", view))
            else:
                say(f"refused: {view}: {exc}")
            code = 1
        held = settings.held
        worst = max(worst, code)
    lint = args.cmd == "check" and getattr(args, "lint", False)
    if not seen and not lint:
        print("no decision views")
    try:
        done = regenerate_series(root, config, write=args.cmd == "view")
    except Refused as exc:
        if lint:
            print(lint_line(f"refused: series register: {exc}", series_setting(config) or "registry/decisions/_index.md"))
        else:
            say(f"refused: series register: {exc}")
        return max(worst, 1)
    if done is not None:
        rel, changed = done
        if args.cmd == "view":
            print(f"series register regenerated: {rel}" if changed else f"series register up to date: {rel}")
        elif changed:
            message = f"{rel}: the series register differs from the decision files — run `series`"
            print(lint_line(message, rel) if lint else message)
            worst = max(worst, 1)
    return worst


def cmd_stage(args, root: Path, config: dict) -> int:
    """The pre-commit hook: the views of the decisions folders the commit touches, regenerated from what the
    commit holds and staged, and the series register with them, when the commit touches a view's decisions or the
    register itself — both from one snapshot of every view and decision file the index holds, since the
    series counts them all and a successor named by number may lie in another entity's folder; then the same
    files regenerated in the working tree for the eye, nothing of it staged — a decision file another session has
    not committed shows there and goes in with that session's commit. Never blocks the commit: a failure is said
    and the exit code is 0; `verify` and the check of indexes left unrecomputed catch a commit that went without."""
    try:
        regen = git_tool(root, config)
        regen.absolute_git_env()
        entries = regen.index_entries()
        touched = staged_paths(regen)
        found = views_in(touched, entries, config)
        series_rel = series_setting(config)
    except (Exception, SystemExit) as failed:  # noqa: BLE001 — never block, always say
        say(f"decisions: the decision views were not regenerated for this commit — {failed}")
        return 0
    series_due = series_rel is not None and (bool(found) or series_rel in touched)
    if not found and not series_due:
        return 0
    staged = []
    with tempfile.TemporaryDirectory(prefix="decisions-stage-", ignore_cleanup_errors=True) as tmp:
        snap = Path(tmp)
        try:
            snapshot_every(regen, entries, config, snap)
            written = True
        except (regen.GitError, OSError, ValueError, UnicodeDecodeError, Unusable) as failed:
            say(f"decisions: the decision views and the series register were not regenerated for this commit "
                f"(the commit proceeds) — {failed}")
            written = False
        if written and found:
            try:
                fresh, _ = stale_in_snapshot(found, config, snap, "in this commit", list(entries))
                for view, text in fresh.items():
                    write_text(snap / view, text)
                staged = regen.stage_files(snap, sorted(fresh), entries)
            except (regen.GitError, OSError, ValueError, UnicodeDecodeError) as failed:
                say(f"decisions: the regenerated views did not go into the index (the commit proceeds) — {failed}")
                staged = []
        if written and series_due:
            try:
                done = series_in_snapshot(entries, config, snap, "in this commit")
                if done and done[1] is not None:
                    write_text(snap / done[0], done[1])
                    staged += regen.stage_files(snap, [done[0]], entries)
            except (regen.GitError, OSError, ValueError, UnicodeDecodeError, Unusable) as failed:
                say(f"decisions: the regenerated series register did not go into the index (the commit proceeds) "
                    f"— {failed}")
    for view, folder in found:
        settings = Settings(root=root, registry=root / view, decisions=root / folder, config=config)
        try:
            pair = regenerated(settings)
            if pair and pair[1] != pair[0]:
                write_text(settings.registry, pair[1])
        except (OSError, Refused, UnicodeDecodeError):
            pass
    if series_due:
        try:
            regenerate_series(root, config)
        except (OSError, Refused, Unusable, UnicodeDecodeError):
            pass
    regen.print_paths(staged)
    return 0


def verify(root: Path, config: dict, ref: str) -> list[str]:
    """The views of `ref` that a regeneration from what `ref` holds would change, and the series register when
    it is behind them or missing; a file that cannot be regenerated (a malformed file, a row no file
    backs, one number in two files) counts too, with a word on stderr. Writes nothing in the repository or the
    working tree. Raises the generator's GitError when the commit cannot be read."""
    regen = git_tool(root, config)
    entries = regen.tree_entries(ref)
    found = views_in(list(entries), entries, config)
    if not found:
        return []
    with tempfile.TemporaryDirectory(prefix="decisions-verify-", ignore_cleanup_errors=True) as tmp:
        snap = Path(tmp)
        snapshot_every(regen, entries, config, snap)
        fresh, refused = stale_in_snapshot(found, config, snap, f"at {ref}", list(entries))
        done = series_in_snapshot(entries, config, snap, f"at {ref}")
    stale = set(fresh) | set(refused)
    if done and (done[1] is not None or done[2]):
        stale.add(done[0])
    return sorted(stale)


def cmd_verify(args, root: Path, config: dict) -> int:
    try:
        stale = verify(root, config, args.ref)
    except (Exception, SystemExit) as failed:  # noqa: BLE001 — "could not tell" must never read as "in step"
        say(f"decisions: verify could not check {args.ref}: {failed}")
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")
    for view in stale:
        print(view)
    return 1 if stale else 0


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    base = argparse.ArgumentParser(add_help=False)
    base.add_argument("--root", help="the repository root (default: this repository)")
    base.add_argument("--config", default=str(DEFAULT_CONFIG))
    common = argparse.ArgumentParser(add_help=False, parents=[base])
    common.add_argument("--registry", help="the register (the view), from the root")
    common.add_argument("--decisions", help="the decisions folder, from the root (default: beside the register's folder)")
    p = sub.add_parser("migrate", parents=[common])
    # the settings belong to the register being migrated, never to the tool, so there is no default
    p.add_argument("--migration", required=True, help="the migration settings: proposed, superseded, partial, intro")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("view", parents=[common])
    p.add_argument("--full", action="store_true", help="the old table's shape (with --stdout)")
    p.add_argument("--stdout", action="store_true")
    p.add_argument("--all", action="store_true", help="every view the decisions folders have, instead of --registry")
    p = sub.add_parser("check", parents=[common])
    p.add_argument("--all", action="store_true", help="every view the decisions folders have, instead of --registry")
    p.add_argument("--lint", action="store_true",
                   help="print each problem as the linter's finding (ERROR, decision-views, path, message) and nothing "
                        "else — the linter's external check `decision-views`")
    p = sub.add_parser("new", parents=[common])
    p.add_argument("--title", required=True)
    p.add_argument("--status", choices=["accepted", "proposed"], default="accepted")
    p.add_argument("--owner")
    p.add_argument("--date")
    p.add_argument("--section", action="append", metavar="NAME=TEXT")
    p.add_argument("--id")
    p.add_argument("--prefix", default="D")
    p.add_argument("--decided-by", metavar="PERSON",
                   help="who decided an accepted decision — by default the station's person (`decided_by`)")
    p.add_argument("--origin", metavar="KIND",
                   help="where the decision came from — one of `origin.kinds` in the settings (`origin`)")
    p.add_argument("--origin-event", metavar="REF",
                   help="the event it rests on — an entry of the events ledger (EV-…), a task's id or a file of the "
                        "repository; required for the kinds `origin.event_required` names (`source_event`)")
    p = sub.add_parser("accept", parents=[common])
    p.add_argument("id", help="the proposed decision, by its number")
    p.add_argument("--decided-by", metavar="PERSON", help="who decided it — by default the station's person")
    p = sub.add_parser("where", parents=[common])
    p.add_argument("id")
    p = sub.add_parser("list", parents=[common])
    p.add_argument("--all", action="store_true", help="every view of the working tree, instead of --registry")
    p.add_argument("--status", default="binding",
                   help="binding (accepted, not yet carried out; default, what the view shows) | carried (accepted, "
                        "carried out) | open (proposed) | closed (superseded and withdrawn) | live (binding, carried "
                        "and open) | all | accepted | proposed | superseded | withdrawn")
    p.add_argument("--match", help="words that must all occur in the title or the Decision section, case-insensitive")
    p.add_argument("--since", metavar="YYYY-MM-DD", help="only decisions dated from this day on")
    p.add_argument("--limit", type=int, default=0, help="print at most N lines (0: all)")
    p.add_argument("--count", action="store_true", help="print only the number of decisions")
    p.add_argument("--lead", type=int, default=0, metavar="N",
                   help="under each decision, the first sentence of its Decision section, up to N characters")
    p = sub.add_parser("carried", parents=[base])
    p.add_argument("--apply", action="store_true", help="write `implemented_on` into the headers (default: only list)")
    p = sub.add_parser("adopt", parents=[common])
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("carry", parents=[base])
    p.add_argument("id", help="the accepted decision, by its number")
    p.add_argument("--by", nargs="+", metavar="TASK",
                   help="the tasks that carry it out, by id — written into its header as `implementation`")
    p.add_argument("--none", metavar="REASON",
                   help="why it needs no task to carry it — written into its header as `implementation`")
    p = sub.add_parser("decided-by", parents=[base])
    p.add_argument("--since", metavar="YYYY-MM-DD", help="only decisions dated from this day on")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("series", parents=[base])
    p.add_argument("--check", action="store_true", help="say whether the series register is in step; write nothing")
    sub.add_parser("stage", parents=[base])
    p = sub.add_parser("verify", parents=[base])
    p.add_argument("--ref", default="HEAD")
    args = ap.parse_args(argv)
    commands = {"migrate": cmd_migrate, "view": cmd_view, "check": cmd_check, "new": cmd_new,
                "where": cmd_where, "adopt": cmd_adopt, "accept": cmd_accept}
    try:
        if args.cmd in ("stage", "verify", "series", "carry", "carried", "decided-by", "list") or getattr(args, "all", False):
            root, config = load_config(args)
            run = {"stage": cmd_stage, "verify": cmd_verify, "series": cmd_series, "carry": cmd_carry,
                   "carried": cmd_carried, "decided-by": cmd_decided_by, "list": cmd_list}.get(args.cmd, cmd_all)
            return run(args, root, config)
        settings = load_settings(args)
        return commands[args.cmd](args, settings)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    except Unusable as exc:
        print(f"cannot run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
