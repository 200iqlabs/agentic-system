#!/usr/bin/env python3
"""
Create a department (a box) from the foundation's skeleton — every file in one deterministic step.

    tools/py tools/box-skeleton/create.py --name NAME --prefix PREFIX --goal "one sentence" \\
        [--process ID ...] [--owner-role ROLE] \\
        [--department-root PATH] [--date YYYY-MM-DD] [--root PATH] [--schema PATH] [--dry-run]
    tools/py tools/box-skeleton/create.py --check --name NAME [--root PATH] [--schema PATH]

What it writes:

    <department root>/<NAME>/<every file of skeleton/>   `.tmpl` dropped, placeholders filled
    <department root>/<NAME>/onboarding/                  made even when the skeleton puts nothing there
    <department root>/_index.md                           one new row

On success it prints every path it wrote, one per line, and exits 0; a directory ends in `/`. On a
refusal it prints every reason, one per line, writes nothing and exits 1. `--dry-run` prints the same
paths and the diff of the index, and writes nothing. `--check` reads a department made by this script
and says whether every file the skeleton gives is there, with no placeholder left (exit 0 or 1).

**The skeleton is not in this file.** It is the tree `skeleton/` beside it, copied whole: a file
another change adds there — an onboarding block, an extension file — reaches every new department
with no edit here. Placeholders are `{{KEY}}`; lines between `{{#KEY}}` and `{{/KEY}}` stay only when
KEY has a value, lines between `{{^KEY}}` and `{{/KEY}}` only when it has none, and a file whose path
holds a key with no value is not created. A key the script does not know, or a key with no value left
outside its block, is `template drift` and nothing is written. The contract in full: README.md.

Where the departments are comes from `tools/tasks/layout.py` and the task contract, the same answer
the generator, the linter and the link graph get. Every check runs before anything is written.
"""

from __future__ import annotations

import argparse
import difflib
import importlib.util
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
SKELETON = TOOL_DIR / "skeleton"
# <T>/tools/box-skeleton/create.py -> parents[1] is the root of the repository the tool lies in.
TOOL_ROOT = TOOL_DIR.parents[1]
sys.path.insert(0, str(TOOL_ROOT / "tools" / "tasks"))
import layout  # noqa: E402

import yaml  # noqa: E402

SUFFIX = ".tmpl"
INDEX = "_index.md"
MARKER = "box.yaml"
RULES = "rules.yaml"
NEW_STATUS = "Active"
# Folders every department gets at once, because the foundation's tools look for them by path:
# onboarding reads <department>/onboarding/. Git keeps no empty folder, so
# one left empty enters the repository with its first file.
ALWAYS_DIRS = ("onboarding",)
FOUNDATION_PREFIX = "sa"
UNSET_ROLE = "unsettled"
SKIPPED_NAMES = {"__pycache__", ".DS_Store"}

REQUIRED_KEYS = ("NAME", "PREFIX", "GOAL", "DATE", "OWNER_ROLE", "DEPT_PATH", "ROOT_REL")
OPTIONAL_KEYS = ("PROCESSES", "PROCESSES_TEXT")
KNOWN_KEYS = set(REQUIRED_KEYS) | set(OPTIONAL_KEYS)

PLACEHOLDER = re.compile(r"\{\{([A-Za-z_]+)\}\}")
BLOCK = re.compile(r"^\s*\{\{([#^/])([A-Za-z_]+)\}\}\s*$")
# Words of the name may be joined by one `-` (`SALES-ACME`): never at either end, never two in a row.
NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*(?:-[A-Z0-9][A-Z0-9_]*)*$")
KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SEPARATOR = re.compile(r"^\s*\|?(\s*:?-+:?\s*\|)+\s*:?-*:?\s*$")
LAST_UPDATED = re.compile(r"^(>\s*\*\*Last updated:\*\*[ \t]*).*$", re.MULTILINE)
CELL_SPLIT = re.compile(r"(?<!\\)\|")
LINK_TEXT = re.compile(r"^\[(.*?)\]\(.*?\)$")


class Failure(Exception):
    """Every reason the run stops, collected before anything is written."""

    def __init__(self, reasons: list[str]):
        super().__init__("\n".join(reasons))
        self.reasons = reasons


@dataclass
class Plan:
    root: Path
    target: Path
    creates: dict[Path, str] = field(default_factory=dict)
    copies: dict[Path, bytes] = field(default_factory=dict)   # files that are not UTF-8 text, copied as they are
    dirs: list[Path] = field(default_factory=list)
    index: Path | None = None
    index_old: str = ""
    index_new: str = ""


# --- resolution ---------------------------------------------------------------------------------

def repo_root(arg: str | None) -> Path:
    if arg:
        return Path(arg).resolve()
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, encoding="utf-8", check=False)
        top = out.stdout.strip()
    except OSError:
        top = ""
    return Path(top or ".").resolve()


def rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def load_yaml(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else {}


def load_module(path: Path, name: str):
    """A tool of the repository, loaded under a name of its own; None when it is missing or does not load."""
    if not path.is_file():
        return None
    if name in sys.modules:
        return sys.modules[name]
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        # Registered before it runs: a dataclass resolves its module through sys.modules while it is defined.
        sys.modules[name] = module
        spec.loader.exec_module(module)  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001 — a tool that does not load is reported by the caller
        sys.modules.pop(name, None)
        return None
    return module


def lint_configs(root: Path) -> list[dict]:
    """The linter configs in force, most specific first: the repository's, then the tool's own repository's."""
    out = []
    for candidate in (root / "tools" / "context-lint" / "config.yaml",
                      TOOL_ROOT / "tools" / "context-lint" / "config.yaml"):
        data = load_yaml(candidate)
        if data is not None:
            out.append(data)
    return out


def taken_names(root: Path, lay: layout.Layout, config: dict) -> dict[str, list[Path]]:
    """Every entity folder name in the repository, casefolded — the set lint check #24 compares.

    The layout's entities, plus the children of any `scan_roots` the linter's config names on its own:
    the linter compares both, so a name free in one and taken in the other would pass here and fail there.
    """
    names = {k: list(v) for k, v in lay.entity_names().items()}
    known = {p.resolve() for paths in names.values() for p in paths}
    for entry in config.get("scan_roots") or []:
        if not isinstance(entry, dict) or not entry.get("path"):
            continue
        for p in layout.children(root / str(entry["path"])):
            if p.resolve() not in known:
                known.add(p.resolve())
                names.setdefault(p.name.casefold(), []).append(p)
    return names


def scope_rows(root: Path) -> list[tuple[str, tuple[str, ...]]] | None:
    """(scope, folders it covers) for every row of the repository's commit-scope tables, or None when the
    tables cannot be read — a repository without them has entity folders as its only scopes."""
    tool = load_module(root / "tools" / "commit-scope" / "commit_scope.py", "box_skeleton_commit_scope")
    if tool is None:
        return None
    try:
        texts = [(root / tool.RULES_REL).read_text(encoding="utf-8"),
                 (root / tool.FOUNDATION_REL).read_text(encoding="utf-8")]
        rules = tool.parse_rules(*texts)
    except Exception:  # noqa: BLE001 — unreadable tables leave the entity check standing alone
        return None
    return [(row.scope, tuple(row.covers)) for row in rules.rows]


# --- the department index -----------------------------------------------------------------------

def outside_fences(lines: list[str]) -> list[bool]:
    flags, fence = [], None
    for line in lines:
        stripped = line.strip()
        if fence is not None:
            if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence):
                fence = None
            flags.append(False)
            continue
        m = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if m:
            fence = m.group(1)
            flags.append(False)
            continue
        flags.append(True)
    return flags


def first_table(lines: list[str]) -> tuple[int, int] | None:
    free = outside_fences(lines)
    for i, line in enumerate(lines):
        if free[i] and line.lstrip().startswith("|"):
            j = i
            while j < len(lines) and free[j] and lines[j].lstrip().startswith("|"):
                j += 1
            return i, j
    return None


def cells(row: str) -> list[str]:
    body = row.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [c.strip() for c in CELL_SPLIT.split(body)]


def cell_text(cell: str) -> str:
    text = cell.replace("`", "").replace("*", "").strip()
    m = LINK_TEXT.match(text)
    return m.group(1).strip() if m else text


def listed(text: str, name: str) -> bool:
    lines = text.split("\n")
    span = first_table(lines)
    if span is None:
        return False
    start, end = span
    return any(cell_text(cells(line)[0]) == name for line in lines[start + 2:end] if cells(line))


def add_row(text: str, row: str, day: str, where: str) -> str:
    lines = text.split("\n")
    span = first_table(lines)
    if span is None:
        raise Failure([f"{where}: no table to add the department to — the index has an unexpected shape; "
                       "fix the index by hand, then run again"])
    start, end = span
    header = cells(lines[start])
    if len(header) != 4 or end - start < 2 or not SEPARATOR.match(lines[start + 1]):
        raise Failure([f"{where}: the first table has {len(header)} column(s) — expected 4 (department, status, "
                       "last activity, what it is); the index has an unexpected shape"])
    lines.insert(end, row)
    return LAST_UPDATED.sub(lambda m: m.group(1) + day, "\n".join(lines), count=1)


# --- the skeleton -------------------------------------------------------------------------------

def render(text: str, values: dict[str, str], where: str) -> str:
    """Conditional blocks first, then placeholders; Failure on anything the template does not settle."""
    out: list[str] = []
    stack: list[tuple[str, str]] = []
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        m = BLOCK.match(line.rstrip("\r\n"))
        if m:
            kind, key = m.groups()
            if key not in KNOWN_KEYS:
                raise Failure([f"template drift: {where}, line {number}: block `{key}` is no key this script "
                               "fills — report it, do not hand-edit around it"])
            if kind in "#^":
                stack.append((kind, key))
            elif not stack or stack[-1][1] != key:
                raise Failure([f"template drift: {where}, line {number}: `{{{{/{key}}}}}` closes no open block"])
            else:
                stack.pop()
            continue
        if all(bool(values.get(key)) == (kind == "#") for kind, key in stack):
            out.append(line)
    if stack:
        raise Failure([f"template drift: {where}: block `{stack[-1][1]}` is never closed"])
    body = "".join(out)
    used = set(PLACEHOLDER.findall(body))
    unknown = sorted(used - KNOWN_KEYS)
    if unknown:
        raise Failure([f"template drift: {where} uses {', '.join('{{' + k + '}}' for k in unknown)} — no key this "
                       "script fills; report it, do not hand-edit around it"])
    empty = sorted(k for k in used if not values.get(k))
    if empty:
        raise Failure([f"template drift: {where} uses {', '.join('{{' + k + '}}' for k in empty)} outside a "
                       "block that holds it, and the run gave it no value"])
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], body)


def render_path(parts: tuple[str, ...], values: dict[str, str], where: str) -> tuple[str, ...] | None:
    """The path of a skeleton file in the department, or None when it names an optional key with no value."""
    out = []
    for i, part in enumerate(parts):
        if i == len(parts) - 1 and part.endswith(SUFFIX):
            part = part[: -len(SUFFIX)]
        keys = PLACEHOLDER.findall(part)
        unknown = sorted(set(keys) - KNOWN_KEYS)
        if unknown:
            raise Failure([f"template drift: the path {where} uses {', '.join('{{' + k + '}}' for k in unknown)} — "
                           "no key this script fills"])
        if any(not values.get(k) for k in keys):
            return None
        out.append(PLACEHOLDER.sub(lambda m: values[m.group(1)], part))
    return tuple(out)


def skeleton_files() -> list[Path]:
    if not SKELETON.is_dir():
        raise Failure([f"no skeleton at {SKELETON} — the tool is incomplete"])
    return sorted(p for p in SKELETON.rglob("*")
                  if p.is_file() and not any(part in SKIPPED_NAMES for part in p.relative_to(SKELETON).parts))


def lay_down(values: dict[str, str], target: Path) -> tuple[dict[Path, str], dict[Path, bytes], list[str]]:
    """Every skeleton file rendered for the department; the reasons it cannot be, when there are any."""
    creates: dict[Path, str] = {}
    copies: dict[Path, bytes] = {}
    reasons: list[str] = []
    for src in skeleton_files():
        parts = src.relative_to(SKELETON).parts
        where = "skeleton/" + "/".join(parts)
        try:
            out_parts = render_path(parts, values, where)
            if out_parts is None:
                continue
            dest = target.joinpath(*out_parts)
            raw = src.read_bytes()
            try:
                # A clone on Windows with core.autocrlf holds the templates with CRLF; the department gets the text
                # git holds, with LF, so the same skeleton gives the same files on every station (W2).
                text = raw.decode("utf-8").replace("\r\n", "\n")
            except UnicodeDecodeError:
                copies[dest] = raw
                continue
            body = render(text, values, where)
        except Failure as exc:
            reasons += exc.reasons
            continue
        if dest.suffix in (".yaml", ".yml"):
            try:
                yaml.safe_load(body)
            except yaml.YAMLError as exc:
                reasons.append(f"{where}: does not read as YAML once filled ({exc.__class__.__name__}) — a value "
                               "the run gave breaks it, or the template is broken")
                continue
        creates[dest] = body
    return creates, copies, reasons


# --- the run ------------------------------------------------------------------------------------

def load_layout(root: Path, schema_arg: str | None) -> tuple[layout.Layout, Path]:
    schema_path = Path(schema_arg).resolve() if schema_arg else root / "tools" / "tasks" / "schema.yaml"
    if not schema_path.is_file():
        raise Failure([f"task contract not found: {schema_path} — pass --schema"])
    lay = layout.load(root, layout.load_schema(schema_path))
    for msg in lay.problems:
        print(f"[!] layout: {msg}", file=sys.stderr)
    return lay, schema_path


def department_root(root: Path, lay: layout.Layout, arg: str | None) -> Path:
    roots = list(lay.department_roots)
    if not roots:
        raise Failure(["the task contract declares no department root (`departments.roots`) — this repository "
                       "keeps entities in flat scope roots, and a department needs the department layout first"])
    if arg:
        wanted = (root / arg).resolve()
        hit = next((r for r in roots if r.resolve() == wanted), None)
        if hit is None:
            raise Failure([f"`{arg}` is no department root of the task contract — roots: "
                           f"{', '.join(rel(root, r) for r in roots)}"])
        return hit
    if len(roots) > 1:
        raise Failure([f"the task contract declares {len(roots)} department roots "
                       f"({', '.join(rel(root, r) for r in roots)}) — pass --department-root"])
    return roots[0]



def values_for(root: Path, target: Path, args: argparse.Namespace, day: str) -> dict[str, str]:
    depth = len(target.resolve().relative_to(root.resolve()).parts)
    processes = list(args.process or [])
    return {
        "NAME": args.name,
        "PREFIX": args.prefix,
        "GOAL": args.goal,
        "DATE": day,
        "OWNER_ROLE": args.owner_role or UNSET_ROLE,
        "DEPT_PATH": rel(root, target),
        "ROOT_REL": "/".join([".."] * depth),
        "PROCESSES": f"[{', '.join(processes)}]" if processes else "",
        "PROCESSES_TEXT": ", ".join(f"`{p}`" for p in processes),
    }


def check_inputs(args: argparse.Namespace) -> list[str]:
    reasons: list[str] = []
    if not NAME_RE.match(args.name):
        reasons.append(f"invalid department name `{args.name}` — upper-case letters, digits and `_`, starting with "
                       "a letter; words may be joined by one `-` (`SALES-ACME`), never at either end or twice "
                       "in a row")
    if not KEBAB_RE.match(args.prefix or ""):
        reasons.append(f"invalid prefix `{args.prefix}` — kebab-case: lower-case letters and digits, words joined "
                       "by `-`")
    goal = " ".join((args.goal or "").split())
    if not goal:
        reasons.append("empty goal — ask the person for one sentence; do not invent it")
    args.goal = goal
    seen: set[str] = set()
    for p in args.process or []:
        if not KEBAB_RE.match(p):
            reasons.append(f"invalid process `{p}` — kebab-case, one name per process")
        elif p in seen:
            reasons.append(f"process `{p}` given twice")
        seen.add(p)
    role = " ".join((args.owner_role or "").split())
    args.owner_role = role or None
    if role and (role.startswith(("'", '"', "[", "{", "&", "*", "!", "|", ">", "%", "@", "`", "#"))
                 or ": " in role or " #" in role):
        reasons.append(f"owner role `{role}` cannot stand as a plain YAML value — name the role as the people "
                       "registry writes it")
    for what, value in [("name", args.name), ("prefix", args.prefix),
                        *(("process", p) for p in args.process or [])]:
        if value and yaml.safe_load(value) != value:
            reasons.append(f"{what} `{value}` reads in YAML as `{yaml.safe_load(value)!r}`, not as the text — choose "
                           "another")
    return reasons


def build(args: argparse.Namespace) -> Plan:
    """Everything the run would write, or Failure with every reason. Writes nothing."""
    root = repo_root(args.root)
    reasons = check_inputs(args)
    day = args.date or date.today().isoformat()
    try:
        if not DATE_RE.match(day):
            raise ValueError
        date.fromisoformat(day)
    except ValueError:
        reasons.append(f"invalid date `{day}` — expected YYYY-MM-DD")
    try:
        lay, _schema = load_layout(root, args.schema)
        droot = department_root(root, lay, args.department_root)
    except Failure as exc:
        raise Failure(reasons + exc.reasons) from None
    target = droot / args.name

    if target.exists():
        reasons.append(f"{rel(root, target)} exists — a department is created once; find out what the folder "
                       "holds before anything else")
    elif NAME_RE.match(args.name):
        configs = lint_configs(root)
        taken = taken_names(root, lay, configs[0] if configs else {}).get(args.name.casefold(), [])
        if taken:
            reasons.append(f"name `{args.name}` is taken as a commit scope (compared case-insensitively) by: "
                           f"{', '.join(rel(root, p) for p in taken)} — every entity folder name is a commit scope "
                           "and must name one thing (lint check #24)")
        own = rel(root, target) + "/"
        for scope, covers in scope_rows(root) or []:
            if scope.casefold() == args.name.casefold() and own not in covers:
                reasons.append(f"name `{args.name}` is taken in the commit-scope tables by the scope `{scope}` "
                               f"({', '.join(covers) or 'no folder'}) — choose another name")
                break

    if KEBAB_RE.match(args.prefix or ""):
        if args.prefix.casefold() == FOUNDATION_PREFIX:
            reasons.append(f"prefix `{args.prefix}` is the foundation's — choose the department's own")
        for dept in lay.departments:
            if dept.prefix and dept.prefix.casefold() == args.prefix.casefold() and dept.path.resolve() != target.resolve():
                reasons.append(f"prefix `{args.prefix}` is taken by the department {rel(root, dept.path)} — skill "
                               "names would not tell the two apart")
        company = lay.company_entity()
        company_prefix = (load_yaml(company / "company.yaml") or {}).get("prefix") if company else None
        if company_prefix and str(company_prefix).casefold() == args.prefix.casefold():
            reasons.append(f"prefix `{args.prefix}` is the company's ({rel(root, company / 'company.yaml')}) — "
                           "choose the department's own")

    index = next((c.index for c in lay.containers() if c.path.resolve() == droot.resolve()), droot / INDEX)
    index_old = index.read_text(encoding="utf-8") if index.is_file() else None
    if index_old is None:
        reasons.append(f"no department index at {rel(root, index)} — the department root keeps one row per "
                       "department; create it, then run again")
    elif listed(index_old, args.name):
        reasons.append(f"{rel(root, index)} already lists `{args.name}` — resolve that row by hand first")

    if reasons:
        raise Failure(reasons)

    values = values_for(root, target, args, day)
    plan = Plan(root=root, target=target, index=index, index_old=index_old or "")
    plan.creates, plan.copies, more = lay_down(values, target)
    reasons += more
    if target / MARKER not in plan.creates:
        reasons.append(f"template gap: the skeleton gives no `{MARKER}` — the folder would be no department")
    else:
        marker = yaml.safe_load(plan.creates[target / MARKER]) or {}
        if str(marker.get("name")) != args.name or str(marker.get("prefix")) != args.prefix:
            reasons.append(f"template drift: the `{MARKER}` the skeleton gives does not carry the name and the "
                           "prefix of the run")
    made = {p.parent for p in [*plan.creates, *plan.copies]}
    plan.dirs = [target / d for d in ALWAYS_DIRS if target / d not in made]
    goal = args.goal.replace("|", "\\|")
    row = f"| [{args.name}]({args.name}/status.md) | {NEW_STATUS} | {day} | {goal} |"
    try:
        plan.index_new = add_row(plan.index_old, row, day, rel(root, index))
    except Failure as exc:
        reasons += exc.reasons
    if reasons:
        raise Failure(reasons)
    return plan



def written(plan: Plan) -> list[str]:
    paths = [rel(plan.root, p) for p in sorted([*plan.creates, *plan.copies])]
    paths += [rel(plan.root, d) + "/" for d in plan.dirs]
    if plan.index is not None:
        paths.append(rel(plan.root, plan.index))
    return paths


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def apply(plan: Plan, add: bool = False) -> None:
    plan.target.mkdir(parents=True, exist_ok=add)
    for path, text in plan.creates.items():
        write(path, text)
    for path, raw in plan.copies.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    for d in plan.dirs:
        d.mkdir(parents=True, exist_ok=True)
    if plan.index is not None:
        write(plan.index, plan.index_new)


# --- the check ----------------------------------------------------------------------------------

def check(args: argparse.Namespace) -> list[str]:
    """What a department made from the skeleton lacks — empty when nothing does. Reads; writes nothing."""
    root = repo_root(args.root)
    lay, _schema = load_layout(root, args.schema)
    droot = department_root(root, lay, args.department_root)
    target = droot / args.name
    where = rel(root, target)
    if not (target / MARKER).is_file():
        return [f"{where}: no `{MARKER}` — not a department"]
    marker = load_yaml(target / MARKER) or {}
    found: list[str] = []
    if marker.get("name") != args.name:
        found.append(f"{where}/{MARKER}: `name` is `{marker.get('name')}`, not the folder name `{args.name}`")
    processes = marker.get("processes") if isinstance(marker.get("processes"), list) else []
    args.prefix = str(marker.get("prefix") or "")
    args.process = [str(p) for p in processes]
    args.goal = args.goal or "—"
    values = values_for(root, target, args, date.today().isoformat())
    try:
        expected, copies, reasons = lay_down(values, target)
    except Failure as exc:
        return found + exc.reasons
    found += reasons
    for path in sorted([*expected, *copies]):
        if not path.is_file():
            found.append(f"{rel(root, path)}: missing — the skeleton gives it")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        left = sorted({k for k in PLACEHOLDER.findall(text) if k in KNOWN_KEYS})
        if left or any((m := BLOCK.match(line)) and m.group(2) in KNOWN_KEYS for line in text.splitlines()):
            found.append(f"{rel(root, path)}: a placeholder of the skeleton is left in it "
                         f"({', '.join('{{' + k + '}}' for k in left) or 'a block line'})")
    rules = load_yaml(target / RULES)
    if rules is not None and rules.get("home") != args.name:
        found.append(f"{where}/{RULES}: `home` is `{rules.get('home')}`, not `{args.name}`")
    index = next((c.index for c in lay.containers() if c.path.resolve() == droot.resolve()), droot / INDEX)
    if not index.is_file() or not listed(index.read_text(encoding="utf-8"), args.name):
        found.append(f"{rel(root, index)}: no row for `{args.name}`")
    return found


# --- the command --------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Create a department (a box) from the foundation's skeleton, "
                                 "with its row in the department index; or check one made from it.")
    ap.add_argument("--name", required=True, help="department folder name, upper case — also its commit scope")
    ap.add_argument("--prefix", help="the start of every skill name of the department, kebab-case")
    ap.add_argument("--goal", help="one sentence: what the department is for")
    ap.add_argument("--process", action="append", help="a process of the department, kebab-case; repeat for more")
    ap.add_argument("--owner-role", help=f"the role covering the department's rules (default: {UNSET_ROLE})")
    ap.add_argument("--department-root", help="the department root to create it in, when the contract has several")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD (default: today)")
    ap.add_argument("--root", default=None, help="repository root (default: git toplevel, else cwd)")
    ap.add_argument("--schema", default=None, help="task contract (default: <root>/tools/tasks/schema.yaml)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    ap.add_argument("--check", action="store_true", help="check a department made from the skeleton; write nothing")
    args = ap.parse_args(argv)

    if args.check:
        try:
            found = check(args)
        except Failure as exc:
            found = exc.reasons
        for line in found:
            print(line)
        if not found:
            print(f"ok: {args.name} carries every file of the skeleton, with no placeholder left")
        return 1 if found else 0

    missing = [flag for flag, value in (("--prefix", args.prefix), ("--goal", args.goal)) if value is None]
    if missing:
        print(f"[!] nothing written:\n    - {' and '.join(missing)} required to create a department", file=sys.stderr)
        return 1
    try:
        plan = build(args)
    except Failure as exc:
        print("[!] nothing written:", file=sys.stderr)
        for reason in exc.reasons:
            print(f"    - {reason}", file=sys.stderr)
        return 1

    for path in written(plan):
        print(path)
    if args.dry_run:
        print("[dry-run] nothing written; the index would change:", file=sys.stderr)
        where = rel(plan.root, plan.index) if plan.index else INDEX
        diff = difflib.unified_diff(plan.index_old.splitlines(), plan.index_new.splitlines(),
                                    fromfile=where, tofile=where, lineterm="")
        print("\n".join(diff), file=sys.stderr)
        return 0
    apply(plan)
    empty = [rel(plan.root, d) + "/" for d in plan.dirs]
    if empty:
        print(f"[i] empty: {', '.join(empty)} — git keeps no empty folder; each enters the repository with its "
              "first file", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
