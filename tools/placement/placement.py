#!/usr/bin/env python3
"""placement — where each kind of material lives, and does every file sit in a home the rule set foresees?

The placement rule set (rule R14) is data, not prose: one format, one
file per level of rules, each found by where it lies —

    placement.yaml              the foundation — kinds every deployment has (the entity layout, the
                                registry, the system's own files); no path of the company in it
    <company>/placement.yaml    the company — its own kinds, and the list of its functions the kinds
                                are gathered from (asking each function what it produces, R-new-2)
    <DEPARTMENT>/placement.yaml one department (box) — its kinds, its paths relative to its folder

The company's folder comes from the task contract (`company:`), the departments from the foundation's
layout module — the one answer to "where are the entities" — so no list of either is kept here.

Commands:

    lint     findings in the linter's text format (level, check, path, message, tab-separated) and
             exit convention (0 clean or warnings only, 1 with an ERROR, 2 when the check could not
             run); wired into the linter as the external check `placement` in
             tools/context-lint/config.yaml
    signal   the heartbeat's JSON for the signal `placement-unforeseen`: places no level foresees
             plus kinds recorded with no home
    report   the coverage and availability analysis, as Markdown
    where    which kinds foresee the given paths — existing or about to be written
    view     the merged rule set, one line per kind
             (both say first, in one `uwaga:` line, when the rule set holds errors of shape)

A kind row's `match` lists the paths the checker accepts as its home: globs where `**` is any number
of directories and `*` stays within one, relative to the folder of the file that holds the row; a
pattern starting with `/` is from the repository root. A `*` or `?` that starts a name never matches
a name starting with `_` or `.` — the linter and the entity layout skip such names too — so an
`_index.md`, a `_template.md` or a dot-file is foreseen only by a pattern that names it; `**` still
crosses every directory. Placeholders, outside department files only:
`{entity}` any entity directory, `{department}` any department, `{company}` the company,
`{registry}` the task registry, `{entity:NAME}` the entity whose folder is NAME (unique — lint
check #24). A department speaks only about its own folder, so a box copied to another repository
keeps meaning the same thing (rule `pudelko-nie-kopiuje-fundamentu`).

A department's collections need no rows: what `box.yaml` declares under `collections` — a
folder-shaped collection with the anchor each entity carries, a file-shaped one with one Markdown
file per entity — is read through the layout module and foreseen as it stands, so a new department
needs a placement file of its own only for kinds the standard paths and its marker do not name.
The company holds collections the same way, declared under `collections` in `company.yaml`, and
projects at `<company>/projects/<PROJECT>/`: a project is an entity, so every `{entity}` row
foresees its files with no row of its own, as for a department's project.

The contract of the data and the reasoning: tools/placement/README.md.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# PyYAML's C loader (libyaml) when the interpreter's PyYAML carries it, else SafeLoader, as on the copy
# bundled in tools/_vendor/: the same values, 8-12 times faster (measured 6.12.2026). Read on every
# session start and prompt, by the hooks.
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "placement/1"
FILE_NAME = "placement.yaml"
TASKS_CONTRACT = Path("tools") / "tasks" / "schema.yaml"
LAYOUT_PATH = ROOT / "tools" / "tasks" / "layout.py"

READ_RULES = ("default", "on_demand", "never", "outside")
READ_LABELS = {
    "default": "czytany bez pytania",
    "on_demand": "czytany, gdy zadanie go dotyczy",
    "never": "nieczytany — dociera tylko mostem",
    "outside": "poza repozytorium — przez złącze albo skrypt",
}
KIND_KEYS = {"id", "kind", "function", "home", "match", "read", "bridge", "trust", "freshness", "sync",
             "source", "task"}
KIND_REQUIRED = ("kind", "home", "read", "source")
UNRESOLVED_KEYS = {"kind", "function", "candidates", "source", "task"}
FUNCTION_KEYS = {"id", "name", "department", "who", "confirmed"}
TOP_KEYS = {"schema", "last_updated", "kinds", "unresolved", "functions"}
PLACEHOLDER = re.compile(r"\{([a-z_]+)(?::([^}]+))?\}")
_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class PlacementError(Exception):
    """The check cannot run at all — the message names why."""


@dataclass
class Kind:
    level: str              # "foundation" | "company" | the department's folder name
    file: str               # repository-relative path of the placement file holding the row
    position: int           # 1-based position among the file's kinds
    kind: str
    home: str
    read: str
    function: str | None
    match: list[str]
    bridge: str | None
    sync: str | None
    regex: re.Pattern | None = None
    id: str | None = None   # optional, kebab-case, unique in the merged rule set — what a tool names a kind by

    @property
    def anywhere(self) -> bool:
        """A kind that may lie in any folder (`**/_index.md`) says nothing about the folder itself."""
        return bool(self.match) and all(m.startswith("**/") for m in self.match)


@dataclass
class Unresolved:
    level: str
    file: str
    kind: str
    function: str | None
    candidates: list[str]
    source: str
    task: str | None


@dataclass
class Function:
    id: str
    name: str
    department: str | None
    confirmed: object


@dataclass
class RuleSet:
    kinds: list[Kind] = field(default_factory=list)
    unresolved: list[Unresolved] = field(default_factory=list)
    functions: list[Function] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)   # (path, message)
    warnings: list[tuple[str, str]] = field(default_factory=list)
    files: list[str] = field(default_factory=list)                 # placement files read


# --- where the levels are -----------------------------------------------------

_layout_module = None


def _layout():
    """layout.py, loaded once under a name of its own so nothing on sys.path is shadowed."""
    global _layout_module
    if _layout_module is None:
        spec = importlib.util.spec_from_file_location("placement_layout", LAYOUT_PATH)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # its dataclasses look their module up by name
        try:
            spec.loader.exec_module(module)
        except Exception as exc:  # noqa: BLE001 — reported as the check not running
            sys.modules.pop(spec.name, None)
            raise PlacementError(f"cannot load {LAYOUT_PATH}: {exc}") from exc
        _layout_module = module
    return _layout_module


@dataclass
class Places:
    """What the placeholders resolve to — every value repository-relative, forward slashes."""
    entities: list[str]
    departments: list[str]
    company: str | None
    registry: str
    names: dict[str, list[str]]     # casefolded folder name → entity paths carrying it
    # every collection a holder declares: a department in its box.yaml, the company in company.yaml
    collections: list["CollectionPlace"] = field(default_factory=list)


@dataclass(frozen=True)
class CollectionPlace:
    """One collection of a holder of projects and collections, repository-relative."""
    holder: str             # the department's folder, or the company's
    path: str               # the collection's folder
    shape: str              # "folder" | "file"
    anchor: str | None      # folder-shaped only: the anchor file each entity carries
    declared_in: str        # the file that declares it: box.yaml, or company.yaml
    company: bool = False   # declared by the company, not by a department


def load_places(root: Path) -> Places:
    layout = _layout()
    contract = root / TASKS_CONTRACT
    try:
        schema = layout.load_schema(contract)
        lay = layout.load(root, schema)
    except Exception as exc:  # noqa: BLE001
        raise PlacementError(f"cannot read the entity layout from {TASKS_CONTRACT}: {exc}") from exc
    rel = lambda p: layout.rel(root, p)  # noqa: E731
    company = lay.company_entity()
    return Places(
        entities=[rel(p) for p in lay.folder_entities()],
        departments=[rel(d.path) for d in lay.departments],
        company=rel(company) if company is not None else None,
        registry=str(schema.get("registry_path") or "registry/tasks").strip("/"),
        names={k: [rel(p) for p in v] for k, v in lay.entity_names().items()},
        collections=[CollectionPlace(rel(d.path), rel(c.path), c.shape, c.anchor, rel(d.marker),
                                     company=company is not None and d.path == company)
                     for d in lay.holders() for c in d.collections],
    )


def placement_files(root: Path, places: Places) -> list[tuple[str, str, str]]:
    """(level, file, base folder) for every placement file there is, most specific first.

    Departments before the company before the foundation: a file is counted towards the first
    kind that foresees it, and the narrower rule names it better (R14 — the general rule catches
    everything, the specific one makes it concrete).
    """
    out = []
    for dept in places.departments:
        if (root / dept / FILE_NAME).is_file():
            out.append((Path(dept).name, f"{dept}/{FILE_NAME}", dept))
    if places.company and (root / places.company / FILE_NAME).is_file():
        out.append(("company", f"{places.company}/{FILE_NAME}", places.company))
    out.append(("foundation", FILE_NAME, ""))
    return out


# --- patterns -----------------------------------------------------------------

def _alternation(paths: list[str]) -> str:
    if not paths:
        return r"(?!)"  # matches nothing: a placeholder with no value foresees no file
    return "(?:" + "|".join(re.escape(p) for p in sorted(paths, key=len, reverse=True)) + ")"


# A wildcard that starts a name leaves out names starting with `_` or `.` — an index, a template, a
# dot-file — as the linter and the entity layout do: such a file is foreseen only by a pattern that
# names it (`**/_index.md`), not by `prospects/*.md` written for the entities beside it.
NAME_START = r"(?![_.])"


def _starts_name(pat: str, i: int) -> bool:
    return i == 0 or pat[i - 1] == "/"


def compile_pattern(pattern: str, base: str, level: str, places: Places) -> str:
    """The regular expression a pattern stands for, anchored at the repository root.

    Raises ValueError with a message for a person when the pattern cannot mean anything.
    """
    pat = pattern.strip()
    if not pat:
        raise ValueError("empty pattern")
    department_file = level not in ("foundation", "company")
    if pat.startswith("{") or pat.startswith("/"):
        if department_file:
            raise ValueError(f"`{pattern}` reaches outside the department — a department file "
                             "speaks only about its own folder")
        pat = pat.lstrip("/")
    elif base:
        pat = f"{base}/{pat}"
    if pat.endswith("/"):
        pat += "**"
    out = []
    i = 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:[^/]+/)*")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append(NAME_START + "[^/]*" if _starts_name(pat, i) else "[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append(NAME_START + "[^/]" if _starts_name(pat, i) else "[^/]")
            i += 1
        elif pat[i] == "{":
            m = PLACEHOLDER.match(pat, i)
            if not m:
                raise ValueError(f"`{pattern}`: an unclosed or malformed placeholder")
            if department_file:
                raise ValueError(f"`{pattern}`: placeholders belong to the foundation and the "
                                 "company — a department file names its own paths")
            out.append(_placeholder(m.group(1), m.group(2), pattern, places))
            i = m.end()
        else:
            out.append(re.escape(pat[i]))
            i += 1
    return "".join(out)


def _placeholder(name: str, arg: str | None, pattern: str, places: Places) -> str:
    if name == "entity" and arg is None:
        return _alternation(places.entities)
    if name == "entity":
        found = places.names.get(arg.casefold(), [])
        if not found:
            raise ValueError(f"`{pattern}`: no entity has the folder `{arg}` — the row foresees "
                             "nothing; rename the placeholder after a move")
        return _alternation(found)
    if name == "department" and arg is None:
        return _alternation(places.departments)
    if name == "company" and arg is None:
        return _alternation([places.company] if places.company else [])
    if name == "registry" and arg is None:
        return _alternation([places.registry])
    raise ValueError(f"`{pattern}`: unknown placeholder `{{{name}{':' + arg if arg else ''}}}` — "
                     "known: {entity}, {entity:NAME}, {department}, {company}, {registry}")


# --- reading the rule set -----------------------------------------------------

def _text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def read_rule(value) -> str | None:
    """The read rule's token — the word before an optional ` — explanation`."""
    text = _text(value)
    if text is None:
        return None
    token = re.split(r"\s+[—–-]\s+|\s", text, maxsplit=1)[0]
    return token if token in READ_RULES else None


def load(root: Path) -> tuple[RuleSet, Places]:
    places = load_places(root)
    rules = RuleSet()
    if not (root / FILE_NAME).is_file():
        rules.errors.append((FILE_NAME, "the foundation's placement rule set is missing — without it "
                                        "no file has a home and every one would be reported"))
    for level, rel_file, base in placement_files(root, places):
        path = root / rel_file
        if not path.is_file():
            continue
        rules.files.append(rel_file)
        try:
            data = yaml.load(path.read_text(encoding="utf-8"), Loader=LOADER)  # noqa: S506 — a safe loader
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            rules.errors.append((rel_file, f"unreadable ({exc.__class__.__name__}) — its kinds are "
                                           "not counted, so its files look unforeseen"))
            continue
        _read_file(rules, data, level, rel_file, base, places)
    # A holder's own rows name its collections first, the foundation's standard paths last: a department's
    # derived kinds go before the company's rows, the company's own before the foundation's.
    first_general = next((i for i, k in enumerate(rules.kinds)
                          if k.level in ("company", "foundation")), len(rules.kinds))
    rules.kinds[first_general:first_general] = collection_kinds(places, company=False)
    first_foundation = next((i for i, k in enumerate(rules.kinds)
                             if k.level == "foundation"), len(rules.kinds))
    rules.kinds[first_foundation:first_foundation] = collection_kinds(places, company=True)
    _check_functions(rules)
    _check_ids(rules)
    return rules, places


def _check_ids(rules: RuleSet) -> None:
    """A kind's `id` is how a tool names it — the onboarding tool's probe of a block's home among them —
    so one id names one kind in the whole merged rule set."""
    seen: dict[str, Kind] = {}
    for k in rules.kinds:
        if not k.id:
            continue
        if k.id in seen:
            rules.errors.append((k.file, f"„{k.kind[:60]}”: `id: {k.id}` already names „{seen[k.id].kind[:60]}” "
                                         f"in {seen[k.id].file}"))
        else:
            seen[k.id] = k


def kind_by_id(rules: RuleSet, kind_id: str) -> Kind | None:
    """The kind whose row carries this `id`, or None."""
    return next((k for k in rules.kinds if k.id == kind_id), None)


def collection_kinds(places: Places, company: bool = False) -> list[Kind]:
    """The kinds a holder's declaration lists as collections — foreseen without a row.

    A department declares them in its box.yaml, the company (`company=True`) in company.yaml. The
    declaration is the one home of what a holder keeps as entities; repeating it in the holder's
    placement file would be a second copy that drifts. A folder-shaped collection contributes its
    anchor file (the entity's insides are entity homes anyway); a file-shaped one, a Markdown file
    per entity. Placed after the holder's own rows, so a row the holder wrote — with its sync and
    read rule — still names the file first: a department's before the company's, the company's
    before the foundation's.
    """
    out = []
    for c in places.collections:
        if c.company != company:
            continue
        name = Path(c.path).name
        if c.shape == "file":
            pattern, kind = f"{c.path}/*.md", f"encja kolekcji `{name}` — jeden plik Markdown na encję"
        elif c.anchor:
            pattern, kind = f"{c.path}/*/{c.anchor}", f"encja kolekcji `{name}` — karta `{c.anchor}` w folderze encji"
        else:
            continue
        regex = re.compile(compile_pattern("/" + pattern, "", "foundation", places))
        level = "company" if company else Path(c.holder).name
        whose = "Firmy" if company else "działu"
        out.append(Kind(level, c.declared_in, 0, kind,
                        f"{pattern} — kolekcja zadeklarowana w {Path(c.declared_in).name} {whose}",
                        "on_demand", None, [pattern], None, None, regex))
    return out


def _read_file(rules: RuleSet, data, level: str, rel_file: str, base: str, places: Places) -> None:
    err = lambda msg: rules.errors.append((rel_file, msg))  # noqa: E731
    if not isinstance(data, dict):
        err("not a mapping of fields")
        return
    if data.get("schema") != SCHEMA:
        err(f"`schema: {data.get('schema')}` — expected `{SCHEMA}` (format: tools/placement/README.md)")
        return
    for key in sorted(set(data) - TOP_KEYS):
        err(f"unknown key `{key}` — known: {', '.join(sorted(TOP_KEYS))}")
    if data.get("functions") is not None and level != "company":
        err("`functions` belongs to the company's file — the list of functions is one, for the "
            "whole company")
    for i, raw in enumerate(data.get("functions") or [], 1):
        if not isinstance(raw, dict) or not _ID.match(str(raw.get("id") or "")) \
                or not _text(raw.get("name")):
            err(f"function {i}: needs `id` (kebab-case) and `name`")
            continue
        for key in sorted(set(raw) - FUNCTION_KEYS):
            err(f"function `{raw['id']}`: unknown key `{key}`")
        rules.functions.append(Function(str(raw["id"]), str(raw["name"]).strip(),
                                        _text(raw.get("department")), raw.get("confirmed")))
    kinds = data.get("kinds")
    if not isinstance(kinds, list):
        err("`kinds` must be a list of rows")
        kinds = []
    for i, raw in enumerate(kinds, 1):
        where = f"kind {i}"
        if not isinstance(raw, dict):
            err(f"{where}: not a mapping of fields")
            continue
        label = _text(raw.get("kind")) or ""
        if label:
            where = f"kind {i} („{label[:60]}”)"
        for key in sorted(set(raw) - KIND_KEYS):
            err(f"{where}: unknown key `{key}`")
        missing = [k for k in KIND_REQUIRED if not _text(raw.get(k))]
        if missing:
            err(f"{where}: missing {', '.join(missing)}")
            continue
        read = read_rule(raw.get("read"))
        if read is None:
            err(f"{where}: `read` starts with none of {', '.join(READ_RULES)}")
            continue
        kind_id = _text(raw.get("id"))
        if kind_id is not None and not _ID.match(kind_id):
            err(f"{where}: `id: {kind_id}` is not kebab-case")
            continue
        match = raw.get("match") or []
        if isinstance(match, str):
            match = [match]
        if not isinstance(match, list) or not all(isinstance(m, str) for m in match):
            err(f"{where}: `match` must be a list of path patterns")
            continue
        if read == "outside" and match:
            err(f"{where}: `read: outside` with `match` — a home outside the repository has no "
                "path in it")
            continue
        regex = None
        if match:
            parts = []
            for pattern in match:
                try:
                    parts.append(compile_pattern(pattern, base, level, places))
                except ValueError as exc:
                    err(f"{where}: {exc}")
            if len(parts) != len(match):
                continue
            regex = re.compile("|".join(f"(?:{p})" for p in parts))
        rules.kinds.append(Kind(level, rel_file, i, label, _text(raw.get("home")), read,
                                _text(raw.get("function")), match, _text(raw.get("bridge")),
                                _text(raw.get("sync")), regex, kind_id))
    for i, raw in enumerate(data.get("unresolved") or [], 1):
        if not isinstance(raw, dict) or not _text(raw.get("kind")) or not _text(raw.get("source")):
            err(f"unresolved {i}: needs `kind` and `source`")
            continue
        for key in sorted(set(raw) - UNRESOLVED_KEYS):
            err(f"unresolved {i}: unknown key `{key}`")
        candidates = raw.get("candidates") or []
        rules.unresolved.append(Unresolved(level, rel_file, _text(raw.get("kind")),
                                           _text(raw.get("function")),
                                           [str(c) for c in candidates] if isinstance(candidates, list)
                                           else [str(candidates)],
                                           _text(raw.get("source")), _text(raw.get("task"))))


def department_function(rules: RuleSet, level: str) -> str | None:
    for f in rules.functions:
        if f.department == level:
            return f.id
    return None


def function_of(rules: RuleSet, row) -> str | None:
    """A row's function: its own, else the one the company's list gives its department."""
    if row.function:
        return row.function
    if row.level not in ("foundation", "company"):
        return department_function(rules, row.level)
    return None


def _check_functions(rules: RuleSet) -> None:
    if not rules.functions:
        return
    known = {f.id for f in rules.functions}
    for row in [*rules.kinds, *rules.unresolved]:
        if row.function and row.function not in known:
            rules.errors.append((row.file, f"„{row.kind[:60]}”: function `{row.function}` is not in "
                                           "the company's list of functions"))
        if row.level == "foundation" and row.function:
            rules.errors.append((row.file, f"„{row.kind[:60]}”: a foundation row names no company "
                                           "function — it holds in every deployment"))
    department_files = {r.level: r.file for r in rules.kinds if r.level not in ("foundation", "company")}
    for level, file in sorted(department_files.items()):
        if department_function(rules, level) is None:
            rules.warnings.append((file, f"department {level} has no function in the company's list "
                                         "— its kinds count towards no function"))


# --- the files ----------------------------------------------------------------

GITLINK_MODE = "160000"   # a submodule's entry in the index
SYMLINK_MODE = "120000"


def _git_out(proc: subprocess.Popen, what: str) -> str:
    out, err = proc.communicate()
    if proc.returncode:
        raise PlacementError(f"git {what} failed: {err.decode('utf-8', errors='replace').strip()}")
    return out.decode("utf-8", errors="replace")


def repository_files(root: Path) -> list[str]:
    """Every file of the working tree git does not ignore — tracked and new alike.

    Two questions to git, asked at once: the list (`ls-files`, tagged with `-t` and with each tracked
    entry's mode from `--stage`) and the tracked entries the disk no longer matches — gone, changed in
    type or in content (`diff-files --diff-filter=DMT`, which git answers from its index with parallel,
    cached reads of the disk). A submodule is told by its mode, a nested repository nobody tracks comes
    as a folder ending in `/`; the disk is asked only where git cannot tell — an entry the disk no
    longer matches (a file may have become a link to a folder, or a broken one), a link (it may point
    at a folder), an entry git does not check out (skip-worktree) and a new file nobody tracks. Asking the disk for every one of thirty
    thousand paths took seconds on Windows, and so does `ls-files --deleted`, which reads them one by
    one too.
    """
    git = ["git", "-c", "core.quotepath=off"]
    try:
        gone = subprocess.Popen([*git, "diff-files", "-z", "--name-only", "--diff-filter=DMT"],
                                cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        raise PlacementError(f"git diff-files failed: {exc}") from exc
    try:
        listed = subprocess.Popen([*git, "ls-files", "-z", "-t", "--stage", "--others", "--exclude-standard"],
                                  cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        gone.kill()
        gone.communicate()
        raise PlacementError(f"git ls-files failed: {exc}") from exc
    records = _git_out(listed, "ls-files").split("\0")
    changed = set(_git_out(gone, "diff-files").split("\0"))
    files: set[str] = set()
    for record in records:
        tag, _, rest = record.partition(" ")
        if not rest:
            continue
        if tag == "?":                 # nobody tracks it: a file, or a nested repository's folder
            if not rest.endswith("/") and (root / rest).is_file():
                files.add(rest)
            continue
        meta, _, name = rest.partition("\t")
        if not name:
            continue
        mode = meta.split(" ", 1)[0]
        if mode == GITLINK_MODE:
            continue
        if (name in changed or mode == SYMLINK_MODE or tag == "S") and not (root / name).is_file():
            continue
        files.add(name)
    return sorted(files)


KEEP_FILE = ".gitkeep"


def probes(path: str) -> list[str]:
    """The paths that stand for `path` when kinds are matched.

    A `.gitkeep` holds an empty directory open, so it stands for its directory: it is foreseen
    when some kind has its home there — a Markdown file in that directory would be foreseen — and
    unforeseen when the directory itself is (an empty `offers/` nobody declared).
    """
    head, _, name = path.rpartition("/")
    if name != KEEP_FILE:
        return [path]
    return [path, f"{head}/placeholder.md" if head else "placeholder.md"]


def first_kind(rules: RuleSet, path: str) -> Kind | None:
    candidates = probes(path)
    for k in rules.kinds:
        if k.regex is not None and any(k.regex.fullmatch(p) for p in candidates):
            return k
    return None


def all_kinds(rules: RuleSet, path: str) -> list[Kind]:
    candidates = probes(path)
    return [k for k in rules.kinds
            if k.regex is not None and any(k.regex.fullmatch(p) for p in candidates)]


def classify(rules: RuleSet, files: list[str]) -> tuple[dict[int, int], list[str], set[str]]:
    """Files counted per kind (by id of the row object), the files no kind foresees, and the
    files whose kind may lie anywhere — those do not make their folder a foreseen one."""
    counts: dict[int, int] = {}
    unforeseen = []
    loose = set()
    for f in files:
        k = first_kind(rules, f)
        if k is None:
            unforeseen.append(f)
            continue
        counts[id(k)] = counts.get(id(k), 0) + 1
        if k.anywhere:
            loose.add(f)
    return counts, unforeseen, loose


def group_unforeseen(files: list[str], unforeseen: list[str], loose: set[str] = frozenset()) -> dict[str, int]:
    """One place per wholly-unforeseen directory: its topmost directory holding no foreseen file.

    Files lying directly in a directory that also holds foreseen ones make one place, `dir/*` —
    two hundred files of one wrong kind are one finding, not two hundred. A file in the
    repository root is its own place. A file of a kind that may lie anywhere (`loose` — an index, a
    `.gitignore`) does not make its folder foreseen: a folder nobody declared stays one finding even
    with an `_index.md` in it.
    """
    bad = set(unforeseen)
    has_foreseen = set()
    for f in files:
        if f in bad or f in loose:
            continue
        parts = f.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            has_foreseen.add("/".join(parts[:i]))
    places: dict[str, int] = {}
    for f in unforeseen:
        parts = f.split("/")[:-1]
        anchor = "/".join(parts) + "/*" if parts else f
        for i in range(1, len(parts) + 1):
            d = "/".join(parts[:i])
            if d not in has_foreseen:
                anchor = d + "/"
                break
        places[anchor] = places.get(anchor, 0) + 1
    return dict(sorted(places.items()))


# --- commands -----------------------------------------------------------------

SHAPE_ERRORS_SHOWN = 10


def shape_warning(rules: RuleSet) -> str | None:
    """One line naming the rule set's errors of shape, or None when it has none.

    A row the checker cannot read foresees nothing, so `where` and `view` answered beside such an error would read as
    settled while a home is missing from them; the line says so before the answer (`lint` reports the same errors as
    ERRORs of `placement:schema`).
    """
    if not rules.errors:
        return None
    files = list(dict.fromkeys(path for path, _ in rules.errors))
    shown = "; ".join(f"{path}: {message}" for path, message in rules.errors[:SHAPE_ERRORS_SHOWN])
    more = (f"; … i {len(rules.errors) - SHAPE_ERRORS_SHOWN} więcej"
            if len(rules.errors) > SHAPE_ERRORS_SHOWN else "")
    return (f"uwaga: rozpiska ma {len(rules.errors)} błąd(ów) kształtu w {', '.join(files)} — wiersz z błędem nie jest "
            f"liczony, więc niżej go nie ma, a „nieprzewidziane” może wynikać z błędu, a nie z braku domu "
            f"({shown}{more})")


def emit(level: str, check: str, path: str, message: str) -> None:
    print(f"{level}\t{check}\t{path}\t{message}")


def cmd_lint(root: Path) -> int:
    try:
        rules, _ = load(root)
        files = repository_files(root)
    except PlacementError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    for path, msg in rules.errors:
        emit("ERROR", "schema", path, msg)
    for path, msg in rules.warnings:
        emit("WARN", "schema", path, msg)
    _, unforeseen, loose = classify(rules, files)
    for place, count in group_unforeseen(files, unforeseen, loose).items():
        what = f"{count} file(s)" if place.endswith(("/", "/*")) else "a file"
        emit("WARN", "unforeseen", place,
             f"{what} in a place the placement rule set does not foresee — add the kind to the "
             "rule set of its level, with the rule that sets it in `source`, or move the material "
             "to the home of its kind (`tools/py tools/placement/placement.py where <path>`)")
    for u in rules.unresolved:
        cands = "; ".join(u.candidates) if u.candidates else "none named"
        emit("WARN", "homeless", u.file,
             f"no home for „{u.kind}” — candidates: {cands}; a decision settles it ({u.source})")
    return 1 if rules.errors else 0


def cmd_where(root: Path, paths: list[str]) -> int:
    try:
        rules, _ = load(root)
    except PlacementError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    note = shape_warning(rules)
    if note:
        print(note)
    for raw in paths:
        p = Path(raw)
        if p.is_absolute():
            try:
                p = p.resolve().relative_to(root)
            except ValueError:
                print(f"{raw}: outside the repository")
                continue
        path = os.path.normpath(p.as_posix()).replace(os.sep, "/")
        found = all_kinds(rules, path)
        if not found:
            print(f"{path}: nieprzewidziane — żaden rodzaj rozpiski nie ma tu domu")
            continue
        print(f"{path}:")
        for k in found:
            print(f"  [{k.level}] {k.kind} — dom: {k.home} · odczyt: {k.read} ({k.file})")
    return 0


def cmd_view(root: Path, function: str | None) -> int:
    try:
        rules, _ = load(root)
    except PlacementError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print("# Rozpiska rozmieszczenia — widok złączony\n")
    note = shape_warning(rules)
    if note:
        print(note + "\n")
    print("Poziomy od najwęższego: dział (z kolekcjami z box.yaml) → Firma (z kolekcjami z company.yaml) → fundament. Pliki: "
          + ", ".join(f"`{f}`" for f in rules.files) + ".\n")
    sources = list(dict.fromkeys([*(k.file for k in rules.kinds), *rules.files]))
    for level_file in sources:
        rows = [k for k in rules.kinds if k.file == level_file
                and (function is None or function_of(rules, k) == function)]
        homeless = [u for u in rules.unresolved if u.file == level_file
                    and (function is None or function_of(rules, u) == function)]
        if not rows and not homeless:
            continue
        print(f"## `{level_file}`\n")
        for k in rows:
            print(f"- {k.kind} → {k.home} · {k.read}")
        for u in homeless:
            print(f"- ⚠️ bez domu: {u.kind} — kandydaci: {'; '.join(u.candidates) or 'brak'}")
        print()
    return 0


def cmd_signal(root: Path) -> int:
    """The heartbeat's JSON: value, details, items."""
    import json
    try:
        rules, _ = load(root)
        files = repository_files(root)
    except PlacementError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    _, unforeseen, loose = classify(rules, files)
    places = group_unforeseen(files, unforeseen, loose)
    items = [{"what": "miejsce", "where": place, "files": n} for place, n in places.items()]
    items += [{"what": "rodzaj bez domu", "where": u.file, "files": 0, "kind": u.kind}
              for u in rules.unresolved]
    print(json.dumps({
        "value": len(places) + len(rules.unresolved),
        "details": {"places": len(places), "files": len(unforeseen),
                    "homeless": len(rules.unresolved), "errors": len(rules.errors)},
        "items": items,
    }, ensure_ascii=False))
    return 0


def cmd_report(root: Path) -> int:
    try:
        rules, _ = load(root)
        files = repository_files(root)
    except PlacementError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    counts, unforeseen, loose = classify(rules, files)
    places = group_unforeseen(files, unforeseen, loose)
    out = []
    w = out.append
    w("# Rozpiska rozmieszczenia — pokrycie i dostępność\n")
    w("Policzone skryptem `tools/py tools/placement/placement.py report` z plików repozytorium "
      "(śledzonych i nowych, bez ignorowanych przez gita). Plik liczy się do pierwszego rodzaju, "
      "który go przewiduje, w kolejności dział → Firma → fundament.\n")
    if rules.errors:
        w(f"⚠️ Rozpiska ma {len(rules.errors)} błąd(ów) kształtu — ich wiersze nie są liczone "
          "(`placement.py lint`).\n")
    w("## Pokrycie plików\n")
    w(f"- plików: {len(files)}; przewidzianych przez rozpiskę: {len(files) - len(unforeseen)}; "
      f"nieprzewidzianych: {len(unforeseen)} w {len(places)} miejscach")
    w(f"- rodzajów z domem: {len(rules.kinds)}; bez domu: {len(rules.unresolved)}; "
      f"plików rozpiski: {len(rules.files)}\n")
    if places:
        w("| Miejsce, którego rozpiska nie przewiduje | Plików |")
        w("|---|---:|")
        for place, n in places.items():
            w(f"| `{place}` | {n} |")
        w("")
    w("## Funkcje firmy i ich rodzaje\n")
    if not rules.functions:
        w("Firma nie ma listy funkcji — rodzajów nie zebrano od strony firmy.\n")
    else:
        w("| Funkcja | Dział | Rodzaje z domem | Bez domu | Lista potwierdzona |")
        w("|---|---|---:|---:|---|")
        for f in rules.functions:
            n_home = sum(1 for k in rules.kinds if function_of(rules, k) == f.id)
            n_none = sum(1 for u in rules.unresolved if function_of(rules, u) == f.id)
            conf = "tak" if f.confirmed else "nie"
            w(f"| {f.name} (`{f.id}`) | {f.department or '—'} | {n_home} | {n_none} | {conf} |")
        n_generic = sum(1 for k in rules.kinds if function_of(rules, k) is None)
        w(f"\nRodzajów wspólnych dla każdej funkcji (wiersze fundamentu i Firmy bez funkcji): "
          f"{n_generic}.\n")
    w("## Rodzaje bez domu\n")
    if rules.unresolved:
        for u in rules.unresolved:
            cands = "; ".join(u.candidates) if u.candidates else "brak"
            task = f" · zadanie: {u.task}" if u.task else ""
            fn = function_of(rules, u) or "—"
            w(f"- **{u.kind}** (funkcja: {fn}; `{u.file}`) — kandydaci: {cands}. Źródło: {u.source}{task}")
    else:
        w("Brak.")
    w("")
    w("## Dostępność domów\n")
    w("| Reguła odczytu | Znaczy | Rodzajów | Plików |")
    w("|---|---|---:|---:|")
    for rule in READ_RULES:
        rows = [k for k in rules.kinds if k.read == rule]
        n_files = sum(counts.get(id(k), 0) for k in rows)
        w(f"| `{rule}` | {READ_LABELS[rule]} | {len(rows)} | {n_files} |")
    w("")
    no_bridge = [k for k in rules.kinds if k.read == "never" and not k.bridge]
    w("### Domy nieczytane bez mostu\n")
    w("Rodzaj z regułą `never` dociera do agenta tylko mostem — ekstrakcją do plików czytanych. "
      "Wiersz bez pola `bridge` nie mówi, którędy:\n")
    if no_bridge:
        for k in no_bridge:
            w(f"- {k.kind} — `{k.file}`")
    else:
        w("Brak.")
    w("")
    no_sync = [k for k in rules.kinds if k.read == "outside" and not k.sync]
    w("### Domy poza repozytorium bez wariantu źródła prawdy\n")
    if no_sync:
        for k in no_sync:
            w(f"- {k.kind} — `{k.file}`")
    else:
        w("Brak.")
    w("")
    empty = [k for k in rules.kinds if k.regex is not None and not counts.get(id(k))
             and not any(k.regex.fullmatch(f) for f in files)]
    w("### Domy, w których dziś nie leży żaden plik\n")
    w("Informacyjnie — pusty dom nie jest błędem, ale wzorzec, który nic nie łapie, może też być "
      "literówką:\n")
    if empty:
        for k in empty:
            w(f"- {k.kind} — `{', '.join(k.match)}` (`{k.file}`)")
    else:
        w("Brak.")
    w("")
    w("## Pliki na rodzaj\n")
    w("| Poziom | Rodzaj | Odczyt | Plików |")
    w("|---|---|---|---:|")
    for k in rules.kinds:
        if k.regex is None:
            continue
        w(f"| {k.level} | {k.kind} | `{k.read}` | {counts.get(id(k), 0)} |")
    print("\n".join(out))
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT), help="repository root (default: this repository)")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("lint", help="findings in the linter's text format")
    sub.add_parser("signal", help="the heartbeat's JSON for the signal placement-unforeseen")
    sub.add_parser("report", help="coverage and availability analysis, as Markdown")
    p_where = sub.add_parser("where", help="which kinds foresee the given paths")
    p_where.add_argument("paths", nargs="+")
    p_view = sub.add_parser("view", help="the merged rule set, one line per kind")
    p_view.add_argument("--function", default=None, help="only the kinds of one company function")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    if args.command == "lint":
        return cmd_lint(root)
    if args.command == "signal":
        return cmd_signal(root)
    if args.command == "report":
        return cmd_report(root)
    if args.command == "where":
        return cmd_where(root, args.paths)
    return cmd_view(root, args.function)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
