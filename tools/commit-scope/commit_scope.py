#!/usr/bin/env python3
"""commit_scope — the commit scope of a set of paths, read from the foundation's and the company's rules, for an agent
about to commit.

    tools/py tools/commit-scope/commit_scope.py <path> [<path> …]
    tools/py tools/commit-scope/commit_scope.py --paths "<path> <path> …"

A command the main agent runs by hand. A model
that picks a scope by reading a table of forty rows sometimes picks the wrong one, and its pick reads exactly like a
right one (FOUNDATION.md → *A Value a Script Gives Is Copied, Not Recomputed*).

Where the answer comes from — two files, read at every run and never copied into this folder:

- the foundation's table, `tools/commit-scopes.md` (the rules core's *Commit Convention* points to it): the
  system scopes every repository made from the template shares (scope | what it covers) — its one table, wherever it
  stands in the file. A file with no table yet is read as an empty table, with a warning;
- the section *Commit Convention* of `company/data/zakresy-commitow.md`: its two tables, the entities (scope | department | folder |
  rejected variants) and this repository's own system scopes (scope | what it covers).

A company row may name a scope of the foundation's table only to add paths of its own to it (`tools` with
`.githooks/`); rows of one name make one scope, whose markers are those of any of its rows. A path gets the scope of
the row whose folder or file is the longest prefix of it, so the narrower row wins, as the rules' exception path says:
a customer folder inside the sales department, `company/tech-stack/` inside `company/`, an entity's `tasks/` inside its
entity rather than `tasks`; a path two rows of different scopes cover equally is asked about.

What a system row covers — the paths in backticks of its cell's first clause (up to the first ` — ` or the first
period followed by a space), outside parentheses and links, and only tokens shaped like a path (a `/`, a leading `.`,
or a file name with an extension). `registry/task-index.md` covers the generated task index; `company/tasks/`,
which the same cells name later as counter-examples, cover nothing.

Read from the cells too, not from a list in this file, in the language of the file the row stands in — English in the
foundation's table, Polish in the company's:

- a scope of two members — its cell says `two members` / `dwa człony` (`outputs`, `lessons`, `slides`, `apps`,
  `zamkniecie` today): the script gives the second member and says that the first, the scope the work comes from, is the author's
  to choose — save for an entity's app, whose first member the entity's row gives (below);
- a scope only a script writes — its cell says `written by a script, never by an agent` / `pisze skrypt, nie agent`
  (`zamkniecie`): never proposed to an agent;
- the lesson banks, which the cell of the foundation's `lessons` row names in prose: a foundation skill's bank
  `lessons/<skill>.yaml`, a bank `lessons.yaml` beside the `SKILL.md` of any other skill, and a bank committed with its
  skill's own files going with the skill. Each rule applies only while its sentence (the `ANCHOR_*` constants below)
  is still in a cell of a system table; when one is gone, the rule is not applied and the output says so under
  `warnings`. Where this repository keeps the foundation's skills (`skills/`, FOUNDATION_SKILLS below) is a
  fact of this repository, not of the foundation's table — in a repository made from the template they are `skills/`;
- the apps of an entity, which the cell of the foundation's `apps` row names in prose: a path in the `apps/` folder
  directly in the folder of an entity row (`departments/<DEPT>/apps/…`, `…/projects/<PROJECT>/apps/…`, a collection
  entity's, `company/apps/…`) takes that row's scope, and the scope's two members are written whole —
  `<ENTITY>,apps`, the first member being the scope of the entity whose row's folder holds the `apps/` folder. The
  entity is read from the table's own entity rows, never from the layout of the repository on disk
  (`tools/tasks/layout.py` opens the departments' markers and needs a library outside the standard one, and this
  script opens no path it is given); an `apps/` folder deeper inside an entity (`<ENTITY>/data/apps/`), one in no
  entity's folder (`apps/` at the root, `tools/…/apps/`) or in the folder of an entity the table has no row for is no
  app of an entity. A narrower row inside the app's folder still wins; a row covering the folder itself with another
  scope is asked about. The rule rests on its sentence (ANCHOR_APPS) the way the bank rules rest on theirs.

What it refuses to invent — each comes back under `no_scope` with its reason, "ask":

- a path no row covers;
- a path inside a folder that sits where the table's entities sit (`context/projects/<X>/`, …) but has no row of its
  own: the table lacks the entity's row;
- a path two rows cover equally.

Input: paths relative to the repository root — as arguments, or as the one value of `--paths`, split on white space,
or on new lines alone when the value holds a new line (so a path with a space goes on a line of its own). A leading
`./`, a doubled `/` and a trailing `/` are dropped and `\\` is read as `/`. A path that is absolute (`/`, `~`, a
drive), holds a `..` segment or a control character, or is quoted the way git quotes it, refuses the whole call.
Bounds: the text at most 20 000 characters, at most 500 paths, each at most 512 characters.

The paths are compared as text and never opened, listed or resolved on disk; the only files read are
`tools/commit-scopes.md` and `company/data/zakresy-commitow.md`, at fixed places found from this folder. It writes nothing,
starts no program and imports only the standard library. It does not stage, commit or ask git anything.

Exit 0 with JSON on stdout: `proposal`, `commits` (one item per scope — per scope and entity for apps: `scope`,
`write`, `table` — `entity`,
`foundation`, `system` (the company's), or two of them joined by `, ` when the scope's paths came from rows of both
system tables —, `covers`, `notes`, `paths`), `no_scope`, `warnings`, `source`. Exit 1 with `commit_scope: <reason>`
on stderr when the input is refused, a file cannot be read, or a table is not in the shape this script reads — never
half an answer.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                                  # tools/commit-scope → the repository
RULES_REL = "company/data/zakresy-commitow.md"
FOUNDATION_REL = "tools/commit-scopes.md"       # the foundation's table; the core's *Commit Convention* points to it
SECTION = "Commit Convention"

MAX_TEXT = 20_000                                       # characters of `--paths`
MAX_PATHS = 500
MAX_PATH = 512                                          # characters of one path

# Read from a cell of a system table, in the language of its file: the foundation's table is English, the company's
# rules Polish.
MARKS_TWO_MEMBERS = ("two members", "dwa człony")
MARKS_SCRIPT_ONLY = ("written by a script, never by an agent", "pisze skrypt, nie agent")

# The lesson banks, which the cell of the foundation's `lessons` row names in prose. A rule applies only while its
# sentence is in a cell of a system table, and the scope it gives is that row's. Where this repository keeps the
# foundation's skills is its own fact — the foundation's table cannot name it, since a repository made from the
# template keeps them in `skills/`.
FOUNDATION_SKILLS = "skills/"
ANCHOR_ROOT_BANK = "keeps its bank in `lessons/<skill>.yaml`"
ANCHOR_FOLDER_BANK = "keeps its bank in `lessons.yaml` beside its `SKILL.md`"
ANCHOR_BANK_WITH_SKILL = "changes a skill together with its bank"
ROOT_BANK = re.compile(r"^lessons/([^/]+)\.yaml$")
FOLDER_BANK = re.compile(r"^(?:.+/)?skills/[^/]+/lessons\.yaml$")

# The apps of an entity, which the cell of the foundation's `apps` row names in prose: the `apps/` folder directly in
# the folder of an entity row. The rule applies only while its sentence is in a cell of a system table; the scope it
# gives is that row's, and its first member the entity's.
ANCHOR_APPS = "keeps its apps in `apps/` directly in its own folder"
APPS_DIR = "apps/"
ORIGIN = "<origin>"                                     # the first member of two, when a path cannot tell it

SCOPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
SEGMENT = r"[\w.@+-]+"
PATH_TOKEN = re.compile(rf"^(?:{SEGMENT}/)*{SEGMENT}/?$")
FILE_NAME = re.compile(r"^[\w.-]*\w\.[A-Za-z0-9]+$")
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
SEPARATOR = re.compile(r"^:?-+:?$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
DRIVE = re.compile(r"^[A-Za-z]:(?:/|$)")

ASK = "ask; the rules forbid inventing a scope"


class RulesError(Exception):
    """The section or its tables are not in the shape this script reads."""


class InputError(Exception):
    """A path or the input as a whole is refused."""


@dataclass
class Row:
    scope: str
    table: str                          # "entity", "system" (the company's) or "foundation"
    covers: tuple                       # folders ending in "/" and files, relative to the repository root
    cell: str = ""                      # the system row's second cell, as written
    two_members: bool = False
    script_only: bool = False


@dataclass
class Rules:
    rows: list
    entity_parents: tuple               # the folders the entity rows' folders sit in, the root aside
    bank_row: Row | None = None
    root_bank: bool = False
    folder_bank: bool = False
    bank_with_skill: bool = False
    foundation: str | None = None       # the prefix of the row that covers the foundation's skills
    apps_row: Row | None = None         # the row whose cell says where an entity's apps lie
    warnings: list = field(default_factory=list)


PROJECTS_DIR = "projects"


@dataclass
class Found:
    path: str
    row: Row | None = None
    covers: str | None = None
    reason: str | None = None
    skill: str | None = None            # a lesson bank's skill folder
    note: str | None = None
    origin: Row | None = None           # an app's entity row: the first of the scope's two members


# --- reading the rules ----------------------------------------------------------------------------------------------

def _fenced(lines: list) -> list:
    """For each line, whether it lies in a fenced block (a fence's own lines count as fenced)."""
    fenced, fence = [], None
    for line in lines:
        m = FENCE.match(line)
        if m:
            marker = m.group(1)[0] * 3
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            fenced.append(True)
            continue
        fenced.append(fence is not None)
    return fenced


def _section(text: str) -> tuple[list, list]:
    """The lines of the section and, for each, whether it lies in a fenced block."""
    lines = text.splitlines()
    fenced, headings = _fenced(lines), []
    for i, line in enumerate(lines):
        h = None if fenced[i] else HEADING.match(line)
        if h:
            headings.append((i, len(h.group(1)), h.group(2)))
    named = [h for h in headings if h[2] == SECTION]
    if not named:
        raise RulesError(f"{RULES_REL} has no section `{SECTION}`")
    if len(named) > 1:
        raise RulesError(f"{RULES_REL} has {len(named)} sections named `{SECTION}` — which one holds the scopes is "
                         "not established")
    start, level, _ = named[0]
    end = next((i for i, lv, _ in headings if i > start and lv <= level), len(lines))
    return lines[start + 1:end], fenced[start + 1:end]


def _cells(line: str) -> list:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", body)]


def _tables(lines: list, fenced: list, where: str = f"the section `{SECTION}`") -> list:
    blocks, current = [], []
    for line, in_fence in zip(lines, fenced):
        if not in_fence and line.strip().startswith("|"):
            current.append(_cells(line))
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    tables = []
    for block in blocks:
        if len(block) < 2 or not all(SEPARATOR.match(c.replace(" ", "")) for c in block[1]):
            raise RulesError(f"{where} holds lines of `|` that are not a table: `{'|'.join(block[0])[:80]}`")
        tables.append((block[0], block[2:]))
    return tables


def _only_code(cell: str) -> str | None:
    m = re.fullmatch(r"`([^`]+)`", cell.strip())
    return m.group(1).strip() if m else None


def _is_path(token: str) -> bool:
    if not PATH_TOKEN.match(token) or ".." in token.split("/"):
        return False
    return "/" in token or token.startswith(".") or bool(FILE_NAME.match(token))


def leading_paths(cell: str) -> tuple:
    """The paths in backticks of the cell's first clause, outside parentheses and links."""
    text = LINK.sub(lambda m: m.group(1), cell)
    paths, depth, i, n = [], 0, 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "`":
            j = text.find("`", i + 1)
            if j < 0:
                break
            token = text[i + 1:j].strip()
            if depth == 0 and _is_path(token):
                paths.append(token)
            i = j + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and (text.startswith(" — ", i) or (ch == "." and (i + 1 == n or text[i + 1].isspace()))):
            break
        i += 1
    return tuple(dict.fromkeys(paths))


def _system_rows(body: list, table: str) -> list:
    rows = []
    for cells in body:
        where = f"the {table} row `{' | '.join(cells)[:80]}`"
        if len(cells) != 2:
            raise RulesError(f"{where} has {len(cells)} cells, its header 2")
        scope = _only_code(cells[0])
        if not scope or not SCOPE.match(scope):
            raise RulesError(f"{where}: the first cell is not one scope in backticks")
        rows.append(Row(scope, table, leading_paths(cells[1]), cells[1],
                        any(mark in cells[1] for mark in MARKS_TWO_MEMBERS),
                        any(mark in cells[1] for mark in MARKS_SCRIPT_ONLY)))
    return rows


def parse_foundation(text: str) -> tuple[list, list]:
    """The rows of the foundation's table and the warnings: its one table, wherever it stands in the file."""
    lines = text.splitlines()
    tables = _tables(lines, _fenced(lines), FOUNDATION_REL)
    if not tables:
        return [], [f"{FOUNDATION_REL} holds no table of the foundation's system scopes: only the company's rows were "
                    "read — check this tool against the rules"]
    if len(tables) > 1:
        raise RulesError(f"{FOUNDATION_REL} holds {len(tables)} tables; this tool reads one — the foundation's system "
                         "scopes")
    head, body = tables[0]
    if len(head) != 2:
        raise RulesError(f"the table of {FOUNDATION_REL} has {len(head)} columns; this tool reads two — the scope and "
                         "what it covers")
    return _system_rows(body, "foundation"), []


def parse_rules(text: str, foundation_text: str) -> Rules:
    """The company's two tables (`text`, the whole of company/data/zakresy-commitow.md) and the foundation's table (`foundation_text`)."""
    foundation_rows, warnings = parse_foundation(foundation_text)
    lines, fenced = _section(text)
    tables = _tables(lines, fenced)
    if len(tables) != 2:
        raise RulesError(f"the section `{SECTION}` of {RULES_REL} holds {len(tables)} tables; this tool reads two — "
                         "the entities, then the system scopes")
    (entity_head, entity_body), (system_head, system_body) = tables
    folder_col = next((i for i, c in enumerate(entity_head) if c.strip().lower() == "folder"), None)
    if len(entity_head) < 3 or folder_col is None or folder_col == 0:
        raise RulesError(f"the first table of `{SECTION}` has no column `Folder` beside its scope: "
                         f"`{' | '.join(entity_head)[:80]}`")
    if len(system_head) != 2:
        raise RulesError(f"the second table of `{SECTION}` has {len(system_head)} columns; this tool reads two — "
                         "the scope and what it covers")
    rows = []
    for cells in entity_body:
        where = f"the entity row `{' | '.join(cells)[:80]}`"
        if len(cells) != len(entity_head):
            raise RulesError(f"{where} has {len(cells)} cells, its header {len(entity_head)}")
        scope, folder = _only_code(cells[0]), _only_code(cells[folder_col])
        if not scope or not SCOPE.match(scope):
            raise RulesError(f"{where}: the first cell is not one scope in backticks")
        if not folder or not folder.endswith("/") or not _is_path(folder):
            raise RulesError(f"{where}: the folder is not one path in backticks ending in `/`")
        rows.append(Row(scope, "entity", (folder,)))
    rows += foundation_rows + _system_rows(system_body, "system")
    # Rows of one name are one scope: a company row only adds paths to a foundation row, so the scope's markers are
    # those of any of its rows.
    for scope in {r.scope for r in rows if r.table != "entity"}:
        same = [r for r in rows if r.scope == scope and r.table != "entity"]
        two, script = any(r.two_members for r in same), any(r.script_only for r in same)
        for r in same:
            r.two_members, r.script_only = two, script
    parents = []
    for row in rows:
        if row.table == "entity":
            folder = row.covers[0].rstrip("/")
            if "/" in folder:
                parents.append(folder[:folder.rfind("/") + 1])
            # A holder's projects always lie in the same place, so the first one is asked about too.
            if folder.count("/") <= 1:
                parents.append(f"{folder}/{PROJECTS_DIR}/")
    rules = Rules(rows, tuple(dict.fromkeys(parents)), warnings=list(warnings))
    _bank_rules(rules)
    _apps_rule(rules)
    return rules


def _bank_rules(rules: Rules) -> None:
    system = [r for r in rules.rows if r.table != "entity"]
    rules.bank_row = next((r for r in system if ANCHOR_ROOT_BANK in r.cell or ANCHOR_FOLDER_BANK in r.cell), None)
    if rules.bank_row is None:
        rules.warnings.append("no cell of a system table says any more where a skill's lesson bank lies "
                              f"({ANCHOR_ROOT_BANK!r}, {ANCHOR_FOLDER_BANK!r}): lesson banks got the scope of their "
                              "folder — check this tool against the rules")
        return
    cell = rules.bank_row.cell
    rules.root_bank = ANCHOR_ROOT_BANK in cell
    rules.folder_bank = ANCHOR_FOLDER_BANK in cell
    rules.bank_with_skill = ANCHOR_BANK_WITH_SKILL in cell
    for applied, anchor in ((rules.root_bank, ANCHOR_ROOT_BANK), (rules.folder_bank, ANCHOR_FOLDER_BANK),
                            (rules.bank_with_skill, ANCHOR_BANK_WITH_SKILL)):
        if not applied:
            rules.warnings.append(f"the row `{rules.bank_row.scope}` no longer says {anchor!r}: the rule resting on "
                                  "it was not applied — check this tool against the rules")
    found = _covering(rules, FOUNDATION_SKILLS)
    rules.foundation = found[0][2] if found else None


def _apps_rule(rules: Rules) -> None:
    system = [r for r in rules.rows if r.table != "entity"]
    rules.apps_row = next((r for r in system if ANCHOR_APPS in r.cell), None)
    if rules.apps_row is None:
        rules.warnings.append(f"no cell of a system table says any more where an entity's apps lie ({ANCHOR_APPS!r}): "
                              "apps got the scope of their folder — check this tool against the rules")


# --- one path -------------------------------------------------------------------------------------------------------

def _covering(rules: Rules, path: str) -> list:
    """The rows whose folder or file is the longest prefix of the path: [(length, row, cover), …]."""
    best, length = [], -1
    for row in rules.rows:
        for cover in row.covers:
            folder = cover.endswith("/")
            if (folder and (path.startswith(cover) or path == cover[:-1])) or (not folder and path == cover):
                size = len(cover.rstrip("/"))
                if size > length:
                    best, length = [(size, row, cover)], size
                elif size == length:
                    best.append((size, row, cover))
    return best


def _lesson_bank(rules: Rules, path: str) -> Found | None:
    row = rules.bank_row
    if row is None:
        return None
    if rules.root_bank:
        m = ROOT_BANK.match(path)
        if m:
            return Found(path, row, "a foundation skill's lesson bank, lessons/<skill>.yaml",
                         skill=f"{FOUNDATION_SKILLS}{m.group(1)}/")
    if rules.folder_bank and FOLDER_BANK.match(path) and not (rules.foundation and path.startswith(rules.foundation)):
        return Found(path, row, "a skill's lesson bank, lessons.yaml beside its SKILL.md",
                     skill=path[:path.rfind("/") + 1])
    return None


def _app(rules: Rules, path: str) -> tuple | None:
    """An entity's app — the path lies in the `apps/` folder directly in an entity row's folder: (length, Found)."""
    row = rules.apps_row
    if row is None:
        return None
    entities = sorted((r for r in rules.rows if r.table == "entity"), key=lambda r: -len(r.covers[0]))
    for entity in entities:
        folder = entity.covers[0] + APPS_DIR
        if path.startswith(folder) or path == folder[:-1]:
            return len(folder) - 1, Found(path, row, f"an app of the entity `{entity.scope}`, {folder}", origin=entity)
    return None


def resolve(rules: Rules, path: str) -> Found:
    bank = _lesson_bank(rules, path)
    if bank:
        return bank
    matches = _covering(rules, path)
    length = matches[0][0] if matches else -1
    app = _app(rules, path)
    if app:
        size, found = app
        others = list(dict.fromkeys(row.scope for _, row, _ in matches if row.scope != found.row.scope))
        if length < size or not others:
            return found
        if length == size:
            return Found(path, reason="two rows cover it equally (" + ", ".join(f"`{s}`" for s in [found.row.scope]
                                                                                    + others) + f") — {ASK}")
        # a row narrower than the app's folder wins, as anywhere else
    for parent in rules.entity_parents:
        if path.startswith(parent) and "/" in path[len(parent):]:
            folder = parent + path[len(parent):].split("/", 1)[0] + "/"
            if len(folder) - 1 > length:
                return Found(path, reason=f"`{folder}` sits where the table's entities sit, but the table has no row "
                                          f"for it — {ASK}; propose its row")
    if not matches:
        return Found(path, reason=f"no row of the table covers it — {ASK}")
    scopes = list(dict.fromkeys(row.scope for _, row, _ in matches))
    if len(scopes) > 1:
        return Found(path, reason="two rows cover it equally (" + ", ".join(f"`{s}`" for s in scopes) + f") — {ASK}")
    _, row, cover = matches[0]
    return Found(path, row, cover)


# --- the set of paths -----------------------------------------------------------------------------------------------

def _write(row: Row, origin: Row | None = None) -> tuple:
    if row.script_only:
        return None, (f"`{row.scope}` is written only by a script, never by an agent — do not commit under it; "
                      f"{ASK}")
    if row.two_members and origin is not None:
        return f"{origin.scope},{row.scope}", (f"`{row.scope}` has two members: the first is the scope of the entity "
                                               f"whose folder holds it, `{origin.scope}` (`{origin.covers[0]}`), read "
                                               "from its row")
    if row.two_members:
        return f"{ORIGIN},{row.scope}", (f"`{row.scope}` has two members: the first is the scope this work comes "
                                         "from — the author chooses it, a path cannot tell; when it comes from no "
                                         f"scope of the table, `{row.scope}` alone")
    return row.scope, None


def plan(rules: Rules, paths: list) -> dict:
    found = [resolve(rules, p) for p in paths]
    if rules.bank_with_skill:
        for bank in found:
            if not bank.skill:
                continue
            mates = [f for f in found if f.skill is None and f.row is not None and f.path.startswith(bank.skill)]
            if mates:
                bank.row, bank.covers, bank.origin = mates[0].row, mates[0].covers, mates[0].origin
                bank.note = (f"the lesson bank `{bank.path}` goes with its skill `{bank.skill}`: the commit changes "
                             "the skill together with its bank")
    commits, no_scope = {}, []
    for f in found:
        if f.row is None:
            no_scope.append({"path": f.path, "reason": f.reason})
            continue
        write, note = _write(f.row, f.origin)
        key = (f.row.scope, f.origin.scope if f.origin else None)    # apps of two entities are two commits
        group = commits.setdefault(key, {"scope": f.row.scope, "write": write, "table": f.row.table,
                                         "covers": [], "notes": [note] if note else [], "paths": []})
        if f.covers not in group["covers"]:
            group["covers"].append(f.covers)
        if f.row.table not in group["table"].split(", "):
            group["table"] += f", {f.row.table}"
        if f.note:
            group["notes"].append(f.note)
        group["paths"].append(f.path)
    groups = list(commits.values())
    ready = [g for g in groups if g["write"]]
    stuck = len(no_scope) + sum(len(g["paths"]) for g in groups if not g["write"])
    if stuck:
        proposal = f"ask — {stuck} of {len(paths)} path(s) have no scope an agent may give; the rules forbid inventing one"
        if ready:
            proposal += "; the rest: " + ", ".join(f"`{g['write']}`" for g in ready)
    elif len(groups) == 1:
        proposal = f"one commit, scope `{groups[0]['write']}`"
        if groups[0]["write"].startswith(f"{ORIGIN},"):
            proposal += " — choose its first member"
    else:
        proposal = f"{len(groups)} commits, one per scope: " + ", ".join(f"`{g['write']}`" for g in groups)
    count = {table: sum(1 for r in rules.rows if r.table == table) for table in ("foundation", "entity", "system")}
    return {"proposal": proposal, "commits": groups, "no_scope": no_scope, "warnings": list(rules.warnings),
            "source": f"{FOUNDATION_REL}: {count['foundation']} foundation rows; {RULES_REL} → {SECTION}: "
                      f"{count['entity']} entity rows, {count['system']} system rows"}


# --- the input ------------------------------------------------------------------------------------------------------

def normalise(raw: str) -> str:
    path = raw.strip()
    shown = path[:80]
    if not path:
        raise InputError("an empty path")
    if CONTROL.search(path):
        raise InputError(f"the path {shown!r} holds a control character")
    if len(path) > MAX_PATH:
        raise InputError(f"the path `{shown}…` is longer than {MAX_PATH} characters")
    if len(path) >= 2 and path[0] == path[-1] == '"':
        raise InputError(f"the path {shown} looks quoted the way git quotes it — give it as it is "
                         "(git -c core.quotepath=off …), on a line of its own when it holds a space")
    path = path.replace("\\", "/")
    if path.startswith(("/", "~")) or DRIVE.match(path):
        raise InputError(f"the path `{shown}` is not relative to the repository root")
    parts = []
    for segment in path.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            raise InputError(f"the path `{shown}` climbs out with `..`")
        parts.append(segment)
    if not parts:
        raise InputError(f"the path `{shown}` names the repository root itself")
    return "/".join(parts)


def read_paths(positional: list, text: str | None) -> list:
    items = list(positional)
    if text is not None:
        if len(text) > MAX_TEXT:
            raise InputError(f"the paths are longer than {MAX_TEXT} characters")
        items += text.splitlines() if ("\n" in text or "\r" in text) else text.split()
    items = [i for i in items if i.strip()]
    if not items:
        raise InputError("give at least one path")
    if len(items) > MAX_PATHS:
        raise InputError(f"{len(items)} paths — at most {MAX_PATHS} in one call")
    return list(dict.fromkeys(normalise(i) for i in items))


def main(argv: list | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="The commit scope of a set of paths, from the foundation's table of "
                                                 f"commit scopes ({FOUNDATION_REL}) and {RULES_REL}.")
    parser.add_argument("path", nargs="*", help="a path relative to the repository root")
    parser.add_argument("--paths", help="paths separated by white space, or one per line")
    args = parser.parse_args(argv)
    try:
        paths = read_paths(args.path, args.paths)
    except InputError as e:
        print(f"commit_scope: {e}", file=sys.stderr)
        return 1
    texts = {}
    for rel in (FOUNDATION_REL, RULES_REL):
        try:
            texts[rel] = (ROOT / rel).read_text(encoding="utf-8")
        except OSError as e:
            print(f"commit_scope: cannot read {rel}: {e.strerror or e}", file=sys.stderr)
            return 1
    try:
        rules = parse_rules(texts[RULES_REL], texts[FOUNDATION_REL])
    except RulesError as e:
        print(f"commit_scope: {e}", file=sys.stderr)
        return 1
    print(json.dumps(plan(rules, paths), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
