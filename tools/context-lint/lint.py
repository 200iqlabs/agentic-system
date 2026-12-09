#!/usr/bin/env python3
"""context-lint — deterministic consistency checks over the context/ knowledge base.

Read-only. Never modifies files. Same repo state -> same output.
Facts about files only; semantic judgement belongs to the agent (sa-close-session).

Usage:
    tools/py <path-to>/lint.py [PATH] [--json] [--config CONFIG] [--root ROOT]

    PATH     Optional. Limit scan to a subtree (e.g. a single client folder).
             Default: whole repo (all scan_roots from config).
    --json   Emit findings as JSON instead of the tab-separated text format.
    --config Path to config.yaml. Default: the one next to this script.
    --root   Repository root that scan_roots are resolved against.
             Default: `git rev-parse --show-toplevel`, else the working directory.

Exit code: 0 when no ERROR findings (WARN allowed), 1 when >=1 ERROR.
"""
from __future__ import annotations

import argparse
import ast
import concurrent.futures
import datetime as _dt
import fnmatch
import importlib.util
import json
import os
import posixpath
import re
import shlex
import stat
import subprocess
import sys
import unicodedata
import warnings
from dataclasses import dataclass, asdict, replace as dataclass_replace
from urllib.parse import unquote

# --- dependency guard: fail readable, not with a traceback -------------------
try:
    import yaml
except ImportError:
    sys.stderr.write(
        "context-lint: missing dependency PyYAML — the script was started without tools/py,\n"
        "  which falls back to the copy bundled in tools/_vendor/. Run it as:\n"
        "    tools/py tools/context-lint/lint.py [args]\n"
        "  or install PyYAML into this interpreter:  pip install pyyaml\n"
    )
    sys.exit(2)

# Every YAML the linter reads goes through PyYAML's C loader (libyaml) when the interpreter's
# PyYAML carries it: the same values as `yaml.safe_load`, which always takes the pure-Python
# parser, at 11-16 times the speed (measured 15.10.2026 — 586 YAML files and 8066 Markdown
# headers of this repository read both ways, not one value apart). The copy bundled in
# tools/_vendor/ ships without libyaml; there this is the pure-Python SafeLoader, as before.
YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def load_yaml(stream):
    """`yaml.safe_load(stream)` through YAML_LOADER: the same values and exception types —
    only the wording of a parse error is libyaml's."""
    return yaml.load(stream, Loader=YAML_LOADER)


# Resolved in main(). Deliberately NOT derived from this file's own location: the
# script lives in a template directory that is itself a subtree of the consuming
# repo, so counting parent directories would silently scan the template instead of
# the repo. The repo asks git which root it is in.
REPO_ROOT = ""
DEFAULT_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")

# How many entities the last run actually visited. Reported alongside the findings so a
# clean result can be told apart from a scan that reached nothing.
SCANNED = 0

# How many external checks the last run executed. Stays 0 -- and stays out of the summary
# line -- when the config declares none, so a config predating this mechanism still
# produces byte-identical output.
EXTERNAL_RAN = 0


def default_root() -> str:
    """Repo root per git, falling back to the working directory outside a repo."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        return os.path.abspath(out.stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return os.path.abspath(os.getcwd())

DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
AUTO_START = "<!-- AUTO:START -->"
AUTO_END = "<!-- AUTO:END -->"
# checks #8, #13, #16, #17: the generated regions left out of a board's hand-written part
# when the config names none (`generated_regions`) — the task section, AUTO_START..AUTO_END.
DEFAULT_GENERATED_REGIONS = ("AUTO",)
# checks #8, #13: markers that belong to the generated section only
TASK_ICONS = ("⚪", "🟡")
# checks #16, #17: the closed marker. Counted in the first cell of a hand-written table
# row — the same icon inside a row's text is prose, not a second closed item.
CLOSED_ICON = "🟢"
# check #17: how many oversized rows a single file may report before the tail is summed
# up in one line. Not a knob in config.yaml: it governs how the report reads, not what
# counts as a problem, and the threshold that does is already configurable.
ROW_LENGTH_FINDINGS_PER_FILE = 5
# check #21: a bullet opens on any of the three list markers Markdown allows. A catalog
# written with `*` or `+` is as much a catalog as one written with `-`, and recognising
# the dash alone let every entry in such a file pass unmeasured.
BULLET_RE = re.compile(r"^[-*+] ")
# check #21: a catalog entry may name its file in bold rather than in a code span or a
# link — `- **offer_truth.md** — what it is` is as much an entry as the other two shapes,
# and skipping it let an entry of any length pass unmeasured. Bold alone will not do:
# catalogs also carry prose bullets opening on an emphasised phrase, so the bold run has
# to end the way a file or a directory name ends.
BOLD_FILE_RE = re.compile(r"[-*+] \*\*[^*]+(?:\.[A-Za-z0-9]+|/)\*\*")
# check #21: one cell of a table's delimiter row — dashes, optionally aligned by a colon.
DELIMITER_CELL_RE = re.compile(r":?-+:?")
# A line that opens a new list item is not the continuation of the one above it:
# a nested bullet naming its own file is an entry in its own right, and folding it
# into its parent would charge one entry for eleven.
CONTINUATION_STOP_RE = re.compile(r"^(?:[-*+] |\d+[.)] |\|)")
# check #22: heading texts that mark a section holding the index's OWN change history.
# Matched against the whole heading, not as a substring — an index may legitimately
# catalogue a directory called `change-orders/` or a file named `decision-log.md`, and
# a substring match would call those a changelog. Both languages, because the indexes
# are written in whichever one the scope is written in.
INDEX_LOG_HEADINGS = (
    "recent changes",
    "changelog",
    "change log",
    "historia zmian",
    "ostatnie zmiany",
    "update log",
    "dziennik zmian",
)
# check #22: where the history belongs instead.
# check #15: the prefix the template ships with. Not a value belonging to any repository
# using it — a repository still carrying it has not been through the setup command.
PLACEHOLDER_ID_PREFIX = "REPO"
# markdown link target: [text](target)
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
# frontmatter 'updated:' value or body 'Last updated:' value
UPDATED_RE = re.compile(
    r"(?:^updated:\s*|Last updated:\**\s*)(\d{4}-\d{2}-\d{2})", re.IGNORECASE | re.MULTILINE
)
# entity-style token in an index table first cell (UPPER_CASE or ALL CAPS words; the words of
# a folder name may be joined by one `-`, as in `SPRZEDAZ-ACME`)
ENTITY_TOKEN_RE = re.compile(r"^[A-Z0-9][A-Z0-9_]{2,}(?:-[A-Z0-9][A-Z0-9_]*)*(?: [A-Z0-9_]+)*$")
INDEX_STOPWORDS = {
    "Client", "Project", "Status", "Active", "Completed", "Inbox", "Recent",
    "Files", "Last", "TODO", "DONE", "OPEN", "BLOCKED", "N/A",
}


@dataclass
class Finding:
    level: str      # ERROR | WARN
    check: str      # short check id
    path: str       # repo-relative path
    message: str

    def as_line(self) -> str:
        return f"{self.level}\t{self.check}\t{self.path}\t{self.message}"


def rel(p: str) -> str:
    """A path as a finding names it: relative to the repository root, with `/`. A path with no
    relative path to the root — on Windows, one on another drive — stays absolute."""
    try:
        return os.path.relpath(p, REPO_ROOT).replace(os.sep, "/")
    except ValueError:
        return os.path.abspath(p).replace(os.sep, "/")


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        config = load_yaml(fh)
    # The task-registry contract (allowed fields and values) is owned by the registry
    # itself; config.yaml only points at it. Checks #10-#12 then validate against the
    # same file the generator enforces.
    reg = config.get("task_registry")
    if reg and reg.get("schema"):
        schema_path = os.path.join(REPO_ROOT, reg["schema"])
        # The contract as every tool reads it — task_header.load_contract, which checks the
        # shape of the keys a repository may set and sets up its field validators. A contract
        # it refuses is one ERROR of the run (run() reports CONTRACT_ERROR_KEY) and the checks
        # that read it are skipped, as for a contract that cannot be read at all.
        th = task_header_module([])
        # The module is loaded under a name of its own, so its exception is its own too.
        contract_error = th.ContractError if th is not None else ()
        try:
            if th is not None:
                contract = th.load_contract(schema_path, REPO_ROOT)
            else:  # reported by run() as the module that will not load; read as before
                with open(schema_path, "r", encoding="utf-8") as fh:
                    contract = load_yaml(fh)
            config["task_registry"] = {**contract, **reg}
        except OSError:
            sys.stderr.write(
                f"context-lint: task_registry.schema not readable ({reg['schema']}) — "
                "checks #10-#12 skipped\n"
            )
            config["task_registry"] = None
        except contract_error as exc:
            sys.stderr.write(
                f"context-lint: task_registry.schema cannot be used ({reg['schema']}) — "
                "checks #10-#12, #14 and #15 skipped\n"
            )
            config["task_registry"] = None
            config[CONTRACT_ERROR_KEY] = (reg["schema"], str(exc))
    return config


# Where load_config() leaves a contract task_header refused, for run() to report: (the
# contract's path as the config names it, the reason).
CONTRACT_ERROR_KEY = "_task_contract_error"


def read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


# Unknown YAML tags in frontmatter (an id pasted from an external system can look like
# `thread: !abc:example.local`) would trip safe_load. We never need those values, so
# quote them into plain strings.
_UNKNOWN_TAG_RE = re.compile(r'(?m)^(\s*[A-Za-z0-9_]+:\s+)(![^\n"\']+?)\s*$')


def parse_frontmatter(text: str) -> dict | None:
    """Return the YAML frontmatter dict, {} if delimited but empty, None if absent.

    Loads safely (YAML_LOADER — no arbitrary object construction). Unknown `!tag` scalars
    are quoted first so a stray external id cannot break the parse.
    """
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    block = _UNKNOWN_TAG_RE.sub(r'\1"\2"', text[3:end])
    try:
        data = load_yaml(block)
    except (yaml.YAMLError, ValueError):
        # ValueError too: PyYAML builds an unquoted `2026-02-30` as a date and fails outside
        # YAMLError. One such header used to end the whole run, reporting nothing at all.
        return {}
    return data if isinstance(data, dict) else {}


# Any loopback host and any port: see check_loopback_task_url for why neither is pinned.
LOOPBACK_HOST = r"https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?"


# Entities nested inside another entity — a department's projects and collections. Set
# by apply_layout(). Every walk that starts at an entity stops at these, because each of
# them is an entity of its own and is checked as one: walking into it from its department
# would report every finding twice, once under each.
NESTED_ENTITY_ROOTS: set[str] = set()


def _prune_nested(dirpath: str, dirnames: list[str]) -> None:
    if NESTED_ENTITY_ROOTS:
        dirnames[:] = [d for d in dirnames
                       if os.path.abspath(os.path.join(dirpath, d)) not in NESTED_ENTITY_ROOTS]


def walk_entity(top: str):
    """os.walk over an entity, not descending into the entities nested inside it."""
    for dirpath, dirnames, filenames in os.walk(top):
        _prune_nested(dirpath, dirnames)
        yield dirpath, dirnames, filenames


def iter_files(root: str):
    """Yield absolute file paths under root, skipping .git, hidden dirs, hidden files,
    and the entities nested inside it (see NESTED_ENTITY_ROOTS)."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git" and not d.startswith(".")]
        _prune_nested(dirpath, dirnames)
        for fn in filenames:
            if fn.startswith("."):  # hidden files (.gitkeep, .kyero-sample.xml, …)
                continue
            yield os.path.join(dirpath, fn)


def path_parts(abspath: str, entity_root: str) -> list[str]:
    return rel_within(abspath, entity_root).split("/")


def rel_within(abspath: str, base: str) -> str:
    return os.path.relpath(abspath, base).replace(os.sep, "/")


def name_exempt(basename: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(basename, pat) for pat in patterns)


# --- entity discovery --------------------------------------------------------

def discover_entities(root_cfg: dict) -> list[str]:
    base = os.path.join(REPO_ROOT, root_cfg["path"])
    if not os.path.isdir(base):
        return []
    out = []
    for name in sorted(os.listdir(base)):
        full = os.path.join(base, name)
        if os.path.isdir(full) and not name.startswith("_") and not name.startswith("."):
            out.append(full)
    return out


# --- layout: departments and their projects ------------------------------------

# Where entities live is answered by template/tools/tasks/layout.py, the module the task
# generator and the link graph read too — never re-derived here. It reads the task
# contract; this file adds only what the linter alone needs to know about each kind of
# container: which files an entity of that kind must carry. `company` is the one kind that
# is not found in a container — a single entity the contract names (layout.py, "The
# company"), checked like any entity except for the index row nobody's index owes it.
LAYOUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                           "tasks", "layout.py")
DEFAULT_LAYOUT_RULES = {
    "department": {"required_files": ["status.md", "catalog.md"]},
    "project": {"required_files": ["project.md", "status.md", "catalog.md"]},
    "collection": {"required_files": ["status.md", "catalog.md"]},
    "company": {"required_files": ["status.md", "catalog.md"]},
}
# The layout apply_layout() loaded, for the checks that need the entity list itself.
LAYOUT = None


def _load_module(name: str, path: str):
    """A neighbouring tool's file as a module, or None when it will not load — for any
    reason at all. The one loader for layout.py, relink.py, graph.py and task_header.py.

    Deliberately not a list of the exception types an import usually fails with. Executing
    a module runs its top level, and what that raises is unbounded: a syntax error, a
    `ValueError` from a constant computed at import, anything a future edit introduces.
    Naming a few types means the rest travel up as a traceback that ends the whole lint
    run — and every check that borrows a tool exists to say out loud that it could not
    run, which it cannot do from a process that has already died.
    """
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        # dataclasses look their module up in sys.modules while the class is built
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 — see the docstring
        return None


def apply_layout(config: dict) -> tuple[list[Finding], object | None]:
    """Add the containers the task contract declares to `scan_roots` and `file_scopes`.

    A department root, each department's `projects/`, and every collection a
    department's marker declares become scopes like the ones written in this config, so
    every check that walks scopes — structure, index, catalog, status, #22, #23 — covers
    them with no code of its own. A path the config already names is left as written.

    The company, when the contract names one and its directory exists, is not a scope —
    its children are not entities — so it goes to a list of its own, `single_entities`:
    one entry per entity, checked like an entity of a scope minus #2, since it is nobody's
    child and no `_index.md` owes it a row (`run()`, #22 and #23 read the list).

    Returns the layout's own problems as findings, and the layout (None without a task
    contract, or when layout.py will not load).
    """
    tcfg = config.get("task_registry")
    if not tcfg:
        return [], None
    # Not a note on stderr: a contract that declares departments and a layout that will
    # not load means every department, project and collection silently drops out of the
    # run — a clean result over a repository nobody checked. Same reasoning as #19 and
    # #20 when the tool they borrow from will not load.
    declares = bool((tcfg.get("departments") or {}).get("roots") or tcfg.get("company"))
    module = _load_module("context_lint_layout", LAYOUT_PATH)
    if module is None:
        if not declares:
            return [], None
        return [Finding("ERROR", "layout", rel(LAYOUT_PATH),
                        "layout.py could not be loaded — departments, their projects and "
                        "collections, and the company are not checked in this run")], None
    from pathlib import Path
    try:
        lay = module.load(Path(REPO_ROOT), tcfg)
    except Exception as exc:  # noqa: BLE001 — any failure here hides whole scopes
        return [Finding("ERROR", "layout", tcfg.get("schema") or "task_registry.schema",
                        f"the entity layout could not be read ({exc.__class__.__name__}: "
                        f"{exc}) — departments, their projects and collections, and the "
                        "company are not checked in this run")], None

    rules = {k: dict(v) for k, v in DEFAULT_LAYOUT_RULES.items()}
    for kind, spec in (config.get("layout") or {}).items():
        if kind in rules and isinstance(spec, dict):
            rules[kind].update(spec)

    def norm(path: str) -> str:
        return os.path.normpath(os.path.join(REPO_ROOT, path))

    declared = {norm(r["path"]) for r in config.get("scan_roots", [])}
    declared |= {norm(r["path"]) for r in config.get("file_scopes", [])}
    scan_roots = config.setdefault("scan_roots", [])
    file_scopes = config.setdefault("file_scopes", [])
    for c in lay.containers():
        path = str(c.path)
        if os.path.normpath(path) in declared:
            continue
        if c.kind == "scope":
            continue  # a flat root this config does not check — the config's own decision
        if not os.path.isdir(path):
            # Nothing there yet — a department with no projects, a department root before
            # the first move. An index is owed once there is something to list, not before.
            continue
        entry = {
            "name": f"{c.kind}:{rel(path)}",
            "path": rel(path),
            "index": os.path.relpath(str(c.index), path).replace(os.sep, "/"),
            # Marks the entry as added here rather than written in the config: check #31
            # takes the config's own declarations from these lists, and a department's
            # `projects/` added here is not one of them.
            "from_layout": c.kind,
        }
        if c.shape == "file":
            file_scopes.append(entry)
            continue
        if c.kind == "departments":
            entry["required_files"] = list(rules["department"]["required_files"]) + [lay.marker]
        elif c.kind == "projects":
            entry["required_files"] = list(rules["project"]["required_files"])
        else:
            entry["required_files"] = list(rules["collection"]["required_files"]) + (
                [c.anchor] if c.anchor else [])
        scan_roots.append(entry)

    singles = config.setdefault("single_entities", [])
    company = lay.company_entity()
    if company is not None:
        path = str(company)
        # Listed once however often this runs on one config. A company folder that is
        # also the child of a scope is checked there, with its index row — `run()` skips
        # a single entity a scope has already visited.
        if os.path.normpath(path) not in {norm(e["path"]) for e in singles}:
            singles.append({
                "name": "company",
                "path": rel(path),
                "required_files": list(rules["company"]["required_files"]),
                "from_layout": "company",
            })

    NESTED_ENTITY_ROOTS.clear()
    for d in lay.holders():
        for nested in lay.nested_entities(d.path):
            NESTED_ENTITY_ROOTS.add(os.path.abspath(str(nested)))

    findings = []
    for msg in lay.problems:
        where, _, what = msg.partition(": ")
        findings.append(Finding("ERROR", "layout", where, what or msg))
    return findings, lay


# check #31: the kinds of layout container a declaration names. A department's `projects/`
# is not among them: it is implicit — the same path in every department, declared by
# nobody — and a department with no projects yet is the normal state of a new one.
EMPTY_SCOPE_KINDS = ("scope", "departments", "collection")


def _scope_entities(path: str, shape: str) -> list[str]:
    """Entity names directly in a container: folders for a folder-shaped one, `.md` files
    for a file-shaped one, `_`- and `.`-prefixed names left out in both — the rules
    `discover_entities` and the file variant of #2 apply, so #31 calls empty exactly what
    those checks would find nothing in."""
    out = []
    for name in sorted(os.listdir(path)):
        if name.startswith(("_", ".")):
            continue
        full = os.path.join(path, name)
        if shape == "file":
            if name.endswith(".md") and os.path.isfile(full):
                out.append(name)
        elif os.path.isdir(full):
            out.append(name)
    return out


def check_empty_scopes(config: dict, config_path: str, scope_abs: str | None,
                       layout, findings: list[Finding]) -> None:
    """#31 a declared scope that holds nothing.

    A scope is a place the tools are told entities live: the linter walks it, the index
    protocol sends a reader to its `_index.md`, the link graph and the task generator look
    there. Declared and never filled — or emptied and never undeclared — it misleads all of
    them, and nothing said so: an empty root is skipped by every other check, rightly,
    because no file in it is wrong. An architecture review of the repository this landed
    in found two declared scopes that held nothing at all, and no tool had said so.

    A WARN, not an ERROR: a declared scope with nothing in it is a fact about the
    repository, not a broken file — sometimes a scope declared on the day its first entity
    is planned, sometimes a leftover the move it served forgot to remove. Which, only a
    person can say.

    The declarations, deduplicated by normalised path — a path declared in two places is
    one container, reported once and naming both:
      - every entry of the config's `scan_roots` and `file_scopes` as written in the
        config, not the ones `apply_layout()` added to the same lists (marked
        `from_layout`);
      - the layout's containers of kinds `scope` (the task contract's flat roots — which
        `apply_layout()` leaves out of the lists), `departments` and `collection` (a
        department marker's `collections`). Never `projects`: see EMPTY_SCOPE_KINDS. Read
        from `layout.containers()` itself, because `apply_layout()` also leaves out every
        container whose directory does not exist — the very case this check reports.

    `empty_scope_exempt` maps a path to the reason it may stay empty; the bargain #21 and
    #29 strike — an entry with a blank reason is reported against the config and the
    scope checked anyway, and an entry that exempts nothing (no such declared scope, or
    one that holds an entity now) is reported, so that the scope emptying again is a
    finding again.

    Usable without the rest of the run, as a heartbeat signal does: set `REPO_ROOT`, then
    `load_config()` (which reads the task contract from under it), `apply_layout()`, and
    pass the layout it returns (None reads the config's declarations alone). A scoped run
    reports a container when it lies under the scope or the scope under it — component by
    component, the test #22 uses — and a finding against the config when the config file
    or the exempted path is in scope.
    """
    def norm(path: str) -> str:
        return os.path.normpath(os.path.join(REPO_ROOT, path))

    def in_scope(path_abs: str) -> bool:
        return scope_abs is None or _under(path_abs, scope_abs) or _under(scope_abs, path_abs)

    # path -> [shape, [where it is declared]]; a dict keeps the order of declaration.
    declared: dict[str, list] = {}

    def declare(path_abs: str, shape: str, where: str) -> None:
        entry = declared.setdefault(os.path.normpath(path_abs), [shape, []])
        if where not in entry[1]:
            entry[1].append(where)

    for key, shape in (("scan_roots", "folder"), ("file_scopes", "file")):
        for r in config.get(key) or []:
            if r.get("from_layout") or not r.get("path"):
                continue
            declare(norm(r["path"]), shape, f"the linter config (`{key}`)")
    if layout is not None:
        for c in layout.containers():
            if c.kind not in EMPTY_SCOPE_KINDS:
                continue
            if c.kind == "scope":
                where = "the task contract (`entity_roots`)"
            elif c.kind == "departments":
                where = "the task contract (`departments.roots`)"
            else:
                holder = next((h for h in layout.holders()
                               if os.path.abspath(str(h.path)) == os.path.abspath(str(c.department))), None)
                declared_in = holder.marker if holder is not None else os.path.join(str(c.department), layout.marker)
                where = f"`{rel(str(declared_in))}` (`collections`)"
            declare(os.path.abspath(str(c.path)), c.shape, where)

    cfg_abs = os.path.abspath(config_path)
    cfg_rel = rel(cfg_abs)

    def config_finding(path_abs: str, message: str) -> None:
        if scope_abs is None or _under(cfg_abs, scope_abs) or in_scope(path_abs):
            findings.append(Finding("WARN", "empty-scope", cfg_rel, message))

    raw = config.get("empty_scope_exempt") or {}
    if not isinstance(raw, dict):
        if scope_abs is None or _under(cfg_abs, scope_abs):
            findings.append(Finding("WARN", "empty-scope", cfg_rel,
                                    "empty_scope_exempt must map a path to the reason it "
                                    "may stay empty — ignored"))
        raw = {}
    exempt: dict[str, str] = {}
    for path, reason in raw.items():
        written = str(path).replace("\\", "/").strip("/")
        if " ".join(str(reason or "").split()):
            exempt[norm(written)] = written
        else:
            config_finding(norm(written),
                           f"`{written}` on empty_scope_exempt has no reason — an exemption "
                           "nobody can argue with later is indistinguishable from an "
                           "oversight, so the scope is checked anyway; write the reason or "
                           "drop the entry")

    for path_abs, (shape, wheres) in declared.items():
        if not os.path.isdir(path_abs):
            state = "missing"
        elif _scope_entities(path_abs, shape):
            state = "filled"
        else:
            state = "empty"
        if path_abs in exempt:
            if state == "filled":
                config_finding(path_abs,
                               f"`{exempt[path_abs]}` on empty_scope_exempt holds an entity "
                               "now — drop the entry, so that the scope emptying again is "
                               "reported")
            continue
        if state == "filled" or not in_scope(path_abs):
            continue
        where = " and ".join(wheres)
        what = "entity folder" if shape == "folder" else "entity file (`.md`)"
        if state == "missing":
            message = (f"scope declared in {where} has no directory — either its first "
                       "entity belongs here, or the declaration should go (or be exempted "
                       "in empty_scope_exempt, with the reason)")
        else:
            message = (f"scope declared in {where} holds no entity — no {what} outside "
                       "`_`- and `.`-prefixed names; either something belongs here, or the "
                       "declaration should go (or be exempted in empty_scope_exempt, with "
                       "the reason)")
        findings.append(Finding("WARN", "empty-scope", rel(path_abs), message))

    for path_abs in sorted(set(exempt) - set(declared)):
        config_finding(path_abs,
                       f"`{exempt[path_abs]}` on empty_scope_exempt is not a declared scope "
                       "— drop the entry")


def check_entity_names(entities: list[str], findings: list[Finding]) -> None:
    """#24 an entity folder name used twice anywhere in the repository.

    The folder name is the commit scope (Commit Convention), and a scope is only a filter
    while it names one thing: two `SALES` folders make `git log --grep` answer for both.
    Compared casefolded — on the file systems this runs on, two spellings differing only
    in case are one directory waiting to happen.
    """
    by_name: dict[str, list[str]] = {}
    for e in sorted(set(os.path.abspath(x) for x in entities)):
        by_name.setdefault(os.path.basename(e).casefold(), []).append(e)
    for paths in by_name.values():
        if len(paths) < 2:
            continue
        for p in paths:
            others = ", ".join(rel(q) for q in paths if q != p)
            findings.append(Finding("ERROR", "entity-name", rel(p),
                                    f"entity folder name is also used by: {others} — the "
                                    "folder name is the commit scope and has to name one thing"))


# --- checks ------------------------------------------------------------------

def check_structure(entity: str, root_cfg: dict, findings: list[Finding]) -> None:
    """#9 required files present per template."""
    for req in root_cfg.get("required_files", []):
        if not os.path.isfile(os.path.join(entity, req)):
            findings.append(Finding("ERROR", "structure", rel(os.path.join(entity, req)),
                                    f"required file missing ({req}) per the entity template"))


# The catalog generator (tools/catalog/) writes a subdirectory of a generated section as ONE row
# when the catalog grows past `warn_at` of its size limit (#35). Which subdirectories it folds is
# answered by the generator alone — `fold_of` in its core, loaded by path like the other tools
# this file borrows — so that a file listed by its folder's row is known here as listed, and the
# two can never disagree. Folding changes only how a file is listed: it is no self-indexing
# subtree, so its files stay in the scope of the description check and #34, and stay nodes of #20
# (not exempt) — where the graph asks the same module and gives the row an edge to each of them.
CATALOG_CORE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                                 "catalog", "catalog_core.py")
_catalog_core = None
_catalog_core_tried = False


def catalog_core_module():
    """catalog_core.py as a module, loaded once per process; None when it will not load. Its own
    imports lie beside it (`catalog_header`), so its folder is on the path while it loads."""
    global _catalog_core, _catalog_core_tried
    if not _catalog_core_tried:
        _catalog_core_tried = True
        folder = os.path.dirname(os.path.abspath(CATALOG_CORE_PATH))
        sys.path.insert(0, folder)
        try:
            _catalog_core = _load_module("context_lint_catalog_core", CATALOG_CORE_PATH)
        finally:
            sys.path.remove(folder)
    return _catalog_core


def catalog_folded_dirs(entity: str) -> tuple[list[str], str | None]:
    """The subdirectories (repository paths) the generator folds into one row in the catalog of
    `entity`, from the working tree, and why the answer is empty when the generator could not
    give one. Asked lazily — only for a file the catalog's text does not name — so a catalog that
    names every file costs nothing."""
    core = catalog_core_module()
    if core is None:
        return [], f"{rel(os.path.abspath(CATALOG_CORE_PATH))} does not load"
    try:
        from pathlib import Path
        rules = core.load_rules(Path(REPO_ROOT))
        fold = core.fold_of(core.WorkTree(rules.root), rules, core.Repo.load(rules), rel(entity))
    except Exception as exc:  # noqa: BLE001 — a tool that cannot answer says so in the finding
        return [], str(exc)
    if fold is None:
        return [], None
    return list(fold.dirs), fold.problem


def check_catalog(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#1 catalog <-> files (forward: file uncatalogued; reverse: link unresolved).

    A file the catalog's text does not name is listed all the same when it lies in a
    subdirectory the catalog generator folds into one row for a catalog over its size, and that
    row is in the text (`catalog_folded_dirs`); its description is still owed and #34 still
    measures it."""
    catalog_path = os.path.join(entity, "catalog.md")
    if not os.path.isfile(catalog_path):
        return  # structure check already reports the missing catalog
    catalog_text = read_text(catalog_path)
    exclude = set(cfg["catalog_exclude_dirs"])
    structural = set(cfg["structural_files"])
    check_exts = tuple(cfg.get("catalog_check_extensions", [".md"]))
    folded = None  # asked of the catalog generator at the first path the text does not name

    def unnamed(path_abs: str, message: str) -> None:
        """A file or a self-indexing folder the catalog's text does not name: listed all the
        same by the row of a folder the generator folds, when that row is in the text."""
        nonlocal folded
        if folded is None:
            folded = catalog_folded_dirs(entity)
        dirs, why = folded
        path = rel(path_abs)
        home = next((d for d in dirs if path.startswith(d + "/")), None)
        if home is not None and catalog_core_module().folded_link(rel(entity), home) in catalog_text:
            return
        if home is not None:
            message += (f" — the catalog generator lists its folder `{rel_within(os.path.join(REPO_ROOT, home), entity)}/` "
                        "as one row while the catalog is over its size limit's `warn_at`, and that row is not "
                        f"there: regenerate the sections (`tools/py tools/catalog/catalog.py generate --entity {rel(entity)}`)")
        elif why:
            message += f" (the catalog generator could not say which folders it lists as one row: {why})"
        findings.append(Finding("ERROR", "catalog", path, message))

    # A subtree that maintains its own index catalogues itself. The entity's
    # catalog.md then references it at folder level — listing every file inside
    # would be a second, staler copy of that index. R&D directions in this repo
    # work exactly this way (data/<kierunek>/_index.md), and without this rule a
    # single research folder buries the whole run in thousands of findings.
    marker = cfg.get("self_index_marker")
    self_indexed: list[str] = []
    if marker:
        # walk_entity: a project in a department's projects/ keeps its own catalog
        for dirpath, dirnames, filenames in walk_entity(entity):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            if dirpath == entity:
                continue
            if marker in filenames:
                self_indexed.append(rel_within(dirpath, entity))
                dirnames[:] = []  # nested indexes belong to that subtree, not here
        for sub in sorted(self_indexed):
            if os.path.basename(sub) not in catalog_text:
                unnamed(os.path.join(entity, sub), f"directory with its own {marker} but no entry in catalog.md")

    # forward: catalogued content files must appear (by basename) in catalog text.
    # Only knowledge docs are mapped per-file (default .md); binary assets and
    # machine dumps are referenced by folder, not individually.
    for abspath in iter_files(entity):
        relpath = rel_within(abspath, entity)
        parts = relpath.split("/")
        if any(part in exclude for part in parts[:-1]):
            continue
        if any(relpath.startswith(sub + "/") for sub in self_indexed):
            continue
        basename = parts[-1]
        if len(parts) == 1:  # entity-root files are structural, not catalogued
            continue
        if not basename.endswith(check_exts):
            continue
        if basename in structural or basename.startswith("_"):
            continue
        if basename not in catalog_text:
            unnamed(abspath, "file with no entry in catalog.md")

    # reverse: markdown-link targets that look like files must resolve
    for target in MD_LINK_RE.findall(catalog_text):
        # Read the destination the way relink.py does: a path with spaces is written
        # `(<dir name/file.md>)` or percent-encoded, and both are valid CommonMark. Taken
        # literally, the brackets made every such link a "missing file" here while relink
        # and the graph resolved it — two answers to one question.
        t = target.strip()
        if t.startswith("<") and t.endswith(">"):
            t = t[1:-1]
        t = unquote(t.split("#", 1)[0])
        if not t or t.startswith(("http://", "https://", "mailto:")):
            continue
        if "." not in os.path.basename(t):  # only file-like targets
            continue
        resolved = os.path.normpath(os.path.join(entity, t))
        if not os.path.exists(resolved):
            findings.append(Finding("ERROR", "catalog", rel(catalog_path),
                                    f"catalog entry points at a missing file: {t}"))


def _table_separator(line: str) -> bool:
    """True for a table's delimiter row (`|---|:--:|`), given a stripped line.

    Every cell has to be a delimiter cell, as Markdown requires: a row with one empty
    cell (`| | --- |`, `| | |`, `||---|`) is not a separator, and taking it for one would
    turn the row above it into a header and drop a real entry from measurement. So only
    one outer pipe comes off each end — a second one borders an empty cell.
    """
    if not line.startswith("|"):
        return False
    body = line[1:-1] if line.endswith("|") and len(line) > 1 else line[1:]
    return all(DELIMITER_CELL_RE.fullmatch(cell.strip()) for cell in body.split("|"))


def catalog_entries(text: str):
    """Yield (line_number, entry_text) for every entry in a catalog.md.

    Two shapes, because the catalogs in a real repository are not uniform: a bullet
    (`- \\`file\\` — what it is`, opened by `-`, `*` or `+`) and a table row
    (`| question | file |`). Skipping the table form would under-count by roughly a
    third — one large catalog here is written entirely that way — and a threshold that
    silently ignores a format is a threshold that means something different per file.

    Neither the separator row (`|---|---|`) nor the header row above it is an entry:
    both name columns, not files. A pipe-delimited block with no separator row is not a
    table to Markdown, but its rows are measured anyway — skipping them would let a
    catalog written that way pass unmeasured, while a header row is rarely long enough
    to cross the threshold. A bullet that names no file — by code span, by link, or by a
    bold run ending like a filename — is not an entry either: a bare sentence in a
    catalog is prose around the list.

    A bullet is yielded with its wrapped continuation lines folded in, because an
    entry is a logical item and a hard wrap is a typographic accident: measuring only
    the first physical line let an entry of 2 000 characters pass under a threshold of
    1 000 as long as the author pressed Enter. Seven entries in this repository were
    invisible that way. A nested list item is NOT a continuation — it is its own entry,
    measured on its own, so a bullet grouping eleven short ones does not inherit their
    combined length. Folding stops at a blank line as well, which under-counts a
    multi-paragraph item; that direction is the safe one for a threshold.
    """
    lines = text.splitlines()
    n = 0
    while n < len(lines):
        line = lines[n].strip()
        n += 1
        if line.startswith("|"):
            if _table_separator(line):
                continue
            if n < len(lines) and _table_separator(lines[n].strip()):
                continue  # the header row: a separator follows it
            yield n, line
        elif BULLET_RE.match(line):
            if not ("`" in line or "[" in line or BOLD_FILE_RE.match(line)):
                continue
            start = n
            parts = [line]
            while n < len(lines):
                nxt = lines[n]
                if not nxt.startswith((" ", "\t")) or not nxt.strip():
                    break
                if CONTINUATION_STOP_RE.match(nxt.strip()):
                    break
                parts.append(nxt.strip())
                n += 1
            yield start, " ".join(parts)


def check_catalog_row_length(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#21 a catalog.md entry that grew from a headline into a paragraph.

    A catalog entry answers two questions — what is this file, and why would I open it.
    Anything past that is a summary of the file, which belongs in the file. Nothing
    bounded it until this check, although the same rule has bounded a closed `status.md`
    row since #17; the threshold is deliberately the same value, for the same reason.

    A WARN, not an ERROR, unlike #22: shortening an entry is an editorial act, the entry
    is sometimes the only description a file has, and it cannot be repaired without a
    human deciding what to keep. While the repository still carries a backlog of such
    entries, an ERROR would make the linter permanently red and hand `/sa-close-session`
    scopes the session never touched. The level rises after the debt is paid, exactly
    the road check #19 took.

    Entities on the exclusion list are skipped whatever their entries look like — but
    only when the list actually carries the reason. An exemption with a blank reason is
    indistinguishable from an oversight, which is the whole ground on which the config
    format requires one; honouring it would let a one-word edit disable the check with
    nothing left to argue with later. So a reasonless entry is reported and the entity
    is checked anyway.

    `.get` with defaults, same reason as #16 and #17: a config written before this check
    existed keeps working instead of crashing the whole run on a missing key.
    """
    limit = cfg["thresholds"].get("catalog_row_max_chars", 1000)
    excluded = cfg.get("catalog_row_length_exclude") or {}
    name = os.path.basename(entity)
    if name in excluded:
        if str(excluded.get(name) or "").strip():
            return
        findings.append(Finding("WARN", "catalog-row-length", rel(entity),
                                "entity is on catalog_row_length_exclude with no reason "
                                "— an exemption nobody can argue with later is "
                                "indistinguishable from an oversight, so the check runs "
                                "anyway; write the reason or drop the entry"))
    for dirpath, dirnames, filenames in walk_entity(entity):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        if "catalog.md" not in filenames:
            continue
        p = os.path.join(dirpath, "catalog.md")
        oversized = [(n, len(entry)) for n, entry in catalog_entries(read_text(p))
                     if len(entry) > limit]
        # One finding per entry — the fix is per entry, so the finding says which one:
        # the line it starts on. Past the cap the tail is stated once, so a catalog where
        # everything grew cannot bury every other check.
        for n, chars in oversized[:ROW_LENGTH_FINDINGS_PER_FILE]:
            findings.append(Finding("WARN", "catalog-row-length", rel(p),
                                    f"line {n}: catalog entry is {chars} characters (>{limit}) "
                                    "— an entry says what the file is and why to open it; "
                                    "move the summary into the file itself or into data/"))
        if len(oversized) > ROW_LENGTH_FINDINGS_PER_FILE:
            rest = len(oversized) - ROW_LENGTH_FINDINGS_PER_FILE
            findings.append(Finding("WARN", "catalog-row-length", rel(p),
                                    f"(+{rest} more entries over {limit} characters in this file)"))


def check_index(root_cfg: dict, entities: list[str], findings: list[Finding]) -> None:
    """#2 index <-> folders (forward: folder without row; reverse: ghost row)."""
    base = os.path.join(REPO_ROOT, root_cfg["path"])
    index_path = os.path.join(base, root_cfg["index"])
    if not os.path.isfile(index_path):
        findings.append(Finding("ERROR", "index", rel(index_path),
                                f"index file missing ({root_cfg['index']})"))
        return
    index_text = read_text(index_path)
    names = [os.path.basename(e) for e in entities]

    # forward: every entity folder must be named in the index
    for name in names:
        if name not in index_text:
            findings.append(Finding("ERROR", "index", rel(os.path.join(base, name)),
                                    f"folder with no row in {root_cfg['index']}"))

    # reverse: entity-style tokens in table first cells must map to a folder
    known = set(names)
    for line in index_text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not cells:
            continue
        token = cells[0]
        token = re.sub(r"[*`\[\]]", "", token).strip()
        if not token or token in INDEX_STOPWORDS or token.startswith("-"):
            continue
        if ENTITY_TOKEN_RE.match(token) and token not in known:
            findings.append(Finding("ERROR", "index", rel(index_path),
                                    f"phantom index row with no folder: {token}"))


def check_index_files(root_cfg: dict, findings: list[Finding]) -> None:
    """#2, file variant — for scopes whose entities are single .md files, not folders.

    Such an entity is one markdown file, so the folder-shaped checks (#1, #3, #5, #6,
    #7, #8, #9) have nothing to bite on. Only the index correspondence carries value
    here — and it carries more of it when the scope is maintained mechanically (a sync
    from an external system, say): drift between the table and the directory means the
    sync broke, not that somebody forgot a row.
    """
    base = os.path.join(REPO_ROOT, root_cfg["path"])
    if not os.path.isdir(base):
        return
    index_name = root_cfg["index"]
    index_path = os.path.join(base, index_name)
    if not os.path.isfile(index_path):
        findings.append(Finding("ERROR", "index", rel(index_path),
                                f"index file missing ({index_name})"))
        return
    index_text = read_text(index_path)

    present = {
        fn for fn in os.listdir(base)
        if fn.endswith(".md") and not fn.startswith("_") and not fn.startswith(".")
        and os.path.isfile(os.path.join(base, fn))
    }

    # forward: every entity file must be named in the index
    for fn in sorted(present):
        if fn not in index_text:
            findings.append(Finding("ERROR", "index", rel(os.path.join(base, fn)),
                                    f"file with no row in {index_name}"))

    # reverse: every local .md link target in the index must resolve to a real file
    for target in MD_LINK_RE.findall(index_text):
        t = target.strip().split("#", 1)[0]
        if not t or t.startswith(("http://", "https://", "mailto:")):
            continue
        if not t.endswith(".md"):
            continue
        if not os.path.exists(os.path.normpath(os.path.join(base, t))):
            findings.append(Finding("ERROR", "index", rel(index_path),
                                    f"phantom index row with no file: {t}"))


# --- the Markdown parser ---------------------------------------------------------
# What a fenced code block and an ATX heading are is answered by the heading-tree script,
# loaded by its path — the one parser the heading tree, this linter and the tools outside
# the template that read Markdown share (tools/README.md → "What the template exports as a
# library"). A copy here would read a line one way while the script that writes the
# heading #22 guards reads it another, and nothing would say so. #22, #26 and #30 read
# Markdown through it.
SECTIONS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                             "sections", "sections.py")
# What this file calls on the module; a file at the path without one of them is no parser.
SECTIONS_FUNCTIONS = ("fence_run", "closes_fence", "fenced_lines", "atx_heading",
                      "parse", "find", "markdown_files")
_sections = None


class ParserUnavailable(RuntimeError):
    """The Markdown parser will not load; the message names its path and the reason."""


def sections_module():
    """sections.py as a module, loaded once per process.

    Raises ParserUnavailable — naming the path and the reason — when the file is missing,
    raises while it loads, or lacks a function this file calls. Never None, and never a
    parser of the linter's own in its place: a check that read Markdown some other way
    would answer for a file the writer reads differently. `run()` turns the exception into
    one ERROR; a caller of a single check gets the exception itself.
    """
    global _sections
    if _sections is None:
        path = os.path.abspath(SECTIONS_PATH)
        if not os.path.isfile(path):
            raise ParserUnavailable(f"the Markdown parser {path} is missing")
        name = "context_lint_sections"
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            # dataclasses look their module up in sys.modules while the class is built
            sys.modules[name] = module
            spec.loader.exec_module(module)
            missing = [f for f in SECTIONS_FUNCTIONS if not callable(getattr(module, f, None))]
            if missing:
                raise ImportError("it defines no " + ", ".join(missing))
        except Exception as exc:  # noqa: BLE001 — what a module's top level raises is unbounded
            sys.modules.pop(name, None)
            raise ParserUnavailable(f"the Markdown parser {path} could not be loaded "
                                    f"({type(exc).__name__}: {exc})") from exc
        _sections = module
    return _sections


def check_index_log(config: dict, scope_abs: str | None, findings: list[Finding]) -> None:
    """#22 an `_index.md` carrying the history of its own changes.

    The index is read on every entry into the scope; its change history answers a
    question almost nobody asks at that moment. Left inside, it grows without bound and
    is paid for on every read — `context/projects/_index.md` reached 83 kB, of which
    78 kB was its own log, with the convention against it already written in the file's
    own header. A sentence in a header is not a guard; this is.

    ERROR rather than WARN because the repair is mechanical and loses nothing: the
    section is dropped, since git already holds the history and the commit that changes
    the index names the change.
    The whole backlog was paid in the change that introduced this check, so the level
    does not make the linter permanently red — the condition check #19 had to meet.

    Runs over every directory the config declares (scan roots, file scopes, single
    entities such as the company, the task registry) rather than per entity: a nested
    `_index.md` deep inside `data/` is as much an index as the scope root's.

    Those three cover the scopes the rest of the linter knows about, and an index can
    sit outside all of them — a generated one under `operations/`, say. `index_log_roots`
    names any further trees to walk, so the guard's reach is a line in the config rather
    than a directory name compiled into a template that does not own it. Left out, the
    reach is the declared scopes and nothing else.

    Code blocks are skipped — fenced by their own character and run length, or indented
    by four spaces. Inside one the text is an example of a heading, not a heading, and
    at ERROR level that difference is the difference between a guard and a trap for
    whoever documents the rule in the file it governs.
    """
    parser = sections_module()
    seen: set[str] = set()
    bases = [r["path"] for r in config.get("scan_roots", [])]
    bases += [r["path"] for r in config.get("file_scopes", [])]
    bases += [r["path"] for r in config.get("single_entities") or []]
    tcfg = config.get("task_registry") or {}
    if tcfg.get("registry_path"):
        bases.append(tcfg["registry_path"])
    bases += list(config.get("index_log_roots") or [])

    for base in bases:
        abs_base = os.path.join(REPO_ROOT, base)
        if not os.path.isdir(abs_base):
            continue
        for dirpath, dirnames, filenames in os.walk(abs_base):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            if "_index.md" not in filenames:
                continue
            # Normalised before the `seen` test, not after: the declared bases are
            # written with forward slashes, so on Windows one walk yields
            # `...\context/projects/EXAMPLE_PROJECT\_index.md` and another
            # `...\context\projects\EXAMPLE_PROJECT\_index.md` for the same file. Two spellings,
            # one file, and a config that names both a tree and a scope inside it —
            # which is the normal case — reported it twice.
            p = os.path.abspath(os.path.join(dirpath, "_index.md"))
            if p in seen:
                continue
            seen.add(p)
            # Component boundary, not a string prefix: `.../EXAMPLE_PROJECT` must not select
            # `.../EXAMPLE_PROJECT-OLD`, which is exactly what a bare startswith would do and
            # what a scoped run promises it will not.
            #
            # Tested in both directions, because the index a narrowed run is likeliest
            # to have touched is the one ABOVE it: the index protocol makes updating the
            # scope's `_index.md` part of editing any entity inside it. Downwards only
            # dropped exactly that file — a run scoped to one entity, or to one
            # file-shaped prospect, never looked at the index it had just rewritten, and
            # a log section there went unreported until somebody ran the whole
            # repository. The other index checks include the ancestor root already.
            here = os.path.abspath(dirpath)
            if scope_abs is not None and not (
                    _under(here, scope_abs) or _under(scope_abs, here)):
                continue
            # A fenced block is an example, not a section. #22 is an ERROR, so an index
            # quoting `## Recent Changes` to explain the very rule — which is exactly
            # what a README-ish index would do — would otherwise fail the build over
            # text that is not a heading at all.
            lines = read_text(p).splitlines()
            for line, code in zip(lines, parser.fenced_lines(lines)):
                if code:
                    continue
                heading = parser.atx_heading(line)
                # Compared the way an author varies it: no case, no colon after the title.
                if heading is not None and heading[1].strip(":").strip().lower() in INDEX_LOG_HEADINGS:
                    findings.append(Finding(
                        "ERROR", "index-log", rel(p),
                        f"index carries its own change history (`{line.strip()}`) — "
                        "drop the section — git holds the history and the commit "
                        "that changes the index names the change; the index lists what "
                        "the scope contains, not what happened to it"))
                    break  # one finding per file: the fix is the whole section


# check #23: how an actor names itself. `human:` and `process:` carry an id after the
# colon; a tool or an agent names itself `<vendor>/<version>`. The prefix is the whole
# point of the field — an actor written as a bare name says who, never what kind, and a
# level derived from it could not tell a person from the agent that wrote the entry.
_VERIFIED_ACTOR_RE = re.compile(
    r"^(?:human|process):[^\s:/]+$"
    r"|^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._+-]*$")

_VERIFIED_ACTOR_HELP = ("`human:<id>` for a person, `process:<id>` for an automated "
                        "process, `<vendor>/<version>` for a tool or an agent")

# Directories whose contents are put DOWN rather than settled: raw material kept
# (`archive/`, `inbox/`), the text of what was sent (`communication/`), sealed artefacts
# (`output/`), and `tasks/`, which carries a header contract of its own. A `data/`
# directory nested inside one of them — `<ENTITY>/archive/2026/data/` — is still put-down
# material, so the segment that puts it there outranks the segment that would pull it in.
#
# Named once, here, because check #23 and the confirmation command must not disagree
# about it. A file one of them calls confirmable while the other never looks at it is the
# worst of the two possible errors: a confirmation validated by nothing.
VERIFIED_PUT_DOWN_DIRS = ("archive", "communication", "output", "inbox", "tasks")

# A `verified` key in the raw header text. Only consulted when the header failed to
# parse, so that a trace made unreadable is not mistaken for one never written — which
# is also why the pattern is not anchored to a line start alone: a header broken badly
# enough to stop parsing may carry the key quoted, or inside a flow mapping
# (`{verified: [...]`), and a line-anchored pattern misses exactly those. Detecting the
# key structurally is not available in this branch by construction: it runs precisely
# because nothing could parse the header.
_VERIFIED_TOP_KEY_RE = re.compile(r"""(?:^|[{,])[ \t]*(?P<q>['"]?)verified(?P=q)[ \t]*:""",
                                  re.M)


def _frontmatter_block(text: str) -> str | None:
    """Return the raw header text after the opening fence, or None if there is none.

    The closing fence is found where `parse_frontmatter` finds it. When there is none,
    the rest of the file is returned rather than nothing: a fence opened and never closed
    is one of the shapes a broken header takes, and answering None there would hand the
    very case this fallback exists for back to the silence owed only to an ABSENT field.
    The price is a body line beginning `verified:` in a document that opens on a thematic
    break, reported as a header that does not parse — which, read as a header, it is.
    """
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    return text[3:] if end == -1 else text[3:end]


def _verified_at_error(at) -> str | None:
    """Return the reason `at` is not ISO 8601 with an explicit offset, or None.

    YAML resolves a well-formed timestamp to a datetime and a bare date to a date, so
    the value arrives already typed more often than not; a string only survives when it
    parsed as nothing else, which is exactly the malformed case. Both shapes have to be
    judged, and the offset is the property that matters: a wall-clock time with no zone
    is ambiguous by an hour twice a year, and this field's whole job is to be comparable
    with the file's last-modified time.
    """
    if isinstance(at, _dt.datetime):
        return None if at.tzinfo is not None else "no UTC offset"
    if isinstance(at, _dt.date):
        return "a date with no time or offset"
    if not isinstance(at, str):
        return "not a timestamp"
    try:
        parsed = _dt.datetime.fromisoformat(at.strip().replace("Z", "+00:00"))
    except ValueError:
        return "not ISO 8601"
    return None if parsed.tzinfo is not None else "no UTC offset"


def verified_entry_problems(entry) -> list[str]:
    """Every way one `verified` entry is malformed, in the words check #23 reports.

    Named once, here, for the same reason as `VERIFIED_PUT_DOWN_DIRS`: the confirmation
    command reads this too, and the two must not hold different opinions about what
    malformed means. A second copy would agree on the day it was written and drift on the
    first change to either — and the failure it produces is silent in the worst way. The
    command appends rather than repairs, so an entry it waves through while the check
    calls it an ERROR leaves a file that reports a confirmation was recorded and a linter
    that says the field is broken, with nothing to say which of them to believe.

    An empty list means the entry is well formed; the order is the order a reader fixes
    them in.
    """
    if not isinstance(entry, dict):
        return [f"`verified` entry is not a mapping ({entry!r}) — each entry carries "
                "`by` and `at`"]
    problems = []
    if "by" not in entry:
        problems.append("`verified` entry has no `by` — it records that something was "
                        "confirmed without recording by whom, which is the one question "
                        "the field exists to answer")
    elif not _VERIFIED_ACTOR_RE.match(str(entry["by"]).strip()):
        problems.append(f"`verified` actor `{entry['by']}` carries no recognised kind — "
                        f"use {_VERIFIED_ACTOR_HELP}")
    if "at" not in entry:
        problems.append("`verified` entry has no `at` — a confirmation with no time "
                        "cannot be compared with the file's last change")
    else:
        why = _verified_at_error(entry["at"])
        if why:
            problems.append(f"`verified` time `{entry['at']}` is {why} — use ISO 8601 "
                            "with an explicit UTC offset, e.g. 2026-03-04T11:20:00+01:00")
    return problems


def verified_bases(config: dict) -> list[str]:
    """The trees check #23 walks, as written in the config after `apply_layout()`: every
    scope, file scope and single entity (the company).

    Named once, here, because the confirmation command asks the same question and must
    get the same answer — a file one of them walks and the other does not is confirmable
    and validated by nothing, or validated and unconfirmable.
    """
    entries = [*(config.get("scan_roots") or []), *(config.get("file_scopes") or []),
               *(config.get("single_entities") or [])]
    return [r["path"] for r in entries if isinstance(r, dict) and r.get("path")]


def verified_file_patterns(config: dict) -> list[str]:
    """The single files in the confirmation scope beside the directory rule — the glob
    patterns of `verified_scope.files`, from the repository root (`**` any number of
    directories, `*` within one segment), whether or not a scanned tree holds them.

    The directory rule reads a whole `data/` or `deliverables/` as settled facts; some files
    a person confirms live elsewhere by design, such as the record of a person's labels
    beside the checker they confirm. A pattern names such a file and nothing next to it.

    Named once, here, for the same reason as `verified_bases`: the confirmation command
    reads this too, and a file one of them takes in while the other never looks at it is
    confirmable and validated by nothing.
    """
    vcfg = config.get("verified_scope") or {}
    out = []
    for pattern in vcfg.get("files") or []:
        norm = str(pattern or "").replace("\\", "/").strip().strip("/")
        if norm:
            out.append(norm)
    return out


def verified_file_match(relpath: str, config: dict) -> bool:
    """True when a repository-relative path is named by a pattern of `verified_scope.files`."""
    return any(_glob_re(p).fullmatch(relpath) for p in verified_file_patterns(config))


def check_verified_shape(config: dict, scope_abs: str | None,
                         findings: list[Finding]) -> None:
    """#23 a confirmation trace that is present but malformed.

    The check reads the SHAPE of `verified` and never its absence. "Unconfirmed" is the
    base's default state, not a debt: a file with no field is the ordinary case, and
    warning about it would put a finding on thousands of files at once — the surest way
    to make a new check ignored within a week. What gets checked is the entry somebody
    deliberately wrote, because that is the only place a mistake can hide behind the
    appearance of a confirmation.

    ERROR, not WARN, and for the same reason as #22: each failure has one mechanical
    repair — add the missing key, prefix the actor, rewrite the timestamp — and there is
    no backlog to pay off, since no file carried the field when the check landed.

    The check cannot, and does not try to, judge whether a `human:` entry is truthful.
    An entry an agent awarded itself is byte-identical to one written after the person
    confirmed. That is a rule in the doctrine, not something a linter can recover, and
    pretending otherwise here would be worse than leaving it stated where it belongs.

    Scope comes from `verified_scope` in the config — directory names matched at any
    depth, so a nested engagement's `data/` counts as much as the entity's own, while a
    `data/` nested under put-down material is not (`VERIFIED_PUT_DOWN_DIRS`). Left
    unconfigured — a base that records no confirmations — the check is skipped in
    silence. The template ships `data` and `deliverables`, its own entity layout; which
    subtrees to exclude is repository data, and ships empty. Beside the directories, the
    patterns of `verified_scope.files` name single files in scope wherever they lie
    (`verified_file_patterns`) — walked even outside the scanned trees, still `.md` only,
    still out of scope under put-down material or an exclusion. The template ships none.
    """
    vcfg = config.get("verified_scope") or {}
    dirs = set(vcfg.get("dirs") or [])
    patterns = verified_file_patterns(config)
    pattern_res = [_glob_re(pattern) for pattern in patterns]
    if not dirs and not patterns:
        return

    # An exemption with a blank reason is indistinguishable from an oversight, so it is
    # reported and the subtree is checked anyway — the same bargain #21 strikes, for the
    # same reason: a one-word edit must not be able to silence a check with nothing left
    # to argue with later.
    excludes = []
    for path, reason in (vcfg.get("exclude") or {}).items():
        norm = str(path).replace("\\", "/").strip("/")
        if str(reason or "").strip():
            excludes.append(norm)
        else:
            findings.append(Finding("WARN", "verified-shape", norm,
                                    "subtree is on verified_scope.exclude with no reason "
                                    "— an exemption nobody can argue with later is "
                                    "indistinguishable from an oversight, so the check "
                                    "runs anyway; write the reason or drop the entry"))

    # The files to look at: every `.md` under the trees the linter walks, then the files the
    # patterns of `verified_scope.files` name wherever they lie — a file outside
    # the scanned trees. One walk per pattern,
    # segment by segment, so a pattern enters only the folders it names.
    def candidates():
        for base in verified_bases(config):
            abs_base = os.path.join(REPO_ROOT, base)
            if os.path.isdir(abs_base):
                yield from iter_files(abs_base)
        for pattern in patterns:
            for r in _glob_files("", pattern, []):
                yield os.path.join(REPO_ROOT, *r.split("/"))

    seen: set[str] = set()
    for path in candidates():
        if not path.endswith(".md"):
            continue
        p = os.path.abspath(path)
        if p in seen:  # a config naming both a tree and a scope inside it, or a pattern
            continue
        seen.add(p)
        if scope_abs is not None and not _under(p, scope_abs):
            continue
        relpath = rel(p)
        if any(relpath == e or relpath.startswith(e + "/") for e in excludes):
            continue
        segments = relpath.split("/")[:-1]
        # Directory segments only: a file called `data.md` is not a directory of settled
        # facts, and the filename never decides scope — except a file a pattern names.
        if (not any(seg in dirs for seg in segments)
                and not any(rx.fullmatch(relpath) for rx in pattern_res)):
            continue
        if any(seg in VERIFIED_PUT_DOWN_DIRS for seg in segments):
            continue
        text = read_text(p)
        fm = parse_frontmatter(text)
        if not fm:
            # `{}` means either "delimited but empty" or "did not parse", and only the
            # second can hide a malformed trace: an unterminated list under `verified`
            # reaches here looking exactly like a file that never had the field. The
            # silence this check owes is to the ABSENT field, never to one written and
            # then made unreadable, so the raw block gets one look before moving on.
            block = _frontmatter_block(text)
            if block is not None and _VERIFIED_TOP_KEY_RE.search(block):
                findings.append(Finding("ERROR", "verified-shape", relpath,
                                        "the header carries a `verified` key but does "
                                        "not parse as YAML, so the trace cannot be "
                                        "read at all — repair the header"))
            continue  # the default state, and the loudest thing this check never says
        if "verified" not in fm:
            continue
        raw = fm["verified"]
        # A single entry may be written as a bare mapping with no list dash; it means
        # a one-item list and is read as one rather than rejected on punctuation.
        entries = [raw] if isinstance(raw, dict) else raw if isinstance(raw, list) else None
        if entries is None:
            findings.append(Finding("ERROR", "verified-shape", relpath,
                                    "`verified` is neither a list of entries nor a "
                                    "single entry — each entry carries `by` and `at`"))
            continue
        for entry in entries:
            for problem in verified_entry_problems(entry):
                findings.append(Finding("ERROR", "verified-shape", relpath, problem))


# check #25: Python started by the interpreter's name. No name works on every supported
# station — Windows may have no `python3`, macOS no `python` — so a script is started
# through the one entry point, which also holds the only minimum-version threshold
# (AGENTS.md -> "Starting a script"). What counts is a name in COMMAND POSITION followed
# by an argument an interpreter takes: an option, a path, a script, a variable, a
# placeholder, a heredoc. A name on its own — "never by the name `python`" — is prose.
#
# Command position: the start of a line, or after whitespace, a shell operator, a
# backtick, a quote, `!` (a shell escape in a prompt) or an opening bracket. Not after a
# letter (`ipython`, `cpython`), and not after a slash: `tools/py` is the entry point,
# and an interpreter given by its full path is a path, not a name.
# After the name: `pythonw` and `pyw` are a different program (a deliberate launch with no
# console window), `python-dotenv` a package, `PYTHONPATH` a variable — none of them is
# followed by whitespace where the name ends, and the match is case-sensitive.
# `py` is the Windows launcher; `py -3` with nothing after it is how prose names it.
INTERPRETER_CALL_RE = re.compile(
    r"(?:^|(?<=[\s;&|()`\"'!\[{]))"
    r"(?P<name>python(?:3(?:\.\d+)?)?(?:\.exe)?|py(?:\.exe)?(?:[ \t]+-3(?:\.\d+)?)?)"
    r"[ \t]+"
    r"(?P<arg>-{1,2}[A-Za-z][\w-]*"          # an option: -m, -c, -u, -X, --version
    r"|[\"']?[$<~.{][^\s\"'`]*"              # a variable, a heredoc, a relative path, {placeholder}
    r"|[\"']?[\w.-]*[/\\][^\s\"'`]*"         # a path with a directory in it
    r"|[\"']?[\w.-]+\.pyw?\b)"               # a script by its file name
)
# check #25: the entry point itself is where the interpreter names legitimately live.
INTERPRETER_ENTRY_POINT = "tools/py"
# check #25: per-file cap, for the same reason as ROW_LENGTH_FINDINGS_PER_FILE — except
# that the lines past the cap are still named, because each one is a place to edit.
INTERPRETER_FINDINGS_PER_FILE = 5
_GLOB_MAGIC_RE = re.compile(r"[*?]")


def interpreter_calls(line: str) -> list[str]:
    """Every place in one line where Python is started by name, as `name first-argument`.

    A shebang is not a call written for a person or an agent to run: it is read by the
    kernel of the station the file is executed on, and the entry point itself starts
    with one.
    """
    if line.lstrip().startswith("#!"):
        return []
    return [" ".join(f"{m.group('name')} {m.group('arg')}".split())
            for m in INTERPRETER_CALL_RE.finditer(line)]


def _glob_segments(pattern: str) -> list[str]:
    return [s for s in str(pattern).replace("\\", "/").split("/") if s not in ("", ".")]


def _glob_segment_re(segment: str) -> str:
    return "".join("[^/]*" if ch == "*" else "[^/]" if ch == "?" else re.escape(ch)
                   for ch in segment)


def _glob_re(pattern: str) -> re.Pattern:
    """`**` is any number of directories, `*` and `?` stay within one path segment."""
    segments = _glob_segments(pattern)
    parts = []
    for i, seg in enumerate(segments):
        last = i == len(segments) - 1
        if seg == "**":
            parts.append(".*" if last else "(?:[^/]+/)*")
        else:
            parts.append(_glob_segment_re(seg) + ("" if last else "/"))
    return re.compile("".join(parts))


def _glob_excluded(relpath: str, excludes: list[re.Pattern]) -> bool:
    """True when the path, or any directory above it, matches an exclude pattern."""
    parts = relpath.split("/")
    return any(rx.fullmatch("/".join(parts[:i]))
               for i in range(1, len(parts) + 1) for rx in excludes)


def _is_directory_link(path: str) -> bool:
    """A symlink, or on Windows a junction — which `os.path.islink` does not report, so
    `os.walk` without `followlinks` skips the first and enters the second.

    `os.path.isjunction` arrived in Python 3.12 and `tools/py` accepts 3.10: before it, a
    junction is told by the mount-point reparse tag of the entry itself."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction:
        return isjunction(path)
    try:
        return os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except (OSError, AttributeError):  # a missing path, or a system with no reparse tags
        return False


def _glob_files(base: str, pattern: str, excludes: list[re.Pattern]) -> list[str]:
    """Repository-relative files under `base` (repository-relative, "" for the root)
    matching `pattern`, which is relative to `base`.

    Walked segment by segment rather than by one walk over `base`, so that
    `context/projects/*/skills/**` lists the projects and enters only their `skills/`,
    instead of reading every file of every project to throw nearly all of them away.
    A hidden directory is entered only where a pattern names it (`.claude/commands/**`):
    a wildcard does not match it, the way a shell glob does not, which keeps `.git` and
    the editors' link directories out of any `**`. Nor does `**` enter a directory link on
    any system: the skill-linking script exposes a department's tool as `tools/<tool>`,
    and walking it would report the same file twice, under a path no exemption names.
    """
    segments = _glob_segments(pattern)
    if not segments:
        return []

    def join(a: str, b: str) -> str:
        return f"{a}/{b}" if a else b

    def absolute(r: str) -> str:
        return os.path.join(REPO_ROOT, *r.split("/")) if r else REPO_ROOT

    whole = _glob_re("/".join(segments))
    found: list[str] = []
    dirs = [base]
    for i, seg in enumerate(segments):
        last = i == len(segments) - 1
        if seg == "**":
            for d in dirs:
                for dirpath, dirnames, filenames in os.walk(absolute(d)):
                    here = rel(dirpath)
                    here = "" if here == "." else here
                    dirnames[:] = sorted(
                        n for n in dirnames if not n.startswith(".")
                        and not _is_directory_link(os.path.join(dirpath, n))
                        and not _glob_excluded(join(here, n), excludes))
                    for fn in sorted(filenames):
                        r = join(here, fn)
                        within = r[len(base) + 1:] if base else r
                        if (not fn.startswith(".") and whole.fullmatch(within)
                                and not _glob_excluded(r, excludes)):
                            found.append(r)
            return found
        if _GLOB_MAGIC_RE.search(seg):
            rx = re.compile(_glob_segment_re(seg))
            candidates = []
            for d in dirs:
                try:
                    names = sorted(os.listdir(absolute(d)))
                except OSError:
                    continue
                candidates += [join(d, n) for n in names if rx.fullmatch(n)
                               and (seg.startswith(".") or not n.startswith("."))]
        else:
            candidates = [join(d, seg) for d in dirs]
        nxt = []
        for r in candidates:
            if _glob_excluded(r, excludes):
                continue
            if last:
                if os.path.isfile(absolute(r)):
                    found.append(r)
            elif os.path.isdir(absolute(r)):
                nxt.append(r)
        dirs = nxt
    return found


def _configured_files(cfg: dict, entities: list[str]) -> set[str]:
    """Repository-relative files one check's `include`, `entity_include` and `exclude` name.

    The one expansion of those three lists, shared by every check whose reach is written
    that way (#25, #29): `include` are globs from the repository root, `entity_include`
    globs resolved against every entity the run knows, `exclude` prunes a path and
    everything below it. Two checks expanding the same three keys with two pieces of code
    would sooner or later read two different sets for one config.
    """
    include = list(cfg.get("include") or [])
    entity_include = list(cfg.get("entity_include") or [])
    excludes = [_glob_re(p) for p in cfg.get("exclude") or [] if _glob_segments(p)]
    files: set[str] = set()
    for pattern in include:
        files.update(_glob_files("", pattern, excludes))
    for entity in entities:
        base = rel(os.path.abspath(entity))
        for pattern in entity_include:
            files.update(_glob_files(base, pattern, excludes))
    return files


def interpreter_scan_files(config: dict, entities: list[str]) -> list[str]:
    """The repository-relative files check #25 reads, sorted — the entry point left out.

    Its own function so the question "what does this config make the check read" has an
    answer that is the check's, not a re-implementation of it.
    """
    files = _configured_files(config.get("interpreter_by_name") or {}, entities)
    return sorted(f for f in files if f != INTERPRETER_ENTRY_POINT
                  and not f.endswith("/" + INTERPRETER_ENTRY_POINT))


def check_interpreter_by_name(config: dict, scope_abs: str | None, entities: list[str],
                              findings: list[Finding]) -> None:
    """#25 Python started by the interpreter's name instead of through `tools/py`.

    No interpreter name works on every supported station, and a command written on one
    of them fails on the other without saying why — in a hook, silently. The rule is to
    start every script through `tools/py` (AGENTS.md -> "Starting a script"), and this
    check is what keeps the rule true after the day the calls were rewritten: the next
    skill copied from an old one, the next hook pasted from a forum. It also replaces a
    version check at the top of every script — the minimum version has one home, the
    entry point, and a script reached through it never needs to ask.

    Which files are read is configuration, never code: `interpreter_by_name.include` is
    a list of repository-relative globs, `entity_include` a list of globs resolved
    against every entity the run knows (a department's `skills/**` and `AGENTS.md`,
    without naming the department root a second time), and `exclude` prunes paths — the
    editors' link directories, worktrees, archives. The entry point itself is never
    reported: it is the one file whose job is to name the interpreters. Left
    unconfigured, the check is skipped in silence, so a config predating it still runs.

    An ERROR from its first day, the road #22 and #23 took: the repair is mechanical and
    has one known form — the name gives way to `tools/py`. A bad example written out in
    full is a call like any other; to show the wrong form, name the interpreter alone.
    """
    for relpath in interpreter_scan_files(config, entities):
        abspath = os.path.join(REPO_ROOT, *relpath.split("/"))
        if scope_abs is not None and not _under(os.path.abspath(abspath), scope_abs):
            continue
        hits = []
        for number, line in enumerate(read_text(abspath).splitlines(), 1):
            calls = interpreter_calls(line)
            if calls:
                hits.append((number, calls))
        for number, calls in hits[:INTERPRETER_FINDINGS_PER_FILE]:
            named = ", ".join(f"`{c}`" for c in calls)
            verb = "starts" if len(calls) == 1 else "start"
            findings.append(Finding(
                "ERROR", "interpreter-by-name", relpath,
                f"line {number}: {named} {verb} Python by name — use `tools/py` instead: "
                "no interpreter name works on every supported station"))
        rest = [number for number, _ in hits[INTERPRETER_FINDINGS_PER_FILE:]]
        if rest:
            findings.append(Finding(
                "ERROR", "interpreter-by-name", relpath,
                f"(+{len(rest)} more lines starting Python by name: "
                f"{', '.join(map(str, rest))} — use `tools/py` instead)"))


# check #33: the standard-library entry points that take `text=`, `universal_newlines=` and
# `encoding=`. `getoutput` and `getstatusoutput` take none of the three, so they are no
# call this check can ask about.
SUBPROCESS_ENTRY_POINTS = frozenset({"run", "check_output", "Popen", "call", "check_call"})
# check #33: the two spellings of "decode the child's output as text".
SUBPROCESS_TEXT_KEYWORDS = ("text", "universal_newlines")
# check #33: a file that never writes `text=True` has no call to report, and parsing 12 MB of
# Python on every lint costs seconds where reading it as bytes costs 0.2 s — so the tree is
# built only for a file that names `subprocess` and writes one of the two keywords as `True`.
# It may let a file through for nothing (`text=True` in a call that is not subprocess's),
# never keep one back.
SUBPROCESS_TEXT_TRUE_RE = re.compile(rb"\b(?:text|universal_newlines)\s*=\s*True\b")
# check #33: how many calls of one file a finding names before the tail is summed up.
SUBPROCESS_CALLS_PER_FINDING = 8
# check #33: a command word that is a variable named after git (`GIT`, `git_bin`).
GIT_WORD_RE = re.compile(r"git(?:_\w+)?", re.IGNORECASE)
# check #33: git subcommands whose output is file paths, the case that goes wrong first —
# git writes a path in UTF-8, and a path decoded as cp1250 names a file nobody has.
GIT_PATH_SUBCOMMANDS = frozenset({
    "ls-files", "diff", "diff-tree", "diff-index", "status", "ls-tree", "grep", "worktree",
    "check-ignore",
})
# check #33: subcommands that print paths only when one of these options asks for them —
# `log` and `show` print commit messages unless asked for the names of the files, and
# `rev-parse HEAD` prints a commit, not a path.
GIT_NAME_LISTING_FLAGS = frozenset({
    "--name-only", "--name-status", "--stat", "--numstat", "--raw", "--summary",
})
GIT_PATH_WHEN_ASKED = {
    "log": GIT_NAME_LISTING_FLAGS,
    "show": GIT_NAME_LISTING_FLAGS,
    "whatchanged": GIT_NAME_LISTING_FLAGS,
    "rev-parse": frozenset({
        "--show-toplevel", "--git-dir", "--git-common-dir", "--absolute-git-dir",
        "--show-prefix", "--show-cdup", "--show-superproject-working-tree",
    }),
}
# check #33: options that take the next word as their value, so it is not the subcommand.
GIT_OPTIONS_WITH_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})


@dataclass(frozen=True)
class SubprocessCall:
    """One `subprocess` call that decodes with the system code page."""
    line: int
    function: str            # run, check_output, Popen, call, check_call
    git: bool                # the command is git
    subcommand: str | None   # git's subcommand when it can be read from the call
    paths: bool              # git prints file paths
    options: bool = False    # the call unpacks `**options`, which may carry the encoding


def _command_words(node: ast.expr | None) -> list[str | None]:
    """The words of a command as far as the source spells them out.

    A string constant is a word, a variable `$name`, anything else `None`; a list or tuple
    is its elements, a sum of lists the two sides one after the other, a string given to a
    shell its whitespace-separated words, an f-string its constant lead. What the source does
    not spell out — a command passed in a variable — is an empty list.
    """
    if isinstance(node, (ast.List, ast.Tuple)):
        words: list[str | None] = []
        for element in node.elts:
            if isinstance(element, ast.Starred):
                words += _command_words(element.value) or [None]
            elif isinstance(element, ast.Constant) and isinstance(element.value, str):
                words.append(element.value)
            elif isinstance(element, ast.Name):
                words.append("$" + element.id)
            elif isinstance(element, ast.Attribute):
                words.append("$" + element.attr)
            else:
                words.append(None)
        return words
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _command_words(node.left) + _command_words(node.right)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.split()
    if isinstance(node, ast.JoinedStr) and node.values:
        head = node.values[0]
        if isinstance(head, ast.Constant) and isinstance(head.value, str):
            return head.value.split()
    return []


def _git_subcommand(words: list[str | None]) -> str | None:
    """git's subcommand in a command whose first word is git, or `None` when the options or
    a variable stand in the way of reading it."""
    skip = False
    for word in words[1:]:
        if skip:
            skip = False
        elif word is None or word.startswith("$"):
            return None
        elif word in GIT_OPTIONS_WITH_VALUE:
            skip = True
        elif not word.startswith("-"):
            return word
    return None


def subprocess_text_calls(source: bytes, filename: str = "<source>") -> list[SubprocessCall]:
    """Every `subprocess` call in Python source that asks for text and names no encoding.

    Check #33's one reading of a file. Raises `SyntaxError` or `ValueError` when the source
    does not parse, so the caller can say the file was not read instead of reporting it clean.

    A call counts when its function is one of `SUBPROCESS_ENTRY_POINTS`, reached as
    `subprocess.<name>` under any alias of the module or as an imported name, and it passes
    `text=` or `universal_newlines=` as the constant `True` while `encoding=` is missing or
    the constant `None`. Any other value of `encoding=` — a literal, a variable, a call — is
    an explicit choice and passes. A call that also unpacks `**options` is still reported, but
    marked: the encoding may stand in the options, and the person mending it must look first.
    """
    if b"subprocess" not in source or not SUBPROCESS_TEXT_TRUE_RE.search(source):
        return []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # an invalid escape in an old script is not our finding
        tree = ast.parse(source, filename=filename)
    # One walk of the tree: the names the file binds to `subprocess` are known only when it
    # ends, so the calls that pass any keyword are kept and asked about afterwards. Every
    # import counts, one inside a function too — a script that imports `subprocess` late to
    # keep its start fast is no different from one that imports it first.
    modules: set[str] = set()
    functions: dict[str, str] = {}  # `from subprocess import run as r` -> {"r": "run"}
    candidates: list[ast.Call] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if node.keywords:
                candidates.append(node)
        elif isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names if a.name == "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess" and not node.level:
            functions.update({a.asname or a.name: a.name for a in node.names})
    calls: list[SubprocessCall] = []
    for node in candidates:
        func = node.func
        if (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                and func.value.id in modules):
            name = func.attr
        elif isinstance(func, ast.Name) and func.id in functions:
            name = functions[func.id]
        else:
            continue
        if name not in SUBPROCESS_ENTRY_POINTS:
            continue
        keywords = {k.arg: k.value for k in node.keywords}
        asks_for_text = any(isinstance(keywords.get(k), ast.Constant)
                            and keywords[k].value is True
                            for k in SUBPROCESS_TEXT_KEYWORDS)
        encoding = keywords.get("encoding")
        if not asks_for_text or (encoding is not None and not (
                isinstance(encoding, ast.Constant) and encoding.value is None)):
            continue
        words = _command_words(node.args[0] if node.args else keywords.get("args"))
        git = bool(words) and words[0] is not None and (
            words[0].lower() in ("git", "git.exe")
            or (words[0].startswith("$") and bool(GIT_WORD_RE.fullmatch(words[0][1:]))))
        subcommand = _git_subcommand(words) if git else None
        asked = GIT_PATH_WHEN_ASKED.get(subcommand, frozenset())
        paths = subcommand in GIT_PATH_SUBCOMMANDS or any(w in asked for w in words if w)
        calls.append(SubprocessCall(node.lineno, name, git, subcommand, bool(paths),
                                    None in keywords))
    return sorted(calls, key=lambda c: (c.line, c.function))


def subprocess_call_label(call: SubprocessCall) -> str:
    """`run`, `run [git]`, `run [git ls-files: paths, **options]` — a call as a finding names it."""
    notes = []
    if call.git:
        notes.append("git" + (f" {call.subcommand}" if call.subcommand else "")
                     + (": paths" if call.paths else ""))
    if call.options:
        notes.append("**options")
    return f"`{call.function}`" + (f" [{', '.join(notes)}]" if notes else "")


def subprocess_scan_files(cfg: dict) -> list[str]:
    """The repository-relative Python files check #33 reads, sorted.

    The files git can see — tracked, or new and not ignored — minus `exclude`: the working
    tree, as #26 and #27 read it, so a script written a minute ago is already read and a
    dependency git ignores is never.
    """
    excludes = [_glob_re(p) for p in cfg.get("exclude") or [] if _glob_segments(p)]
    return [f for f in _worktree_files()
            if f.endswith(".py") and not _glob_excluded(f, excludes)]


_PENDING_OPEN = "<!-- do-uzgodnienia: przebieg "
_PENDING_OR = "<!-- do-uzgodnienia: albo -->"
_PENDING_END = "<!-- do-uzgodnienia: koniec -->"
_PENDING_HEAD_RE = re.compile(
    r"^<!-- do-uzgodnienia: przebieg (?P<run>\d{8}T\d{6}Z-[a-z0-9]{4})"
    r" \u00b7 wersja 1: (?P<v1>.+?) \u00b7 wersja 2: (?P<v2>.+?) -->\s*$")


def check_pending_agreement(config: dict, scope_abs: str | None,
                            findings: list[Finding]) -> None:
    """#36 a block "do uzgodnienia": two versions of one passage kept side by side.

    When two people change the same passage differently, the exchange of changes keeps
    both versions in the file (`tools/sync-episode/episode.py` writes the block) instead
    of stopping. That is the intended, non-blocking result, so the finding is a WARN and
    never an ERROR — `episode.py check` treats an ERROR in a settled file as a reason not
    to land. The WARN is there so a block does not rot unnoticed.

    An opening is a line that, stripped of leading whitespace, STARTS with the marker: the
    format quoted inline, in backticks or in prose, is documentation and is not reported.
    An opening with no `albo` and `koniec` markers before the next opening or the end of
    the file is reported as unclosed. Only `.md` files under the trees the linter scans.
    """
    seen: set[str] = set()
    for base in verified_bases(config):
        abs_base = os.path.join(REPO_ROOT, base)
        if not os.path.isdir(abs_base):
            continue
        for path in iter_files(abs_base):
            if not path.endswith(".md"):
                continue
            p = os.path.abspath(path)
            if p in seen:
                continue
            seen.add(p)
            if scope_abs is not None and not _under(p, scope_abs):
                continue
            text = read_text(p)
            if "do-uzgodnienia" not in text:
                continue
            lines = text.splitlines()
            opens = [i for i, ln in enumerate(lines) if ln.lstrip().startswith(_PENDING_OPEN)]
            relpath = rel(p)
            for n, i in enumerate(opens):
                stop = opens[n + 1] if n + 1 < len(opens) else len(lines)
                body = [ln.strip() for ln in lines[i + 1:stop]]
                if _PENDING_OR not in body or _PENDING_END not in body:
                    findings.append(Finding(
                        "WARN", "pending-agreement", relpath,
                        f"linia {i + 1}: block do uzgodnienia bez zamkni\u0119cia — brakuje "
                        "znacznika `albo` lub `koniec`; uzupe\u0142nij go albo zast\u0105p "
                        "ca\u0142y blok wybran\u0105 tre\u015bci\u0105"))
                    continue
                m = _PENDING_HEAD_RE.match(lines[i].strip())
                if m:
                    detail = (f"(przebieg {m['run']}): wersja 1 \u2014 {m['v1']}, "
                              f"wersja 2 \u2014 {m['v2']}")
                else:
                    detail = "(nag\u0142\u00f3wek bloku nie daje si\u0119 odczyta\u0107)"
                findings.append(Finding(
                    "WARN", "pending-agreement", relpath,
                    f"linia {i + 1}: dwie wersje czekaj\u0105 na uzgodnienie {detail}; "
                    "wybran\u0105 tre\u015bci\u0105 zast\u0105p ca\u0142y blok"))


def check_subprocess_encoding(config: dict, scope_abs: str | None,
                              findings: list[Finding]) -> None:
    """#33 a `subprocess` call that decodes the child's output with the system code page.

    `text=True` alone reads the child's output with the code page of the system, which on a
    Polish Windows is cp1250, while git writes the name of every file in UTF-8: a path with a
    Polish letter comes back mangled, and the file it names "does not exist". It went wrong
    twice in two tools before this check existed, and `tools/py` hid it in the
    tests by starting Python in UTF-8 mode — the mistake shows only when somebody runs the
    tool with another Python. The answer is `encoding="utf-8"` next to `text=True`
    (`tools/README.md` -> *Character encoding on Windows*); this check finds the calls that
    still lack it, so the next one is seen the day it is written and not the day it fails.

    A WARN, not an ERROR, because the first run found hundreds of old calls: an ERROR would
    light the heartbeat's error signal for work that is queued in batches, not broken today.
    One finding per file, naming each call with its line, and — for a git call — its
    subcommand, with `paths` where git prints file paths: those are the calls that break
    first. A file that does not parse is reported as such, because a file not read looks
    exactly like a clean one.

    The check reads an AST, not the running program, so it does not see a `text=` held in a
    variable, a positional `universal_newlines`, `from subprocess import *`, a call through
    a wrapper that adds `text=True` itself, or `Popen(...).stdout` wrapped later in a text
    reader; and it cannot tell whether `**options` carries the encoding, so such a call is
    reported with a mark. Which files are read is configuration: `subprocess_encoding.exclude` prunes paths —
    vendored dependencies, material put down. Left unconfigured, the check is skipped in
    silence, so a config predating it still runs.
    """
    cfg = config.get("subprocess_encoding")
    if cfg is None:
        return
    for relpath in subprocess_scan_files(cfg):
        abspath = os.path.join(REPO_ROOT, *relpath.split("/"))
        if scope_abs is not None and not _under(os.path.abspath(abspath), scope_abs):
            continue
        try:
            with open(abspath, "rb") as fh:
                calls = subprocess_text_calls(fh.read(), relpath)
        except (SyntaxError, ValueError) as exc:
            findings.append(Finding(
                "WARN", "subprocess-encoding", relpath,
                f"not read — it does not parse ({type(exc).__name__}: {exc})"))
            continue
        except OSError:
            continue
        if not calls:
            continue
        named = ", ".join(f"line {c.line} {subprocess_call_label(c)}"
                          for c in calls[:SUBPROCESS_CALLS_PER_FINDING])
        rest = calls[SUBPROCESS_CALLS_PER_FINDING:]
        if rest:
            named += f" (+{len(rest)} more at lines {', '.join(str(c.line) for c in rest)})"
        findings.append(Finding(
            "WARN", "subprocess-encoding", relpath,
            f"{named} — text mode without encoding= decodes with the system code page, "
            'not UTF-8: add encoding="utf-8"'))


def check_names(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#3 date-prefix convention in communication/ and archive/."""
    date_dirs = set(cfg["date_prefix_dirs"])
    exceptions = cfg["name_exceptions"]
    for abspath in iter_files(entity):
        parts = rel_within(abspath, entity).split("/")
        if not any(part in date_dirs for part in parts[:-1]):
            continue
        basename = parts[-1]
        if basename.startswith(".") or name_exempt(basename, exceptions):
            continue
        if not DATE_PREFIX_RE.match(basename):
            findings.append(Finding("WARN", "naming", rel(abspath),
                                    "missing YYYY-MM-DD date prefix"))


def check_loopback_task_url(directory: str, tcfg: dict, findings: list[Finding]) -> None:
    """#18 a task referred to in a file by a local view's address instead of its id.

    Not every loopback URL: a note documenting how to start a local tool is supposed to
    carry one, the same way this repository's own instructions do. What this check is
    after is the narrow case the task rules forbid - an address that resolves an
    identifier, pasted out of a session into a file.

    That one is the worst kind of dead reference. On the machine that wrote it the link
    works, so nothing signals a problem; on another station the port is held by
    something else or by nothing, and a view serving a different checkout would answer
    with a different task under the same number. The identifier means the same thing
    everywhere, which is exactly why it, and not an address, is what a file records.

    Neither host nor port is pinned: the reason has nothing to do with which tool
    listens where, and a port number here would be a second copy of a value that lives
    in the tool. What identifies the reference is the identifier in the path.
    """
    prefix = str(tcfg.get("id_prefix", "")).strip()
    # Either shape of an identifier — task_header.py holds them; without it, the old one.
    th = task_header_module([])  # loaded once per run; a failure to load is reported by #10
    if th is not None and hasattr(th, "id_pattern"):
        shape = th.id_pattern(prefix or None)
    elif prefix:
        shape = rf"{re.escape(prefix)}-\d+"
    else:
        return
    pattern = re.compile(LOOPBACK_HOST + rf"/{shape}", re.IGNORECASE)
    for abspath in iter_files(directory):
        if not abspath.endswith(".md"):
            continue
        try:
            content = read_text(abspath)
        except OSError:
            continue
        for number, line in enumerate(content.splitlines(), 1):
            found = pattern.search(line)
            if found:
                findings.append(Finding(
                    "WARN", "loopback-task-url", rel(abspath),
                    f"line {number}: `{found.group(0)}` refers to a task by a local "
                    "address — a file records the identifier, which means the same "
                    "thing on every station"))


# check #19 takes its definition of a dead link — and of which ones are provably
# repairable — from tools/tasks/relink.py, the tool that repairs what this check reports.
# One definition read by both, instead of two that drift. Loaded by path: the two tools
# sit in sibling directories of the template, not in a package.
RELINK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                           "tasks", "relink.py")
# check #20 asks context-graph, for the same reason #19 asks relink: the exemption rule
# has to be the one the `orphans` command applies, file for file, or the two answers
# diverge and neither can be trusted. Loaded by path, same sibling arrangement.
GRAPH_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                          "context-graph", "graph.py")
# check #20: how many orphans are listed one by one before the rest become a count.
ORPHAN_FINDINGS_LISTED = 20
# check #19: per-file cap, for the same reason as ROW_LENGTH_FINDINGS_PER_FILE.
DEAD_LINK_FINDINGS_PER_FILE = 5
# check #27: the same cap, the same reason.
DEAD_CODE_FINDINGS_PER_FILE = 5
RELINK_REASONS = {
    "archived": "the task was archived",
    "unarchived": "the task left the archive",
    "moved": "this file moved one directory down, into the archive",
    "renamed": "a move staged in the index (`git mv`) moved this file or its target",
}


def check_dead_links(scope_abs: str | None, findings: list[Finding]) -> None:
    """#19 a link whose target does not exist.

    The usual cause is a move, and the commonest move is archiving a task: every link to
    it dies at once, and so does every relative link inside it. Those are reported with
    the repair already worked out, because `relink.py --apply` can prove it — the rest
    carry a lead and wait for a decision, since which file an author meant is judgement.

    An ERROR in files read by default. It was a WARN while the repository still carried a
    backlog of them, because an ERROR announced over an existing debt makes the linter
    permanently red and hands /sa-close-session scopes the session never touched — which is
    the one property this linter exists to have. The backlog is paid, so the level now
    matches the damage: a dead link is an instruction to open something that is not there.

    Closed history nobody reads by default (archived tasks, aged-out status rows) is not
    checked: a link in material put down describes the day it was put down, so repairing
    it would falsify the record. What is still reported there — as a WARN — is the subset
    relink repairs by itself, which changes no content.
    """
    relink = _load_module("context_lint_relink", RELINK_PATH)
    if relink is None:
        findings.append(Finding("WARN", "dead-link", rel(os.path.abspath(RELINK_PATH)),
                                "relink.py could not be loaded — check #19 skipped"))
        return
    tool = rel(os.path.abspath(RELINK_PATH))
    per_file: dict[str, int] = {}
    for link in relink.scan(REPO_ROOT, [rel(scope_abs)] if scope_abs else None):
        unread = relink.unread_by_default(link.path)
        if link.kind == "dead" and unread:
            continue
        count = per_file[link.path] = per_file.get(link.path, 0) + 1
        if count > DEAD_LINK_FINDINGS_PER_FILE:
            continue
        if link.kind == "dead":
            message = f"line {link.line}: `{link.target}` leads nowhere — {link.hint}"
        else:
            message = (f"line {link.line}: `{link.target}` — {RELINK_REASONS[link.kind]}; "
                       f"`tools/py {tool} --apply` repoints it to `{link.fix}`")
        # Read by default -> ERROR. In closed history the only thing reported is what the
        # tool repairs on its own, and a repair nobody has run yet is not a fault.
        findings.append(Finding("WARN" if unread else "ERROR", "dead-link",
                                link.path, message))
    for path, count in per_file.items():
        if count > DEAD_LINK_FINDINGS_PER_FILE:
            findings.append(Finding(
                "WARN" if relink.unread_by_default(path) else "ERROR", "dead-link", path,
                f"... and {count - DEAD_LINK_FINDINGS_PER_FILE} more dead link(s) "
                f"in this file — `tools/py {tool} {path}` lists them all"))


def check_orphans(config: dict, config_path: str, scope_abs: str | None,
                  findings: list[Finding]) -> dict | None:
    """#20 a file no other file links to. Returns the graph it built, for #27.

    A WARN, not an ERROR, and the difference is the damage. A dead link is an instruction
    to open something that is not there. An orphan is merely unreachable — often
    legitimately, and often only for now: a file written this morning that its index will
    name this afternoon is an orphan in between.

    The exemption rule is not implemented here. It is whatever `context-graph orphans`
    applies, because the two numbers have to agree file for file — the moment they can
    differ, the question "how many orphans do we have" has two answers.

    A check that cannot run is an ERROR, even though what it reports is a WARN. The two
    levels answer different questions: an orphan is a fact about the knowledge base and a
    mild one, while a missing `graph.py` or an unreadable graph config is a fact about
    the verifier — and a verifier that quietly did not run, reported as a WARN, exits 0
    and looks exactly like a base with nothing wrong in it. The one thing a linter may
    never do is report health it did not measure.

    #27 reads the same graph, so the build happens once and the failure is named once, for
    both checks: a second build would cost the linter the graph's whole walk again.
    """
    cfg = config.get("link_graph") or {}
    config_rel = cfg.get("config")
    if not config_rel:
        return None                 # not configured: this repo does not run the check
    graph = _load_module("context_lint_graph", GRAPH_PATH)
    if graph is None:
        findings.append(Finding("ERROR", "orphan", rel(os.path.abspath(GRAPH_PATH)),
                                "graph.py could not be loaded — checks #20 and #27 "
                                "could not run"))
        return None
    try:
        graph_config = graph.load_config(os.path.join(REPO_ROOT, config_rel))
    except Exception as exc:        # ConfigError, and whatever else the loader raises
        graph_config = None
        reason = f"{exc}"
    else:
        reason = "no such file"
    if graph_config is None:
        findings.append(Finding("ERROR", "orphan", config_rel,
                                f"graph config not readable ({reason}) — "
                                "checks #20 and #27 could not run"))
        return None
    # The graph borrows the scope roots and the exemption rule from a linter config,
    # and it has to be the one THIS invocation was given. Its own config names a path,
    # which is right when nobody passes --config and wrong the moment somebody does:
    # check #20 would then answer from a different scan_roots and a different
    # self_index_marker than every other check in the same run.
    graph_config["lint_config"] = rel(os.path.abspath(config_path))
    # persist=False: the linter states facts about files and writes nothing, not even a
    # cache it would be entitled to write.
    # Any exception, for the same reason the loader catches any: a build that raises —
    # a config shaped wrongly enough to survive parsing, a git call that fails, a file
    # that vanishes mid-walk — must end as this check's own ERROR, not as a traceback
    # that takes every other check down with it and prints no finding at all.
    try:
        state = graph.build(graph_config, REPO_ROOT, persist=False)
    except Exception as exc:
        state, failure = None, f"{exc.__class__.__name__}: {exc}"
    else:
        failure = "it returned nothing"
    if state is None:
        findings.append(Finding("ERROR", "orphan", config_rel,
                                f"graph could not be built ({failure}) — "
                                "checks #20 and #27 could not run"))
        return None
    listed = cfg.get("orphan_findings_listed", ORPHAN_FINDINGS_LISTED)
    scope_rel = rel(scope_abs) if scope_abs else None
    # `lint.py .` is the whole repository, spelled as a path. `rel()` renders it `.`, and
    # a prefix test against `.` matches nothing at all: the check then reported zero
    # orphans and exited 0, which reads exactly like a clean base. relink — which #19 asks
    # the same question — treats `""` and `"."` as no scope for this reason; so does this.
    if scope_rel in ("", "."):
        scope_rel = None
    paths = [p for p in state["orphans"]
             if scope_rel is None or p == scope_rel or p.startswith(scope_rel + "/")]
    for path in paths[:listed]:
        findings.append(Finding("WARN", "orphan", path,
                                "no file links here — name it in an index, or let the "
                                "self-indexing subtree rule cover it"))
    if len(paths) > listed:
        # Derived, never written out: inside the published template this file sits one
        # directory level higher, so a literal `template/tools/...` names a path that
        # does not exist there — and the hint is printed precisely to be pasted.
        tool = rel(os.path.abspath(GRAPH_PATH))
        findings.append(Finding(
            "WARN", "orphan", config_rel,
            f"... and {len(paths) - listed} more file(s) nothing links to — "
            f"`tools/py {tool} orphans --config {config_rel}` lists them all"))
    return state


def check_dead_code_paths(state: dict | None, scope_abs: str | None,
                          findings: list[Finding]) -> None:
    """#27 a path into the knowledge base, written in a script, that does not exist.

    An ERROR, and a stronger one than #19 in what it protects: a dead link misleads the
    reader who follows it, a dead path in code stops the tool the next time it runs — and
    until the graph read these paths back, nothing said so before that run. What counts as
    a path, where it resolves and which ones git excuses are the graph's definitions
    (`context-graph/code_paths.py` and `resolve_code`), read here rather than restated, so
    `stats` and this check print one number.

    A finding is in scope when either end is: the script that names the path, or the path
    it names. The second half is the case the check exists for — a session that moved a
    file out of its entity lints that entity, and the script that now breaks lives in
    `tools/`, outside it.

    Nothing to do when #20 did not build the graph: either the repository does not run
    these checks, or #20 already reported, as an ERROR naming both, that they could not.
    """
    if state is None:
        return
    scope_rel = rel(scope_abs) if scope_abs else None
    if scope_rel in ("", "."):
        scope_rel = None

    def inside(path: str) -> bool:
        return scope_rel is None or path == scope_rel or path.startswith(scope_rel + "/")

    per_file: dict[str, int] = {}
    # The paths past the cap, named in the summary line: a run over the whole repository counts every dead path of a
    # script against the cap, so the one a scoped run would have listed may sit past it — and a reader filtering the
    # lines by a path it changed must still find it (third review of 6.12.2026).
    unlisted: dict[str, list[str]] = {}
    for item in state.get("dead_code", []):
        if not (inside(item["path"]) or inside(item["target"])):
            continue
        count = per_file[item["path"]] = per_file.get(item["path"], 0) + 1
        if count > DEAD_CODE_FINDINGS_PER_FILE:
            unlisted.setdefault(item["path"], []).append(f"`{item['target']}`")
            continue
        findings.append(Finding(
            "ERROR", "dead-code-path", item["path"],
            f"line {item['line']}: `{item['target']}` does not exist — the script stops "
            "where it opens it. Repoint it; if the script writes it, let .gitignore cover "
            "it; if the text names no file at all, mark the line `context-graph: ignore`"))
    for path, count in per_file.items():
        if count > DEAD_CODE_FINDINGS_PER_FILE:
            tool = rel(os.path.abspath(GRAPH_PATH))
            findings.append(Finding(
                "ERROR", "dead-code-path", path,
                f"... and {count - DEAD_CODE_FINDINGS_PER_FILE} more dead path(s) in this "
                f"file ({', '.join(unlisted[path])}) — `tools/py {tool} links {path}` lists them "
                "with their lines"))


def check_comm_in_deliverables(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#6 sent-message files sitting in deliverables/."""
    patterns = cfg["communication_patterns"]
    exceptions = set(cfg["deliverables_comm_exceptions"])
    for abspath in iter_files(entity):
        parts = rel_within(abspath, entity).split("/")
        if "deliverables" not in parts[:-1]:
            continue
        basename = parts[-1]
        if basename in exceptions:
            continue
        if any(pat in basename for pat in patterns):
            findings.append(Finding("ERROR", "comm-place", rel(abspath),
                                    "a message in deliverables/ — one exchanged with a party outside the "
                                    "organisation goes to communication/"))


def generated_regions(cfg: dict | None) -> tuple[str, ...]:
    """The marker names `generated_regions` configures, `AUTO` when the key is absent.

    The default is the task section alone, so a config written before the key existed
    reads its boards exactly as it did. A repository that projects more into its boards —
    live blocks from an events ledger, say — names those regions too.
    """
    regions = (cfg or {}).get("generated_regions")
    if regions is None:
        return DEFAULT_GENERATED_REGIONS
    if isinstance(regions, str):
        return (regions,)
    return tuple(str(r) for r in regions)


def manual_lines(text: str, regions: tuple[str, ...] | list[str] | None = None) -> list[str]:
    """Lines outside the generated regions — the hand-written part of a file.

    A region is the lines from `<!-- NAME:START -->` to `<!-- NAME:END -->`, markers
    included, for every NAME in `regions` (default: the task section, `AUTO`). What a
    generator writes is not the author's to shorten, so neither the size threshold (#8),
    the closed-row checks (#16, #17) nor the manual-task check (#13) may look at it.

    A start marker inside an open region is part of that region, and only the open
    region's own end marker closes it — two kinds of region never nest in practice, and
    reading one inside the other must not end the outer one early. A marker line is never
    counted, open or not.
    """
    names = tuple(regions) if regions is not None else DEFAULT_GENERATED_REGIONS
    markers = [(f"<!-- {n}:START -->", f"<!-- {n}:END -->") for n in names]
    ends = [end for _, end in markers]
    out: list[str] = []
    open_end: str | None = None  # the end marker of the region we are inside, if any
    for line in text.splitlines():
        opened = next((end for begin, end in markers if begin in line), None)
        if opened is not None:
            if open_end is None:
                open_end = opened
            continue
        if any(end in line for end in ends):
            if open_end is not None and open_end in line:
                open_end = None
            continue
        if open_end is None:
            out.append(line)
    return out


def check_status_size(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#8 status.md length threshold, counted without the generated regions."""
    limit = cfg["thresholds"]["status_max_lines"]
    regions = generated_regions(cfg)
    for dirpath, dirnames, filenames in walk_entity(entity):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        if "status.md" in filenames:
            p = os.path.join(dirpath, "status.md")
            n = len(manual_lines(read_text(p), regions))
            if n > limit:
                findings.append(Finding("WARN", "status-size", rel(p),
                                        f"status.md has {n} hand-written lines (>{limit}) — condense or archive"))


BOARD_ROWS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                               "tasks", "board_rows.py")
_board_rows = None
_board_rows_tried = False


def board_rows_module():
    """board_rows.py as a module, loaded once per process; None when it will not load."""
    global _board_rows, _board_rows_tried
    if not _board_rows_tried:
        _board_rows_tried = True
        _board_rows = _load_module("context_lint_board_rows", BOARD_ROWS_PATH)
    return _board_rows


def status_columns(cfg: dict) -> dict | None:
    """The task contract's `status_columns` (D6) — the cells of a board's row — or None."""
    columns = (cfg.get("task_registry") or {}).get("status_columns")
    return columns if isinstance(columns, dict) and isinstance(columns.get("state"), int) else None


def is_closed_row(stripped: str, columns: dict | None) -> bool:
    """Whether a stripped table line is a closed (🟢) row — what #16 counts, #17 measures and the
    commit hook's length check (`staged_length.py`) reads. Under the contract's `status_columns`
    the one rule of board_rows (`green_row`): the mark 🟢 in the state cell, the rule the close pass
    and `close.py pending` read too. Without the key as always: cell 0 equal to 🟢. A board_rows that
    will not load leaves the state cell read here, the same rule, unescaped pipes only."""
    if not stripped.startswith("|"):
        return False
    if columns:
        module = board_rows_module()
        if module is not None:
            return module.green_row(stripped, columns) is not None
        row = [c.strip() for c in stripped.strip("|").split("|")]
        return columns["state"] < len(row) and CLOSED_ICON in row[columns["state"]]
    return stripped.strip("|").split("|", 1)[0].strip() == CLOSED_ICON


def check_status_closed_rows(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#16 closed (🟢) rows piling up in status.md instead of ageing into the archive.

    The size threshold (#8) is a backstop and reacts late: one row that grew into a
    paragraph trips it, while forty short closures do not. The agent reads status.md in
    full every time, so the row count is the thing worth bounding.

    `.get` with a default on purpose — a config written before this check existed must
    keep working rather than crash the whole run on a missing key.
    """
    limit = cfg["thresholds"].get("status_closed_rows_kept", 10)
    regions = generated_regions(cfg)
    columns = status_columns(cfg)
    for dirpath, dirnames, filenames in walk_entity(entity):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        if "status.md" not in filenames:
            continue
        p = os.path.join(dirpath, "status.md")
        n = 0
        for line in manual_lines(read_text(p), regions):
            if is_closed_row(line.strip(), columns):
                n += 1
        if n > limit:
            findings.append(Finding("WARN", "status-closed-rows", rel(p),
                                    f"{n} closed rows in status.md (>{limit}) — run "
                                    "/sa-close-session to age them into status_archive.md"))


TEXT_LENGTH_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "text_length.py")
_text_length = None
_text_length_tried = False


def text_length_module():
    """text_length.py as a module, loaded once per process; None when it will not load —
    check_text_length then says so, once, as an ERROR."""
    global _text_length, _text_length_tried
    if not _text_length_tried:
        _text_length_tried = True
        _text_length = _load_module("context_lint_text_length", TEXT_LENGTH_PATH)
    return _text_length


def text_length_context(config: dict):
    """The length standard of this run: its settings and baseline, or None where the
    config does not set it up (`text_length:`) or it does not load — the latter is reported by
    check_text_length."""
    path = config.get("text_length")
    module = text_length_module() if path else None
    if module is None:
        return None
    return module.context(REPO_ROOT, os.path.join(REPO_ROOT, path))


def check_text_length(config: dict, scope_abs: str | None, findings: list[Finding]) -> None:
    """#34 a title of a task or a decision, or the description of a file, over the length
    standard — the numbers and what an overrun costs are in `text_length:`
    (text_length.yaml), the closed rows of a board are #17's.

    A text new or changed since the baseline commit is reported one by one; the old ones, under
    the variant that does not block them, grouped per entity — they are many, and none is anybody's
    to fix first. `tools/py tools/context-lint/text_length.py list` prints every one."""
    path = config.get("text_length")
    if not path:
        return
    module = text_length_module()
    if module is None:
        findings.append(Finding("ERROR", "text-length", rel(TEXT_LENGTH_PATH),
                                "text_length.py could not be loaded — the length standard is not checked in this run"))
        return
    settings_path = os.path.join(REPO_ROOT, path)
    try:
        settings = module.load_settings(settings_path)
    except module.SettingsError as exc:
        findings.append(Finding("ERROR", "text-length", path, str(exc)))
        return
    ctx = module.context(REPO_ROOT, settings_path)
    in_scope = lambda p: scope_abs is None or _within(os.path.join(REPO_ROOT, p), scope_abs)  # noqa: E731
    try:
        texts = module.collect(REPO_ROOT, settings)
    except Exception as exc:  # noqa: BLE001 — a check that cannot read its texts must not read as a clean run
        findings.append(Finding("ERROR", "text-length", path, f"the texts could not be collected: {exc}"))
        return
    findings += module.lint_findings(ctx, texts, Finding, in_scope)


def check_status_row_length(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#17 a closed (🟢) row that grew from a headline into a paragraph.

    #16 bounds how MANY closed rows a board keeps; the context they cost is a function
    of how LONG each one is, and a single row can outweigh a dozen short ones. The core
    already says a closed row is a headline with a link into `data/` — nothing enforced
    it until this check.

    Only `status.md`: `status_archive.md` is history nobody loads by default, so a long
    row there costs nothing and condensing it would destroy the detail on purpose kept.

    `.get` with a default, same reason as #16 — a config written before this check
    existed keeps working instead of crashing the whole run on a missing key.
    """
    # The length standard owns the limit and the level where the config sets it up: a row
    # new or changed since its baseline is an ERROR under variant a, an old one a WARN.
    standard = text_length_context(cfg)
    limit = (standard.settings.limit("status_closed_row") if standard
             else cfg["thresholds"].get("status_row_max_chars", 1000))
    regions = generated_regions(cfg)
    columns = status_columns(cfg)
    for dirpath, dirnames, filenames in walk_entity(entity):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        if "status.md" not in filenames:
            continue
        p = os.path.join(dirpath, "status.md")
        oversized: list[tuple[int, str]] = []
        for line in manual_lines(read_text(p), regions):
            stripped = line.strip()
            if not is_closed_row(stripped, columns):
                continue
            if len(stripped) > limit:
                level = standard.row_level(rel(p), stripped) if standard else "WARN"
                oversized.append((len(stripped), level))
        oversized.sort(key=lambda item: item[1] != "ERROR")   # the ones that block first
        # One finding per row — the fix is per row. But a board where every closure grew
        # into a paragraph would bury every other check under its own findings, so past
        # the cap the tail is stated once instead of line by line.
        for n, level in oversized[:ROW_LENGTH_FINDINGS_PER_FILE]:
            findings.append(Finding(level, "status-row-length", rel(p),
                                    f"closed row is {n} characters (>{limit}) — condense it to a "
                                    "headline plus a link into data/, or move the detail there"))
        if len(oversized) > ROW_LENGTH_FINDINGS_PER_FILE:
            tail = oversized[ROW_LENGTH_FINDINGS_PER_FILE:]
            level = "ERROR" if any(l == "ERROR" for _, l in tail) else "WARN"
            findings.append(Finding(level, "status-row-length", rel(p),
                                    f"(+{len(tail)} more closed rows over {limit} characters in this file)"))


def check_manual_tasks(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#13 hand-written ⚪/🟡 row outside the generated regions (`generated_regions`)."""
    regions = generated_regions(cfg)
    for dirpath, dirnames, filenames in walk_entity(entity):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        if "status.md" not in filenames:
            continue
        p = os.path.join(dirpath, "status.md")
        for line in manual_lines(read_text(p), regions):
            stripped = line.lstrip()
            # Only table rows count: the legend names both icons in prose on purpose.
            if not stripped.startswith("|"):
                continue
            if any(icon in stripped for icon in TASK_ICONS):
                findings.append(Finding("ERROR", "manual-task", rel(p),
                                        f"hand-written task row outside the AUTO section — create a file in tasks/: {stripped[:70]}"))


# How a task header is read and what makes it valid is answered by
# template/tools/tasks/task_header.py — the module the registry generator reads too, so
# checks #10, #11 and #14 flag exactly what keeps a task out of the index, in the same
# words. It used to be a second copy written here, and the copies drifted without a sound:
# the generator checked no date against the calendar, this file only `due`.
TASK_HEADER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                                "tasks", "task_header.py")
_task_header = None
_task_header_tried = False


def task_header_module(findings: list[Finding]):
    """task_header.py as a module, loaded once per process; None when it will not load.

    A module that will not load is one ERROR finding in the run, not silence: without it no
    task header is checked, and a clean result would read exactly like a clean registry.
    """
    global _task_header, _task_header_tried
    if not _task_header_tried:
        _task_header_tried = True
        _task_header = _load_module("context_lint_task_header", TASK_HEADER_PATH)
    if _task_header is None:
        missing = Finding("ERROR", "task-header", rel(TASK_HEADER_PATH),
                          "task_header.py could not be loaded — task headers and identifiers "
                          "are not checked in this run")
        if missing not in findings:
            findings.append(missing)
    return _task_header


def contract_finding(path: str, message: str, findings: list[Finding]) -> None:
    """The one ERROR `task-contract` of a run: the task contract cannot be used — a key in a
    shape the tools do not know, or a field validator that will not load or failed."""
    if not any(f.check == "task-contract" for f in findings):
        findings.append(Finding("ERROR", "task-contract", str(path).replace("\\", "/"), message))


def validate_task_file(abspath: str, tcfg: dict, today: _dt.date, findings: list[Finding]) -> None:
    """#10 task header validity, #11 inverted window, #12 overdue task."""
    th = task_header_module(findings)
    if th is None:
        return
    data = th.read_file(abspath)
    if isinstance(data, str):
        findings.append(Finding("ERROR", "task-header", rel(abspath), data))
        return
    try:
        found = th.problems(data, tcfg)
    except th.ContractError as exc:
        # A field validator that failed on this header: the contract is broken, not the task,
        # and the run says it once however many tasks it stops on.
        contract_finding(tcfg.get("schema") or "task_registry.schema", str(exc), findings)
        return
    for kind, message in found:
        check = "task-window" if kind == th.WINDOW else "task-header"
        findings.append(Finding("ERROR", check, rel(abspath), message))
    due = th.as_date(data.get("due"))
    if due is not None and data.get("status") != "done" and due < today:
        findings.append(Finding("WARN", "task-overdue", rel(abspath),
                                f"due {data['due']} has passed, state `{data.get('status')}`"))


def iter_task_files(tasks_dir: str, tcfg: dict, findings: list[Finding]):
    """Task files in a tasks/ directory: no archive, no generated files."""
    th = task_header_module(findings)
    if th is None or not os.path.isdir(tasks_dir):
        return
    for fn in sorted(os.listdir(tasks_dir)):
        p = os.path.join(tasks_dir, fn)
        if os.path.isfile(p) and th.is_task_file(fn):
            yield p


def all_task_dirs(tcfg: dict) -> list[str]:
    """Every directory a task may live in: the registry plus one per entity, in either
    layout — the list comes from layout.py, the same one the generator indexes."""
    dirs = [os.path.join(REPO_ROOT, tcfg["registry_path"])]
    if LAYOUT is not None:
        dirs += [str(d) for d in LAYOUT.task_dirs(tcfg["entity_dir_name"])]
    else:
        for root in tcfg.get("entity_roots") or []:
            base = os.path.join(REPO_ROOT, root)
            if not os.path.isdir(base):
                continue
            for name in sorted(os.listdir(base)):
                dirs.append(os.path.join(base, name, tcfg["entity_dir_name"]))
    return [d for d in dirs if os.path.isdir(d)]


def collect_ids(tcfg: dict, findings: list[Finding]) -> dict[str, list[str]]:
    """id → [path] across the whole repository, `_archive/` included.

    The archive is scanned here and nowhere else on purpose: archiving does not return
    a number to the pool, so a new task reusing an archived id is a real collision. An
    identifier that has left the repository must keep pointing at one thing forever.
    """
    out: dict[str, list[str]] = {}
    th = task_header_module(findings)
    if th is None:
        return out
    for tasks_dir in all_task_dirs(tcfg):
        paths = list(iter_task_files(tasks_dir, tcfg, findings))
        archive = os.path.join(tasks_dir, tcfg.get("archive_dir") or "_archive")
        paths += list(iter_task_files(archive, tcfg, findings))
        for p in paths:
            # Off the id line, as the generator reads it: a header that does not parse
            # still holds a number that is spoken for.
            text, _ = th.read_text(p)
            task_id = th.header_id(text) if text is not None else None
            if task_id:
                out.setdefault(task_id, []).append(p)
    return out


def check_id_uniqueness(ids: dict[str, list[str]], findings: list[Finding]) -> None:
    """#14 the same id claimed by more than one file."""
    for task_id, entries in sorted(ids.items()):
        if len(entries) > 1:
            for p in entries:
                others = ", ".join(rel(q) for q in entries if q != p)
                findings.append(Finding("ERROR", "task-id", rel(p),
                                        f"id `{task_id}` is also used by: {others}"))


# The scheme a task identifier is handed out in, and what it needs to hand one out, are answered by
# tools/tasks/id_alloc.py — the same answer the onboarding probe `org-id-prefix` gets.
ID_ALLOC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "tasks", "id_alloc.py")


def check_id_prefix(tcfg: dict, findings: list[Finding]) -> None:
    """#15 the repository cannot hand out its own identifiers: under `id_scheme: sequential` the
    template's own prefix left in place; under `entity-random` a company with no `prefix`.

    Gated on the example entity: while it is still there, nobody has run the setup
    command, and a fresh clone of the template must not greet its first user with an
    error about a value the template itself shipped.
    """
    example = tcfg.get("template_example_entity")
    if example and os.path.isdir(os.path.join(REPO_ROOT, example)):
        return
    if tcfg.get("id_scheme") not in (None, "", "sequential"):
        alloc = _load_module("context_lint_id_alloc", ID_ALLOC_PATH)
        if alloc is None:
            findings.append(Finding("ERROR", "task-id", rel(ID_ALLOC_PATH),
                                    "id_alloc.py could not be loaded — whether new task identifiers "
                                    "can be handed out is not checked in this run"))
            return
        gap = alloc.setup_gap(REPO_ROOT, tcfg, LAYOUT)
        if gap:
            findings.append(Finding("ERROR", "task-id", tcfg.get("schema") or "task_registry.schema", gap))
        return
    if str(tcfg.get("id_prefix")) == PLACEHOLDER_ID_PREFIX:
        findings.append(Finding("ERROR", "task-id", tcfg.get("schema") or "task_registry.schema",
                                f"`id_prefix` is still the template default `{PLACEHOLDER_ID_PREFIX}` — "
                                "run the setup command's prefix step; identifiers stop telling "
                                "repositories apart while every one of them ships the same one"))


def check_entity_tasks(entity: str, cfg: dict, today: _dt.date, findings: list[Finding]) -> None:
    """#10, #11, #12 for tasks owned by an entity."""
    tcfg = cfg.get("task_registry")
    if not tcfg:
        return
    for p in iter_task_files(os.path.join(entity, tcfg["entity_dir_name"]), tcfg, findings):
        validate_task_file(p, tcfg, today, findings)


def check_task_registry(cfg: dict, today: _dt.date, findings: list[Finding]) -> None:
    """#10, #11, #12 for the registry's tasks with no entity, #14 id uniqueness, #15
    placeholder prefix.
    Runs once per run."""
    tcfg = cfg.get("task_registry")
    if not tcfg:
        return
    check_id_prefix(tcfg, findings)
    check_id_uniqueness(collect_ids(tcfg, findings), findings)

    base = os.path.join(REPO_ROOT, tcfg["registry_path"])
    if not os.path.isdir(base):
        return
    for p in iter_task_files(base, tcfg, findings):
        validate_task_file(p, tcfg, today, findings)


def check_freshness(entity: str, cfg: dict, today: _dt.date, findings: list[Finding]) -> None:
    """#4 updated marker older than freshness_days."""
    limit = cfg["thresholds"]["freshness_days"]
    tracked = set(cfg["freshness_files"])
    for dirpath, dirnames, filenames in walk_entity(entity):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if fn not in tracked:
                continue
            p = os.path.join(dirpath, fn)
            m = UPDATED_RE.search(read_text(p))
            if not m:
                continue
            try:
                d = _dt.date.fromisoformat(m.group(1))
            except ValueError:
                continue
            age = (today - d).days
            if age > limit:
                findings.append(Finding("WARN", "freshness", rel(p),
                                        f"Last updated {m.group(1)} — {age} days ago (>{limit})"))


def check_inbox(entity: str, findings: list[Finding]) -> None:
    """#5 an `inbox/` directly in the entity folder, empty or not.

    Material enters through one inbox, at the repository root: a person drops a file there
    without knowing the structure, and taking it in decides which entity it belongs to. An
    inbox of an entity's own is a second way in that nothing takes material from, so its
    existence is the finding, not its content — an empty one invites the next file.

    Only `<entity>/inbox/` is reported. An `inbox/` deeper down — `archive/inbox/` holding
    material already taken in — is history put down, not a way in. How many files wait is
    not this check's question: the heartbeat counts the root inbox.
    """
    path = os.path.join(entity, "inbox")
    if os.path.isdir(path):
        findings.append(Finding(
            "WARN", "inbox", rel(path),
            "inbox/ inside an entity — material enters through the one inbox at the "
            "repository root (`inbox/`, taken in by `tools/inbox/`); move what is here with "
            "`tools/py tools/inbox/inbox.py migrate --dry-run` first, then without it"))


def check_extraction(entity: str, cfg: dict, findings: list[Finding]) -> None:
    """#7 communication/ files with extracted:false or no frontmatter."""
    comm = cfg["communication_dir"]
    for abspath in iter_files(entity):
        parts = rel_within(abspath, entity).split("/")
        if comm not in parts[:-1]:
            continue
        basename = parts[-1]
        if basename.startswith(".") or not basename.endswith(".md"):
            continue
        fm = parse_frontmatter(read_text(abspath))
        if fm is None:
            findings.append(Finding("WARN", "extraction", rel(abspath),
                                    "message with no frontmatter (no extracted flag)"))
        elif fm.get("extracted") is not True:
            findings.append(Finding("WARN", "extraction", rel(abspath),
                                    "extracted != true — the decisions in it were never pulled out"))


# --- check #26: rules files within what each tool takes in ----------------------
# A tool that loads a rules file on its own cuts it, or stops adding text, past its limit —
# and says nothing. The author believes the agent got the rule; the agent never saw it.
# Each threshold names the measure that models how its tool reads, so a new tool's limit
# is a config entry, not code.

RULES_SIZE_MEASURES = ("bytes", "chars", "lines", "chain_bytes")
RULES_SIZE_EXPANSIONS = ("antigravity", "claude-code")
RULES_SIZE_LEVELS = ("ERROR", "WARN")
# Claude Code follows `@path` imports at most this many hops deep.
CLAUDE_IMPORT_MAX_HOPS = 4
# Codex takes one file per directory on the chain from the root, the override first.
CODEX_CHAIN_NAMES = ("AGENTS.override.md", "AGENTS.md")
# A Claude Code import opens a line or follows whitespace — so an e-mail address is not
# one — and a `[` right after the `@` is an Antigravity reference instead.
CLAUDE_IMPORT_RE = re.compile(r"(?:^|(?<=\s))@([^\s`\[\]()<>\"']+)")
# An Antigravity reference, which the tool replaces with the text of the file it names.
ANTIGRAVITY_REF_RE = re.compile(r"@\[[^\]\n]*\]\(([^)\s]+)\)")
INLINE_CODE_RE = re.compile(r"`+[^`\n]*`+")


def _outside_code(text: str) -> list[str]:
    """Lines of `text` outside fenced code, with inline code spans blanked out.

    An import or a reference written as code is an example of one — every tool this check
    models leaves it alone, so counting it would measure text no tool pastes.
    """
    lines = text.splitlines()
    fenced = sections_module().fenced_lines(lines)
    return [INLINE_CODE_RE.sub("", line) for line, code in zip(lines, fenced) if not code]


_WORKTREE_FILES: tuple[str, list[str]] | None = None   # (the root it lists, the list)
_LISTING_KEPT = False   # only `run` keeps the listing, and only while it runs


def _worktree_files() -> list[str]:
    """Repo-relative paths of the working tree, minus what git ignores — listed once per run
    (only inside `run`, which forgets the list when it ends): five checks read it, and on Windows
    every listing stats each of the repository's files (2,5 s a listing at 35 000 files,
    6.12.2026). A check called on its own lists the tree anew every time — a test or a
    long-lived process writes files between calls.

    The working tree rather than the index: a rules file created a minute ago is already
    a file the tool will load. Ignored paths are left out, because what sits there is
    links into other directories and third-party dependencies, not this repository's rules.
    Outside a git repository the whole tree is walked, links not followed.
    """
    global _WORKTREE_FILES
    if _LISTING_KEPT and _WORKTREE_FILES is not None and _WORKTREE_FILES[0] == REPO_ROOT:
        return list(_WORKTREE_FILES[1])
    try:
        out = subprocess.run(
            ["git", "-C", REPO_ROOT, "ls-files", "-z", "--cached", "--others",
             "--exclude-standard"],
            capture_output=True, check=True,
        )
        paths = {p for p in out.stdout.decode("utf-8", "replace").split("\0") if p}
    except (OSError, subprocess.CalledProcessError):
        paths = set()
        for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            paths.update(rel(os.path.join(dirpath, fn)) for fn in filenames)
    listed = sorted(p for p in paths if os.path.isfile(os.path.join(REPO_ROOT, p)))
    if _LISTING_KEPT:
        _WORKTREE_FILES = (REPO_ROOT, listed)
    return list(listed)


def _nfc(path: str) -> str:
    # macOS hands out decomposed names; a config key typed by hand is composed.
    return unicodedata.normalize("NFC", path)


def rules_file_matches(path: str, patterns) -> bool:
    """A pattern without a slash names a file at any depth; one with a slash, a path; one that
    starts with a slash, a path anchored at the root (`/AGENTS.md` is the root file only)."""
    base = path.rsplit("/", 1)[-1]
    for pattern in patterns or []:
        pattern = str(pattern)
        if pattern.startswith("/"):
            if fnmatch.fnmatchcase(path, pattern[1:]):
                return True
            continue
        if fnmatch.fnmatchcase(path if "/" in pattern else base, pattern):
            return True
    return False


def _resolve_in(base_dir: str, target: str) -> str | None:
    """Absolute path of `target` written in a file in `base_dir`, when it is a file."""
    target = unquote(target.strip()).rstrip(".,;:!?")
    if not target:
        return None
    if target.startswith("~"):
        path = os.path.expanduser(target)
    elif os.path.isabs(target):
        path = target
    else:
        path = os.path.join(base_dir, target)
    path = os.path.abspath(path)
    return path if os.path.isfile(path) else None


def with_claude_imports(paths: list[str]) -> list[str]:
    """`paths` plus every repository file they import with `@path`, hop by hop.

    Claude Code loads an imported file together with the one importing it, so a line
    threshold modelling Claude Code applies to both. Resolved against the importing
    file's directory; a target outside the repository is not this repository's to shorten.
    """
    seen = {p: 0 for p in paths}
    queue = list(paths)
    while queue:
        path = queue.pop(0)
        hops = seen[path]
        if hops >= CLAUDE_IMPORT_MAX_HOPS:
            continue
        abs_path = os.path.join(REPO_ROOT, path)
        for line in _outside_code(read_text(abs_path)):
            for target in CLAUDE_IMPORT_RE.findall(line):
                found = _resolve_in(os.path.dirname(abs_path), target)
                if found is None or not _under(found, os.path.abspath(REPO_ROOT)):
                    continue
                found_rel = _nfc(rel(found))
                if found_rel not in seen:
                    seen[found_rel] = hops + 1
                    queue.append(found_rel)
    return sorted(seen)


def _bytes(path: str) -> int:
    """Bytes of `path` with every CRLF counted as LF — the size of what git stores.

    Git for Windows checks files out with CRLF (`core.autocrlf=true`) while scripts write
    LF, so the size on disk gave one commit different numbers per checkout and per station:
    a worktree and the main directory disagreed on the same rules file (08.10.2026), and a
    comparison of their findings showed a change that was not there."""
    with open(path, "rb") as fh:
        return len(fh.read().replace(b"\r\n", b"\n"))


def _chars(path: str) -> int:
    """Characters of the text a session reads from `path`: line endings as git stores them and
    no YAML header, which the harness cuts from a rules file before it loads it (measured
    16.10.2026: `IDENTITY.md` is 4 742 characters loaded against 5 175 on disk). This is the
    unit of the budget of the rules every session starts with — the bytes of a Polish text
    run about 8 % over its characters, so a budget counted in bytes would answer another
    question."""
    text = read_text(path).replace("\r\n", "\n")
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            text = text[end + 5:]
    return len(text)


def _pasted_bytes(path: str) -> tuple[int, list[str], list[str]]:
    """Bytes of `path` with every Antigravity reference in it pasted in.

    Returns the total, the files pasted and the references that resolve to nothing. The
    reference line itself is counted along with the pasted text — the safe direction for
    a threshold, and what the tool that writes these files counts as well.
    """
    abs_path = os.path.join(REPO_ROOT, path)
    total = _bytes(abs_path)
    pasted: list[str] = []
    unresolved: list[str] = []
    for line in _outside_code(read_text(abs_path)):
        for target in ANTIGRAVITY_REF_RE.findall(line):
            found = _resolve_in(os.path.dirname(abs_path), target)
            if found is None:
                unresolved.append(target)
                continue
            total += _bytes(found)
            pasted.append(rel(found) if _under(found, os.path.abspath(REPO_ROOT)) else found)
    return total, pasted, unresolved


def codex_chain(start: str) -> list[tuple[str, int]]:
    """The files Codex joins for a session started in `start`, with their sizes.

    One per directory from the root down, `AGENTS.override.md` before `AGENTS.md`. Read
    from the file system, ignored files included: the override is often composed locally
    on each machine and never committed, and Codex reads it all the same.
    """
    root = os.path.abspath(REPO_ROOT)
    target = os.path.abspath(os.path.join(root, start))
    if not _under(target, root):
        return []
    parts = [] if target == root else os.path.relpath(target, root).split(os.sep)
    chain: list[tuple[str, int]] = []
    for depth in range(len(parts) + 1):
        directory = os.path.join(root, *parts[:depth])
        for name in CODEX_CHAIN_NAMES:
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate):
                chain.append((_nfc(rel(candidate)), _bytes(candidate)))
                break
    return chain


def check_rules_size(config: dict, config_path: str, scope_abs: str | None,
                     findings: list[Finding]) -> None:
    """#26 a rules file, or a chain of them, longer than a tool takes in.

    Every threshold carries its measure, value, level and reason — the limit of which tool,
    or which budget. Crossing a limit past which the tool cuts or stops adding text is the
    damage of a dead link, an instruction that never arrives, so such a threshold is an
    ERROR; crossing a recommendation, past which nothing is cut, is a WARN. The config says
    which is which, per threshold, and the check does not second-guess it.

    Known exceedances are listed with their reason and reported as a WARN whatever the
    threshold's level, so a debt that has its own task stays visible, with its numbers, in
    every run without turning the linter permanently red. A listing with no reason is
    reported and ignored, the bargain #21 strikes; a listing that no longer exempts anything
    is reported too, because the next exceedance of that file must reach the threshold's
    level again.

    Hook output is deliberately not measured: it is not a file, and running a hook can
    have side effects this read-only tool must not cause.

    A file exceeding several thresholds gets one finding per level, listing them all.
    """
    cfg = config.get("rules_size")
    if not cfg:
        return
    cfg_path = os.path.abspath(config_path)
    cfg_rel = rel(cfg_path)
    report_config = scope_abs is None or _under(cfg_path, scope_abs)

    def config_finding(level: str, message: str) -> None:
        if report_config:
            findings.append(Finding(level, "rules-size", cfg_rel, message))

    def in_scope(path: str) -> bool:
        # Split and normalised as #29 does: `path` is git's, with forward slashes, and on
        # Windows a mixed-separator path never sits "under" the scope.
        return scope_abs is None or _under(
            os.path.abspath(os.path.join(REPO_ROOT, *path.split("/"))), scope_abs)

    universe = [_nfc(p) for p in _worktree_files() if rules_file_matches(p, cfg.get("files"))]

    known: dict[str, str] = {}
    for path, reason in (cfg.get("known_exceedances") or {}).items():
        reason = " ".join(str(reason or "").split())
        if reason:
            known[_nfc(str(path))] = reason
        else:
            config_finding("WARN", f"known exceedance `{path}` has no reason — an exemption "
                           "nobody can argue with later is indistinguishable from an "
                           "oversight, so the file is judged by its thresholds; write the "
                           "reason or drop the entry")

    # path -> [(level, text, reason)] ; a chain is reported under its last file
    over: dict[str, list[tuple[str, str, str]]] = {}
    known_hit: set[str] = set()

    for limit_id, limit in (cfg.get("limits") or {}).items():
        if not isinstance(limit, dict):
            config_finding("ERROR", f"threshold `{limit_id}` is not a mapping — skipped")
            continue
        measure = limit.get("measure")
        if measure not in RULES_SIZE_MEASURES:
            config_finding("ERROR", f"threshold `{limit_id}` has measure {measure!r}, not "
                           f"one of {', '.join(RULES_SIZE_MEASURES)} — skipped")
            continue
        maximum = limit.get("max")
        if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum <= 0:
            config_finding("ERROR", f"threshold `{limit_id}` has max {maximum!r}, not a "
                           "positive whole number — skipped")
            continue
        level = limit.get("level", "WARN")
        if level not in RULES_SIZE_LEVELS:
            config_finding("ERROR", f"threshold `{limit_id}` has level {level!r}, not ERROR "
                           "or WARN — applied as WARN")
            level = "WARN"
        reason = " ".join(str(limit.get("reason") or "").split())
        if not reason:
            config_finding("ERROR", f"threshold `{limit_id}` has no reason — a threshold "
                           "nobody can trace to a tool's limit or a budget is a number "
                           "typed from memory; applied anyway, write the reason")
        expand = limit.get("expand")
        if expand is not None and expand not in RULES_SIZE_EXPANSIONS:
            config_finding("ERROR", f"threshold `{limit_id}` has expand {expand!r}, not one "
                           f"of {', '.join(RULES_SIZE_EXPANSIONS)} — measured without it")
            expand = None

        if measure == "chain_bytes":
            for start in limit.get("start_dirs") or ["."]:
                chain = codex_chain(str(start))
                total = sum(size for _, size in chain)
                if not chain or total <= maximum:
                    continue
                last = chain[-1][0]
                if not in_scope(last):
                    continue
                listed = [p for p, _ in chain if p in known]
                known_hit.update(listed)
                parts = " + ".join(f"{p} {size}" for p, size in chain)
                text = (f"chain for a session started in `{start}`: {parts} = {total} bytes "
                        f"> {maximum} ({limit_id})")
                over.setdefault(last, []).append(
                    ("WARN" if listed else level, text, reason))
            continue

        selected = universe
        if limit.get("files"):
            selected = [p for p in universe if rules_file_matches(p, limit["files"])]
        if expand == "claude-code":
            selected = with_claude_imports(selected)

        for path in selected:
            if not in_scope(path):
                continue
            if measure == "bytes":
                if expand == "antigravity":
                    value, pasted, unresolved = _pasted_bytes(path)
                    for target in unresolved:
                        findings.append(Finding(
                            "WARN", "rules-size", path,
                            f"reference `{target}` resolves to no file — measured without "
                            f"it for `{limit_id}`, so the size is smaller than what the tool "
                            "would paste"))
                else:
                    value, pasted = _bytes(os.path.join(REPO_ROOT, path)), []
                if value <= maximum:
                    continue
                text = f"{value} bytes > {maximum} ({limit_id})"
                if pasted:
                    text += f", with {', '.join(pasted)} pasted in"
            elif measure == "chars":
                value = _chars(os.path.join(REPO_ROOT, path))
                if value <= maximum:
                    continue
                text = f"{value} characters > {maximum} ({limit_id})"
            else:
                value = len(read_text(os.path.join(REPO_ROOT, path)).splitlines())
                if value <= maximum:
                    continue
                text = f"{value} lines > {maximum} ({limit_id})"
            if path in known:
                known_hit.add(path)
            over.setdefault(path, []).append(
                ("WARN" if path in known else level, text, reason))

    for path in sorted(over):
        for level in RULES_SIZE_LEVELS:
            items = [(text, reason) for lvl, text, reason in over[path] if lvl == level]
            if not items:
                continue
            if path in known and level == "WARN":
                body = "; ".join(text for text, _ in items)
                message = f"known exceedance — {body} — {known[path]}"
            else:
                body = "; ".join(f"{text}: {reason}" if reason else text
                                 for text, reason in items)
                message = body
                if level == "ERROR":
                    message += (" — move part of it into files read on demand, or list it "
                                "under rules_size.known_exceedances with the reason")
            findings.append(Finding(level, "rules-size", path, message))

    # Reported against the config, where the entry is, whenever the run covers the file.
    for path in sorted(known):
        if path in known_hit or not in_scope(path):
            continue
        if os.path.isfile(os.path.join(REPO_ROOT, path)):
            message = (f"known exceedance `{path}` fits every threshold now — drop the "
                       "entry, so that the next time the file grows past one the finding "
                       "carries that threshold's level again")
        else:
            message = f"known exceedance `{path}` names no file — drop the entry"
        findings.append(Finding("WARN", "rules-size", cfg_rel, message))


# --- check #35: the size of the files an agent reads ---------------------------------
# The size standard: every large file an agent reads has a limit and a way to clean it up
# after an overrun. The numbers, the patterns and the ways live in `file_size:` (file_size.yaml);
# this is the reader. A file takes the first thing that claims it — an exemption, a kind of file
# with a limit of its own, or the general limit of every readable text file that is not on the list
# of long files (`.claude/rules/long-files.md`, the one home of that list for the foundation's kinds,
# and its namesakes in subfolders — `.claude/rules/company/long-files.md` — for a deployment's own files).

FILE_SIZE_LEVELS = ("ERROR", "WARN")
# What a kind's `max` counts: bytes as git stores the file (the default), or characters — Python
# `len` of the same text — for a kind whose limit a decision gives in characters (the README of a
# tool). A Polish letter is two bytes and one character, so the unit is the kind's own.
FILE_SIZE_UNITS = {"bytes": "bytes", "chars": "characters"}
FILE_SIZE_WARN_AT = 0.9
FILE_SIZE_CLEAN_TO = 0.7


def _glob_regex(pattern: str):
    """A path pattern from the root: `**/` any depth of directories (none included), `**` anything,
    `*` anything inside one name, `?` one character."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile("^" + out + "$")


def _glob_matcher(patterns):
    compiled = [_glob_regex(_nfc(str(p))) for p in patterns or []]
    return lambda path: any(r.match(path) for r in compiled)


def _long_files_patterns(path: str) -> list[str] | None:
    """`paths:` from the header of the reading reminder for long files; None when it cannot be read."""
    text = read_text(path)
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    try:
        header = load_yaml(text[3:end])
    except (yaml.YAMLError, ValueError):
        return None
    paths = header.get("paths") if isinstance(header, dict) else None
    return [str(p) for p in paths] if isinstance(paths, list) else None


def _layer_long_files(long_path: str) -> list[str]:
    """Namesakes of the list of long files in subfolders of its folder, repository-relative and sorted:
    `.claude/rules/company/long-files.md` beside the foundation's `.claude/rules/long-files.md`. A
    deployment lists its own long files in its layer's subfolder, so the foundation's list carries
    only the foundation's patterns and nobody's files."""
    rel_path = str(long_path).replace("\\", "/")
    folder, name = posixpath.split(rel_path)
    top = os.path.join(REPO_ROOT, *folder.split("/")) if folder else REPO_ROOT
    found = []
    for here, dirs, files in os.walk(top):
        dirs.sort()
        if os.path.normpath(here) == os.path.normpath(top) or name not in files:
            continue
        found.append(rel(os.path.join(here, name)))
    return sorted(found)


def _text_chars(path: str) -> int:
    """Characters (Python `len`) of the whole text of `path`, every CRLF counted as LF like `_bytes`.
    The YAML header counts — unlike `_chars`, which measures what the harness loads of a rules
    file. Bytes that are not UTF-8 count as one character each, so the measure never stops a run."""
    with open(path, "rb") as fh:
        return len(fh.read().replace(b"\r\n", b"\n").decode("utf-8", "replace"))


def check_file_size(config: dict, scope_abs: str | None, findings: list[Finding]) -> None:
    """#35 a file an agent reads, longer than the limit of its kind.

    Over the limit is an ERROR (the level is the kind's, ERROR by default) that names the number of
    bytes to clean down to and the way — properly, to `clean_to` of the limit, so that the cleanup
    does not return every day. From `warn_at` of the limit it is a WARN, so that the cleanup
    is planned before it is an error. A known exceedance (path, reason, task) is a terse WARN with
    its numbers; an entry with no reason or no task is ignored, the bargain #26 strikes, and an entry
    whose file fits now is reported to be dropped. Skipped silently when `file_size:` is absent.
    A kind counts bytes unless it says `unit: chars`; its findings then name characters.
    """
    pointer = config.get("file_size")
    if not pointer:
        return
    settings_path = os.path.abspath(os.path.join(REPO_ROOT, str(pointer)))
    settings_rel = rel(settings_path)
    report_config = scope_abs is None or _under(settings_path, scope_abs)

    def config_finding(level: str, message: str) -> None:
        if report_config:
            findings.append(Finding(level, "file-size", settings_rel, message))

    def in_scope(path: str) -> bool:
        return scope_abs is None or _under(
            os.path.abspath(os.path.join(REPO_ROOT, *path.split("/"))), scope_abs)

    try:
        with open(settings_path, "r", encoding="utf-8") as fh:
            settings = load_yaml(fh)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError) as exc:
        config_finding("ERROR", f"the size limits could not be read: {exc} — the size of the files an agent reads is not checked in this run")
        return
    if not isinstance(settings, dict):
        config_finding("ERROR", "the size limits are not a mapping — the size of the files an agent reads is not checked in this run")
        return

    def ratio(key: str, default: float) -> float:
        value = settings.get(key, default)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < 1:
            return float(value)
        config_finding("ERROR", f"`{key}` is {value!r}, not a number between 0 and 1 — {default} applied")
        return default

    warn_at = ratio("warn_at", FILE_SIZE_WARN_AT)
    clean_to = ratio("clean_to", FILE_SIZE_CLEAN_TO)

    def limit_of(entry, where: str):
        """A validated kind of file (or the general limit) as a dict, or None with an ERROR."""
        if not isinstance(entry, dict):
            config_finding("ERROR", f"{where} is not a mapping — skipped")
            return None
        kid = str(entry.get("id") or "").strip()
        problems = []
        if not kid:
            problems.append("no `id`")
        maximum = entry.get("max")
        if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum <= 0:
            problems.append(f"`max` {maximum!r} is not a positive whole number")
        reason = " ".join(str(entry.get("reason") or "").split())
        if not reason:
            problems.append("no `reason` — a limit nobody can trace to a purpose is a number typed from memory")
        cleanup = " ".join(str(entry.get("cleanup") or "").split())
        if not cleanup:
            problems.append("no `cleanup` — a limit without a way to clean up after it tells the agent nothing")
        level = entry.get("level", "ERROR")
        if level not in FILE_SIZE_LEVELS:
            problems.append(f"`level` {level!r} is not ERROR or WARN")
        unit = entry.get("unit", "bytes")
        if not isinstance(unit, str) or unit not in FILE_SIZE_UNITS:
            problems.append(f"`unit` {unit!r} is not bytes or chars")
        if problems:
            config_finding("ERROR", f"{where} `{kid or '?'}`: {'; '.join(problems)} — skipped")
            return None
        return {"id": kid, "max": maximum, "level": level, "unit": unit, "reason": reason, "cleanup": cleanup}

    kinds = []
    for n, entry in enumerate(settings.get("kinds") or [], 1):
        kind = limit_of(entry, f"kind #{n}")
        if kind is None:
            continue
        if not isinstance(entry.get("files"), list) or not entry["files"]:
            config_finding("ERROR", f"kind `{kind['id']}` has no `files` — skipped")
            continue
        kind["match"] = _glob_matcher(entry["files"])
        kind["exclude"] = _glob_matcher(entry.get("exclude"))
        kinds.append(kind)

    exempt = []
    for n, entry in enumerate(settings.get("exempt") or [], 1):
        reason = " ".join(str((entry or {}).get("reason") or "").split()) if isinstance(entry, dict) else ""
        files = entry.get("files") if isinstance(entry, dict) else None
        if not reason or not isinstance(files, list) or not files:
            config_finding("WARN", f"exemption #{n} has no `files` or no `reason` — an exemption nobody can argue with later is "
                           "indistinguishable from an oversight, so it is ignored")
            continue
        exempt.append(_glob_matcher(files))
    is_exempt = lambda path: any(match(path) for match in exempt)  # noqa: E731

    general = None
    catch_all = settings.get("catch_all")
    if catch_all:
        general = limit_of(catch_all, "the general limit")
    if general is not None:
        extensions = tuple(str(e) for e in (catch_all.get("extensions") or [".md"]))
        long_path = catch_all.get("long_by_nature")
        long_patterns = _long_files_patterns(os.path.join(REPO_ROOT, str(long_path))) if long_path else []
        if long_patterns is None:
            config_finding("WARN", f"`{long_path}` could not be read or has no `paths:` — no file is taken as long by nature, "
                           "so every readable file over the general limit is reported")
            long_patterns = []
        for layer_path in _layer_long_files(str(long_path)) if long_path else []:
            layer_patterns = _long_files_patterns(os.path.join(REPO_ROOT, *layer_path.split("/")))
            if layer_patterns is None:
                if scope_abs is None or _under(os.path.join(REPO_ROOT, *layer_path.split("/")), scope_abs):
                    findings.append(Finding("WARN", "file-size", layer_path,
                                            "could not be read or has no `paths:` — no file it would list is taken as long "
                                            "by nature"))
                continue
            long_patterns = long_patterns + layer_patterns
        is_long = _glob_matcher(long_patterns)

    known: dict[str, tuple[str, str]] = {}
    for n, entry in enumerate(settings.get("known_exceedances") or [], 1):
        reason = " ".join(str((entry or {}).get("reason") or "").split()) if isinstance(entry, dict) else ""
        task = str((entry or {}).get("task") or "").strip() if isinstance(entry, dict) else ""
        paths = entry.get("paths") if isinstance(entry, dict) else None
        if not reason or not task or not isinstance(paths, list) or not paths:
            config_finding("WARN", f"known exceedance #{n} has no `paths`, `reason` or `task` — an exemption nobody can argue "
                           "with later, or that no task cleans, is indistinguishable from an oversight, so the files are "
                           "judged by their limits")
            continue
        for path in paths:
            known[_nfc(str(path))] = (reason, task)

    def claim(path: str):
        if is_exempt(path):
            return None
        for kind in kinds:
            if kind["match"](path) and not kind["exclude"](path):
                return kind
        if general is not None and path.endswith(extensions) and not is_long(path):
            return general
        return None

    hit: set[str] = set()
    for path in (_nfc(p) for p in _worktree_files()):
        if not in_scope(path):
            continue
        kind = claim(path)
        if kind is None:
            continue
        measure = _text_chars if kind["unit"] == "chars" else _bytes
        size = measure(os.path.join(REPO_ROOT, path))
        unit = FILE_SIZE_UNITS[kind["unit"]]
        limit = kind["max"]
        target = int(limit * clean_to)
        if size > limit:
            if path in known:
                hit.add(path)
                findings.append(Finding("WARN", "file-size", path,
                                        f"known exceedance ({known[path][1]}): {size} {unit} > {limit} ({kind['id']})"))
                continue
            findings.append(Finding(
                kind["level"], "file-size", path,
                f"{size} {unit} > {limit} ({kind['id']}): {kind['reason']} — clean down to {target} {unit}, not just under "
                f"the limit: {kind['cleanup']}"))
        elif size > limit * warn_at:
            findings.append(Finding(
                "WARN", "file-size", path,
                f"{size} {unit} is {size * 100 // limit}% of the {limit} limit ({kind['id']}) — plan the cleanup before "
                f"it is an error, down to {target} {unit}: {kind['cleanup']}"))

    # Reported against the settings, where the entry is, whenever the run covers its file.
    for path in sorted(known):
        if path in hit or not in_scope(path):
            continue
        if os.path.isfile(os.path.join(REPO_ROOT, path)):
            message = (f"known exceedance `{path}` fits its limit now (or is no longer measured) — drop the entry, so that the "
                       "next time the file grows past its limit the finding is an error again")
        else:
            message = f"known exceedance `{path}` names no file — drop the entry"
        config_finding("WARN", message)


# --- checks #28 and #29: where a value a tool needs lives ------------------------
# One question settles the home of a value a tool needs: would it be different on another
# station of the same company? Yes — the station's `.env`, outside git. No — the committed
# deployment configuration beside the tool (`deployment.yaml`), read through
# `tools/deployment/deployment.py`. Neither home is the station example file, and neither
# is the code. A rule written as a sentence does not stay true: the next tool is copied
# from an old one, a value is pasted into the example "to help the next station", an
# identifier is typed into a script "as a default". These two checks are what keeps it true.

# check #28: one assignment, as a station file spells it — `NAME=value`, `export` allowed.
STATION_ASSIGNMENT_RE = re.compile(
    r"^\s*(?:export\s+)?(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=(?P<value>.*)$")
# check #28: in an unquoted value a `#` opening it or following whitespace starts a comment.
_STATION_COMMENT_RE = re.compile(r"(?:^|\s)#")
# check #29: per-file cap, the lines past it still named — each is a place to edit (#25).
IDENTIFIER_FINDINGS_PER_FILE = 5


def station_value(raw: str) -> str:
    """What one assignment sets, read the way a station file is: quotes and comment off."""
    value = raw.strip()
    if value[:1] in ("'", '"'):
        end = value.find(value[0], 1)
        return value[1:end] if end != -1 else value[1:]
    comment = _STATION_COMMENT_RE.search(value)
    return (value[:comment.start()] if comment else value).strip()


def check_station_example(config: dict, config_path: str, scope_abs: str | None,
                          findings: list[Finding]) -> None:
    """#28 a station example file carrying a value instead of a name.

    A station example file (`.env.example`) is committed and tells a station which
    variables to set for itself. A value written into it is one of two things, and the
    example is the home of neither: a value every station of one company shares, which
    belongs in the deployment configuration beside the tool, or a station's own value or
    a secret, which belongs in `.env`, outside git. Either way the example is a second
    copy — and in the second case a leak.

    Which files are station examples is `station_example.files`, matched the way #26
    matches rules files, over the working tree minus what git ignores: the station file
    itself is ignored, so it is never opened, whatever a pattern says. What counts as a
    placeholder is `station_example.placeholders` — regular expressions, searched in the
    value, case ignored.

    THE FINDING NEVER CARRIES THE VALUE. It may be a live key, and a linter's output goes
    into a chat, a log and a status line. It names the line and the variable, which is
    all the repair needs.

    An ERROR from its first day, the road #22 and #25 took: the repair is mechanical —
    the value moves to its home and the name stays. Skipped in silence when the key is
    absent, so a config predating the check still runs.
    """
    cfg = config.get("station_example") or {}
    patterns = cfg.get("files") or []
    if not patterns:
        return
    cfg_path = os.path.abspath(config_path)
    placeholders: list[re.Pattern] = []
    for expr in cfg.get("placeholders") or []:
        try:
            placeholders.append(re.compile(str(expr), re.IGNORECASE))
        except re.error as exc:
            if scope_abs is None or _under(cfg_path, scope_abs):
                findings.append(Finding(
                    "ERROR", "station-example-value", rel(cfg_path),
                    f"placeholder {str(expr)!r} is not a regular expression ({exc}) — "
                    "skipped, so values are judged without it"))

    for path in _worktree_files():
        if not rules_file_matches(path, patterns):
            continue
        abspath = os.path.join(REPO_ROOT, path)
        if scope_abs is not None and not _under(os.path.abspath(abspath), scope_abs):
            continue
        for number, line in enumerate(read_text(abspath).splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            assignment = STATION_ASSIGNMENT_RE.match(line)
            if not assignment:
                continue
            value = station_value(assignment.group("value"))
            if not value or any(rx.search(value) for rx in placeholders):
                continue
            findings.append(Finding(
                "ERROR", "station-example-value", _nfc(path),
                f"line {number}: `{assignment.group('name')}` carries a value — a station "
                "example file names the variables a station sets and leaves them empty: a "
                "value every station of one company shares goes to the deployment "
                "configuration beside the tool (`deployment.yaml`), a station's own value "
                "or a secret to `.env`, outside git; a placeholder has to match "
                "station_example.placeholders"))


def deployment_identifier_files(config: dict, entities: list[str]) -> list[str]:
    """The repository-relative files check #29 reads, sorted: the configured paths, cut
    down to the code files `extensions` names."""
    cfg = config.get("deployment_identifiers") or {}
    extensions = {str(e).lower() for e in cfg.get("extensions") or []}
    return sorted(f for f in _configured_files(cfg, entities)
                  if os.path.splitext(f)[1].lower() in extensions)


def check_identifier_in_code(config: dict, config_path: str, scope_abs: str | None,
                             entities: list[str], findings: list[Finding]) -> None:
    """#29 a deployment identifier written in the code of a tool.

    A deployment identifier — a base or a table in a system of record — is the same on
    every station of one company and different at the next company, so its home is the
    deployment configuration beside the tool (`deployment.yaml`), read through
    `tools/deployment/deployment.py`. Written in the code, it stops the code from going
    unchanged to another deployment, and the copy drifts from the configuration the first
    time one of them changes.

    What an identifier looks like is configuration, never code: the `patterns` list of
    `deployment_identifiers`, each a `name` and a `regex` — which systems of record a
    repository has is a fact about that repository. Code, comment and docstring count
    alike: a copy in a comment drifts exactly as one in a statement does. Which files are
    read is `include`, `entity_include` and `exclude`, expanded by the function #25 uses,
    cut down to the code files `extensions` lists — so the deployment configuration
    itself, a YAML file, is never read, and test files, which carry made-up identifiers
    as fixtures, are dropped by an `exclude` pattern.

    `exempt` maps a path — a file, or a directory with everything below it — to the reason
    identifiers stay in its code. The bargain #21 and #26 strike: an entry with no reason
    is reported and the path judged as if it were not listed, because an exemption nobody
    can argue with later is indistinguishable from an oversight; an entry that exempts
    nothing any more is reported too, so that the next identifier written there is an
    error again.

    An ERROR from its first day, the road #22 and #25 took: the repair is mechanical and
    has one form — the identifier moves to the deployment configuration. Skipped in
    silence when the key is absent or names no pattern.
    """
    cfg = config.get("deployment_identifiers") or {}
    raw_patterns = cfg.get("patterns") or []
    if not raw_patterns:
        return
    cfg_path = os.path.abspath(config_path)
    cfg_rel = rel(cfg_path)
    report_config = scope_abs is None or _under(cfg_path, scope_abs)

    def config_finding(level: str, message: str) -> None:
        if report_config:
            findings.append(Finding(level, "identifier-in-code", cfg_rel, message))

    def in_scope(path: str) -> bool:
        return scope_abs is None or _under(
            os.path.abspath(os.path.join(REPO_ROOT, *path.split("/"))), scope_abs)

    patterns: list[tuple[str, re.Pattern]] = []
    for position, item in enumerate(raw_patterns, 1):
        item = item if isinstance(item, dict) else {}
        name = " ".join(str(item.get("name") or "").split())
        expr = str(item.get("regex") or "")
        if not name or not expr:
            config_finding("ERROR", f"pattern {position} needs both `name` and `regex` — skipped")
            continue
        try:
            patterns.append((name, re.compile(expr)))
        except re.error as exc:
            config_finding("ERROR", f"pattern `{name}` is not a regular expression ({exc}) "
                           "— skipped")
    if not patterns:
        return
    if not cfg.get("extensions"):
        config_finding("ERROR", "patterns are configured but `extensions` lists no file "
                       "type — no file would be read, and the run would look like code "
                       "carrying no identifier; list the extensions of the code files")
        return

    exempt: dict[str, str] = {}
    for path, reason in (cfg.get("exempt") or {}).items():
        path = _nfc(str(path)).replace("\\", "/").strip("/")
        if " ".join(str(reason or "").split()):
            exempt[path] = str(reason)
        else:
            config_finding("ERROR", f"exempt path `{path}` has no reason — an exemption "
                           "nobody can argue with later is indistinguishable from an "
                           "oversight, so the path is checked anyway; write the reason "
                           "or drop the entry")
    exempt_hit: set[str] = set()

    for relpath in deployment_identifier_files(config, entities):
        composed = _nfc(relpath)
        holders = [p for p in exempt if composed == p or composed.startswith(p + "/")]
        if not holders and not in_scope(relpath):
            continue
        if holders and all(p in exempt_hit for p in holders):
            continue
        hits: list[tuple[int, list[str]]] = []
        text = read_text(os.path.join(REPO_ROOT, *relpath.split("/")))
        for number, line in enumerate(text.splitlines(), 1):
            named: list[str] = []
            for name, rx in patterns:
                for match in rx.finditer(line):
                    label = f"`{match.group(0)}` ({name})"
                    if label not in named:
                        named.append(label)
            if named:
                hits.append((number, named))
        if not hits:
            continue
        if holders:
            exempt_hit.update(holders)
            continue
        for number, named in hits[:IDENTIFIER_FINDINGS_PER_FILE]:
            findings.append(Finding(
                "ERROR", "identifier-in-code", relpath,
                f"line {number}: {', '.join(named)} written in the code — a deployment "
                "identifier's home is the deployment configuration beside the tool "
                "(`deployment.yaml`), read through `tools/deployment/deployment.py`; move "
                "it there, or list the path under deployment_identifiers.exempt with the "
                "reason it stays"))
        rest = [number for number, _ in hits[IDENTIFIER_FINDINGS_PER_FILE:]]
        if rest:
            findings.append(Finding(
                "ERROR", "identifier-in-code", relpath,
                f"(+{len(rest)} more lines carrying a deployment identifier: "
                f"{', '.join(map(str, rest))} — move them to `deployment.yaml` beside "
                "the tool)"))

    # Reported against the config, where the entry is, whenever the run covers the path.
    for path in sorted(exempt):
        if path in exempt_hit or not in_scope(path):
            continue
        if os.path.exists(os.path.join(REPO_ROOT, *path.split("/"))):
            message = (f"exempt path `{path}` holds no deployment identifier in any file "
                       "this check reads — drop the entry, so that the next identifier "
                       "written there is an error again")
        else:
            message = f"exempt path `{path}` names no file or directory — drop the entry"
        findings.append(Finding("WARN", "identifier-in-code", cfg_rel, message))


# --- #30 references to a section by name ---------------------------------------
# Which heading a name stands for, and which lines are code, is answered by the
# heading-tree script — its `find` and `parse`, never a second matcher here — so the check
# reports exactly what the script's `section` command would not settle for a reader.
SECTION_REF_FINDINGS_PER_FILE = 5
# A path to a Markdown file — in a code span, as a link's target with any anchor cut off,
# or as a bare word ending in .md — then the arrow, which may push the name onto the next
# line, because files are wrapped by hand.
_SECTION_REF_PATH = (r"(?:`(?P<code>[^`\s]+?\.md)`"
                     r"|\[[^\]]*\]\((?P<link>[^)\s]+?\.md)(?:#[^)]*)?\)"
                     r"|(?<![\w/.`(\[-])(?P<bare>[\w./-]+\.md)(?![\w`]))")
_SECTION_REF_ARROW = r"[ \t]*\n?[ \t]*→[ \t]*\n?[ \t]*"
# The name: in Polish quotes closed by any of the three closings authors type, in straight
# quotes, or in italics. Bold is a label, not a name, and does not match.
_SECTION_REF_NAME = (r"(?:„(?P<q>[^”“\"„\n]+)[”“\"]|\"(?P<d>[^\"\n]+)\""
                     r"|\*(?P<i>[^*\n]+)\*)")
SECTION_REF_RE = re.compile(_SECTION_REF_PATH + _SECTION_REF_ARROW + _SECTION_REF_NAME)
# A further name: after another arrow, a section inside the one just named; after a comma,
# "i", "oraz" or "and", a section beside it.
SECTION_REF_NEXT_RE = re.compile(
    r"(?P<sep>" + _SECTION_REF_ARROW
    + r"|[ \t]*,[ \t]*(?:(?:i|oraz|and)[ \t]+)?|[ \t]+(?:i|oraz|and)[ \t]+)"
    + _SECTION_REF_NAME)


def section_ref_scan_files(config: dict, entities: list[str]) -> list[str]:
    """The repository-relative Markdown files check #30 reads, sorted."""
    files = _configured_files(config.get("section_refs") or {}, entities)
    return sorted(f for f in files if f.lower().endswith(".md"))


def _section_ref_name(match: re.Match) -> str:
    return match.group("q") or match.group("d") or match.group("i")


def _section_ref_target(source: str, written: str, is_link: bool,
                        markdown_files) -> tuple[str | None, str]:
    """The file a reference names, repository-relative, or None and why.

    A link's target is relative to the file it stands in, as Markdown has it. A path
    written as text is tried beside the file and in every directory above it up to the
    root — a template skill writing `AGENTS.md` means the rules core, which sits at the
    root of a repository made from the template and in `template/` of one consuming it,
    and the nearest ancestor is right in both — and last as the one Markdown file whose
    path ends with it (`copy/cold.md` in a department's skill).
    """
    root = os.path.abspath(REPO_ROOT)
    here = os.path.dirname(os.path.join(root, *source.split("/")))

    def inside(path: str) -> str | None:
        path = os.path.normpath(path)
        if os.path.isfile(path) and _under(path, root):
            return rel(path)
        return None

    if is_link:
        found = inside(os.path.join(here, *unquote(written).split("/")))
        return (found, "") if found else (None, "no file at that link's target")
    directory = here
    while True:
        found = inside(os.path.join(directory, *written.split("/")))
        if found:
            return found, ""
        if directory == root or not _under(directory, root):
            break
        directory = os.path.dirname(directory)
    tail = written
    while tail.startswith("./"):
        tail = tail[2:]
    if ".." in tail.split("/"):
        tail = ""    # a path climbing out of its directory has no tail to look for
    candidates = [f for f in markdown_files() if f == tail or f.endswith("/" + tail)] if tail else []
    if len(candidates) == 1:
        return candidates[0], ""
    if candidates:
        listed = ", ".join(f"`{c}`" for c in candidates[:3]) + (", …" if len(candidates) > 3 else "")
        return None, f"{len(candidates)} files end with that path ({listed})"
    return None, ("no file found beside this file, in any directory above it, or with a "
                  "path ending in it")


def check_section_refs(config: dict, scope_abs: str | None, entities: list[str],
                       findings: list[Finding]) -> None:
    """#30 a reference to a section by name that does not land on exactly one heading.

    Skills, roles and rules files point a reader at a section of another file by its name
    — `doctrine.md` → "Pricing" — and the reader picks it from the file's heading tree by
    its title. Rename the heading and the reference lands nowhere; add a second heading
    with the same title and it lands on two. Either way the reader is left without the
    section, or with one the author never meant, and nothing says so. A further arrow
    names a section inside the previous one, a comma or "and" one beside it; a reference
    inside a code block is an example, not a pointer, and is skipped.

    Which files are read is configuration (`section_refs`), expanded the way #25 and #29
    expand theirs, Markdown files only; left unconfigured, the check is skipped in silence.
    A file the reference names that cannot be found, or several that fit, is a WARN: the
    names after it were not checked, which is not the same as their being wrong.

    An ERROR from its first day, the road #22 and #25 took: on the day it was written every
    reference in the repository it was written in landed, and the repair has one form —
    the name or the title is made to land on one heading.
    """
    cfg = config.get("section_refs")
    if not cfg or not (cfg.get("include") or cfg.get("entity_include")):
        return
    sections = sections_module()
    md_cache: list[str] | None = None

    def markdown_files() -> list[str]:
        nonlocal md_cache
        if md_cache is None:
            from pathlib import Path
            md_cache = [rel(str(p)) for p in sections.markdown_files(Path(REPO_ROOT))]
        return md_cache

    docs: dict[str, object] = {}
    for source in section_ref_scan_files(config, entities):
        source_abs = os.path.join(REPO_ROOT, *source.split("/"))
        if scope_abs is not None and not _under(os.path.abspath(source_abs), scope_abs):
            continue
        text = read_text(source_abs)
        if "→" not in text:
            continue
        kinds = sections.parse(text).kinds
        found: list[tuple[str, int, str]] = []     # level, line, message
        for match in SECTION_REF_RE.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            if line <= len(kinds) and kinds[line - 1] == "code":
                continue
            written = match.group("code") or match.group("link") or match.group("bare")
            names = [("", _section_ref_name(match))]
            pos = match.end()
            while True:
                more = SECTION_REF_NEXT_RE.match(text, pos)
                if not more:
                    break
                names.append(("inside" if "→" in more.group("sep") else "beside",
                              _section_ref_name(more)))
                pos = more.end()
            head = f"line {line}: `{written}` → „{names[0][1]}”"
            target, why = _section_ref_target(source, written, bool(match.group("link")),
                                              markdown_files)
            if target is None:
                found.append(("WARN", line, f"{head} — {why}, so the section names after "
                                            "it are not checked"))
                continue
            if target not in docs:
                try:
                    docs[target] = sections.read(os.path.join(REPO_ROOT, *target.split("/")))
                except sections.SectionsError as exc:
                    docs[target] = str(exc)
            doc = docs[target]
            if isinstance(doc, str):
                found.append(("WARN", line, f"{head} — `{target}` cannot be read ({doc}), "
                                            "so the section names after it are not checked"))
                continue
            searched_in = None    # the section the current name was looked for in
            last = None           # the section the current name landed on
            for how, name in names:
                within = last if how == "inside" else searched_in if how == "beside" else None
                pool = doc if within is None else dataclass_replace(
                    doc, sections=[s for s in doc.sections if within.line < s.line <= within.end])
                hits = sections.find(pool, name)
                if len(hits) == 1:
                    searched_in, last = within, hits[0]
                    continue
                where = f"`{target}`" if within is None else f"„{within.title}” of `{target}`"
                if not hits:
                    message = (f"line {line}: `{written}` → „{name}” matches no heading in "
                               f"{where} — list them with `tools/py tools/sections/sections.py "
                               f"tree {target}` and make the name or the heading match one")
                else:
                    listed = "; ".join(f"line {s.line} „{s.title}”" for s in hits)
                    message = (f"line {line}: `{written}` → „{name}” matches {len(hits)} "
                               f"headings in {where} ({listed}) — a reader picks none; make "
                               "the name or one of the titles distinct")
                found.append(("ERROR", line, message))
                break
        for level, _, message in found[:SECTION_REF_FINDINGS_PER_FILE]:
            findings.append(Finding(level, "section-ref", source, message))
        rest = found[SECTION_REF_FINDINGS_PER_FILE:]
        if rest:
            level = "ERROR" if any(r[0] == "ERROR" for r in rest) else "WARN"
            findings.append(Finding(
                level, "section-ref", source,
                f"(+{len(rest)} more references to sections that do not land on one "
                f"heading: lines {', '.join(str(r[1]) for r in rest)})"))


# --- #32 a tool the agent never hears of --------------------------------------------


def _tool_mention_re(prefix: str, entry: str) -> re.Pattern:
    """`<prefix>/<entry>` as a path, not as the start of a longer name.

    Nothing that continues a name may stand before it, and after it no name character and no
    dot followed by one: `tools/tasks/serve.py` names `tasks`, `tools/tasks-old` and
    `tools/tasks.py` do not, and `tools/tasks.` ending a sentence does. A slash before it is
    allowed, so `template/tools/tasks` and a link's `../../tools/tasks/` count.
    """
    return re.compile(r"(?<![\w.-])" + re.escape(f"{prefix}/{entry}") + r"(?![\w-]|\.\w)")



def check_tool_mentions(config: dict, config_path: str, scope_abs: str | None,
                        findings: list[Finding]) -> None:
    """#32 an entry of the tools folder the agent never hears of.

    A tool reaches a repository made from the template together with every other file of
    it, but the agent there reaches for a tool only when a file it loads names it — the
    rules core, a skill, a command. A tool no such file names sits unused, and nothing said
    so: the task view lay in the template for weeks before a review by hand found it
    (08.10.2026), and the same review found two more.

    The tools folder is `tool_mentions.directory`. Its entries are the first segments of
    the paths git sees below it — tracked and untracked, not ignored — so a folder and a
    file right in the folder are entries alike, and a link git ignores is none. A name
    opening on `_` or `.` is skipped, as #31 skips it: `_vendor/` is the libraries
    `tools/py` puts on the import path, not a tool.

    A mention is the path `<folder name>/<entry>` — the folder name being the last segment
    of `directory`, because the template's files write `tools/…` whether the template sits
    at a repository's root or in its `template/` folder — in the text of the files
    `include` and `exclude` name, expanded as #25 expands them. A code block counts, unlike
    in #30: a command in a code block is what the agent runs.

    `exempt` maps a path to the reason the entry needs no mention, with the bargain of #29
    and #31: an entry with a blank reason is reported and the entry checked anyway, and an
    entry that exempts nothing — no such entry, or one mentioned now — is reported, so that
    the tool losing its mention is a finding again.

    A WARN, as #31: a tool nobody mentions is a fact about the repository, and whether its
    mention belongs in the core, a skill or a command is a person's call. Skipped in
    silence when the key is absent.
    """
    cfg = config.get("tool_mentions")
    if not cfg:
        return
    cfg_abs = os.path.abspath(config_path)
    cfg_rel = rel(cfg_abs)

    def absolute(path: str) -> str:
        return os.path.abspath(os.path.join(REPO_ROOT, *path.split("/")))

    def in_scope(path: str) -> bool:
        path_abs = absolute(path)
        return scope_abs is None or _under(path_abs, scope_abs) or _under(scope_abs, path_abs)

    def config_finding(path: str | None, message: str) -> None:
        if scope_abs is None or _under(cfg_abs, scope_abs) or (path and in_scope(path)):
            findings.append(Finding("WARN", "tool-mention", cfg_rel, message))

    if not isinstance(cfg, dict):
        config_finding(None, "tool_mentions must be a mapping (directory, include, exclude, "
                             "exempt) — the check did not run")
        return
    directory = _nfc(str(cfg.get("directory") or "")).replace("\\", "/").strip("/")
    if not directory:
        config_finding(None, "tool_mentions names no `directory` — the check did not run")
        return
    if not os.path.isdir(absolute(directory)):
        config_finding(directory, f"tool_mentions.directory `{directory}` names no folder — "
                                  "the check did not run")
        return
    if not cfg.get("include"):
        config_finding(directory, "tool_mentions names no file to look for mentions in "
                                  "(`include`) — every tool would be reported, so the check did not run")
        return

    prefix = directory.rsplit("/", 1)[-1]
    names = sorted({path[len(directory) + 1:].split("/", 1)[0]
                    for path in map(_nfc, _worktree_files())
                    if path.startswith(directory + "/")})
    names = [n for n in names if not n.startswith(("_", "."))]

    text = "\n".join(read_text(absolute(f))
                     for f in sorted(_configured_files(cfg, [])))

    raw = cfg.get("exempt") or {}
    if not isinstance(raw, dict):
        config_finding(None, "tool_mentions.exempt must map a path to the reason it needs no "
                             "mention — ignored")
        raw = {}
    exempt: dict[str, str] = {}
    for path, reason in raw.items():
        written = _nfc(str(path)).replace("\\", "/").strip("/")
        if " ".join(str(reason or "").split()):
            exempt[written] = str(reason)
        else:
            config_finding(written,
                           f"`{written}` on tool_mentions.exempt has no reason — an exemption "
                           "nobody can argue with later is indistinguishable from an "
                           "oversight, so the tool is checked anyway; write the reason or "
                           "drop the entry")

    entries = set()
    for name in names:
        entry = f"{directory}/{name}"
        entries.add(entry)
        known = bool(_tool_mention_re(prefix, name).search(text))
        if entry in exempt:
            if known:
                config_finding(entry,
                               f"`{entry}` on tool_mentions.exempt is mentioned now — drop the "
                               "entry, so that the "
                               "tool losing its mention is reported again")
            continue
        if known or not in_scope(entry):
            continue
        findings.append(Finding(
            "WARN", "tool-mention", entry,
            f"`{prefix}/{name}` is named in no file the agent loads — no file "
            "tool_mentions.include names carries the path, so in a repository made from the template "
            "the agent never hears of the tool; mention it where the agent will reach for it "
            "(the rules core, a skill or a command), or list it under tool_mentions.exempt "
            "with the reason it needs no mention"))

    for path in sorted(set(exempt) - entries):
        config_finding(path,
                       f"`{path}` on tool_mentions.exempt is not an entry of `{directory}` — "
                       "drop the entry")


# --- external checks ---------------------------------------------------------
# Checks owned by the consuming repository, declared in its config and run alongside the
# core ones. The core learns nothing about what they inspect -- only how to start them and
# how to read what they print. That boundary is the point: a check that has to know a real
# scope of the consuming repo cannot live in a published template, so it lives outside it
# and is wired in here.

EXTERNAL_LEVELS = ("ERROR", "WARN")
EXTERNAL_TIMEOUT_DEFAULT = 120
# How many external checks run at once. Each is a process of its own: one after another the
# linter waited on them about 13 s a run, three at a time about 6 s (interleaved measurement,
# 15.10.2026, 14 checks). Three and not more, so the station stays responsive — the heartbeat,
# which runs the linter as one of its signals, runs three signals at once for the same reason
#. What they find is merged in the order the config declares them, whichever finished
# first.
EXTERNAL_WORKERS = 3


def _external_config_finding(label: str, config_path: str, message: str) -> Finding:
    """A declared check that cannot run is a fault in the configuration, not in the repo.

    Reported against config.yaml rather than any content file, and under a check id that
    names the entry, so broken wiring is never read as a broken document. It stays an
    ERROR all the same: a check that silently stops running protects nothing, and a repo
    that goes green because its verifier died is the failure this mechanism exists to
    prevent.
    """
    return Finding("ERROR", label + ":config", rel(os.path.abspath(config_path)), message)


def _parse_external_output(label: str, stdout: str, findings: list[Finding]) -> int:
    """Fold the check's stdout into our findings. Returns how many lines made no sense.

    The wire format is the core's own text format: level, check, path, message, separated
    by tabs. Anything else is reported once, in bulk, as a configuration problem -- output
    that cannot be read is indistinguishable from a check that found nothing.
    """
    malformed = 0
    for line in (stdout or "").splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 4 or parts[0] not in EXTERNAL_LEVELS:
            malformed += 1
            continue
        level, check, path = parts[0], parts[1].strip(), parts[2]
        message = "\t".join(parts[3:])
        findings.append(Finding(level, (label + ":" + check) if check else label,
                                path, message))
    return malformed


def _start_external(argv: list[str], timeout) -> subprocess.CompletedProcess:
    """One external check, run to its end — in a worker thread of run_external_checks."""
    return subprocess.run(
        argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=REPO_ROOT, timeout=timeout,
    )


def run_external_checks(config: dict, config_path: str, scope_abs: str | None,
                        findings: list[Finding], part: str = "all") -> int:
    """Run every declared external check and merge its findings. Returns how many ran.

    The checks run EXTERNAL_WORKERS at a time; what each one gives is merged in the order
    the config declares them, so the findings never depend on which one finished first.
    With `part` "local" (`--local`) only the entries that name a subtree within the scope run,
    with "repo" (`--repo-checks`) only those that name none: an entry with no `path` speaks
    about the whole repository.
    """
    # What to run, in the config's order: an entry that names nothing to run is its
    # finding, kept in its place; an entry outside the scope is nothing at all.
    planned: list[Finding | tuple[str, list[str], object]] = []
    for entry in config.get("external_checks") or []:
        label = str(entry.get("label") or "external")
        command = entry.get("command")
        if not command:
            planned.append(_external_config_finding(
                label, config_path, "entry declares no 'command' -- nothing to run"))
            continue
        # An entry may name the subtree it speaks about, so `lint <path>` stays scoped
        # instead of dragging in a check about a different corner of the repo.
        subtree = entry.get("path")
        if subtree and scope_abs is not None and not _within(
                os.path.join(REPO_ROOT, subtree), scope_abs):
            continue
        if (part == "local" and not subtree) or (part == "repo" and subtree):
            continue
        argv = shlex.split(command) if isinstance(command, str) else [str(a) for a in command]
        # A Python check is declared as `[tools/py, script]`, the way every script is
        # started (check #25). The entry point is a shell script, which Windows will not
        # execute without a shell, so it is not started here: the linter is already
        # running on the interpreter tools/py chose, and the check runs on that one too.
        if argv and argv[0] == INTERPRETER_ENTRY_POINT:
            argv = [sys.executable] + argv[1:]
        timeout = entry.get("timeout", EXTERNAL_TIMEOUT_DEFAULT)
        planned.append((label, argv, timeout))

    with concurrent.futures.ThreadPoolExecutor(max_workers=EXTERNAL_WORKERS) as pool:
        started = [None if isinstance(item, Finding) else pool.submit(_start_external, *item[1:])
                   for item in planned]

    ran = 0
    for item, future in zip(planned, started):
        if future is None:
            findings.append(item)
            continue
        label, argv, timeout = item
        try:
            proc = future.result()
        except OSError as exc:
            findings.append(_external_config_finding(
                label, config_path, "cannot run %r: %s" % (argv[0], exc)))
            continue
        except subprocess.TimeoutExpired:
            findings.append(_external_config_finding(
                label, config_path, "exceeded %ss and was killed" % timeout))
            continue
        ran += 1
        malformed = _parse_external_output(label, proc.stdout, findings)
        # Same exit convention as this script: 0 clean, 1 findings include an ERROR.
        # Anything else means the command itself broke rather than reporting on the repo.
        if proc.returncode not in (0, 1):
            tail = (proc.stderr or "").strip().splitlines()
            findings.append(_external_config_finding(
                label, config_path,
                "exited %s: %s" % (proc.returncode, tail[-1] if tail else "no message")))
        elif malformed:
            findings.append(_external_config_finding(
                label, config_path,
                "%d output line(s) are not LEVEL<tab>check<tab>path<tab>message" % malformed))
    return ran


# --- orchestration -----------------------------------------------------------

PARTS = ("all", "local", "repo")


def run(config: dict, scope: str | None, today: _dt.date,
        config_path: str, part: str = "all") -> list[Finding]:
    """`_run`, with the working tree listed once for all its checks and forgotten after."""
    global _LISTING_KEPT, _WORKTREE_FILES
    if part not in PARTS:
        raise ValueError(f"part {part!r}: one of {', '.join(PARTS)}")
    _LISTING_KEPT, _WORKTREE_FILES = True, None
    try:
        return _run(config, scope, today, config_path, part)
    finally:
        _LISTING_KEPT, _WORKTREE_FILES = False, None


def _run(config: dict, scope: str | None, today: _dt.date,
         config_path: str, part: str = "all") -> list[Finding]:
    """Every check (`part` "all"), or one of two parts that together make every check:
    "local" (`--local`, a scope required) — the checks of the scope itself: its entities,
    indexes, registries, the links and sizes of its files; "repo" (`--repo-checks`) — the
    checks over the whole repository (#20, #25, #27-#30, #32, #33) and the external checks with
    no `path`. A scoped run pays for the second part whatever its scope — more than a minute —
    so the synchronisation's check after settling a conflict runs the first part per folder and
    the second once (tools/sync-episode/episode.py, `check`)."""
    mine, repo = part != "repo", part != "local"
    findings: list[Finding] = []
    scope_abs = os.path.abspath(scope) if scope else None
    global SCANNED, EXTERNAL_RAN, LAYOUT
    SCANNED = 0
    EXTERNAL_RAN = 0
    if text_length_module() is not None:
        text_length_module().forget()      # a long-lived process reads the settings and the baseline anew

    # The task contract first: one the tools cannot use is one ERROR, and the checks that read
    # it run as for a contract that cannot be read. Its field validators are imported here, at
    # the start, so a broken one shows even when no task carries its field (the generator
    # imports them only at the first header it judges).
    tcfg = config.get("task_registry")
    if tcfg and tcfg.get("field_validators"):
        th = task_header_module(findings)
        if th is not None:
            try:
                th.load_validators(tcfg)
            except th.ContractError as exc:
                config = {**config, "task_registry": None,
                          CONTRACT_ERROR_KEY: (tcfg.get("schema") or "task_registry.schema", str(exc))}
    if config.get(CONTRACT_ERROR_KEY):
        contract_finding(*config[CONTRACT_ERROR_KEY], findings)

    # The Markdown parser before the checks that read through it: one ERROR naming its path,
    # and those checks left out, rather than a run that passes them unread. Reported in
    # every run, scoped ones included, as an unreadable layout is below.
    try:
        sections_module()
        markdown = True
    except ParserUnavailable as exc:
        markdown = False
        findings.append(Finding("ERROR", "markdown-parser", rel(os.path.abspath(SECTIONS_PATH)),
                                f"{exc} — checks #22, #26 and #30 read Markdown through it "
                                "and were not run"))

    layout_findings, LAYOUT = apply_layout(config)
    if LAYOUT is None:
        # The layout could not be read at all: no department is checked, whatever the
        # scope. Reported in every run, scoped ones included — /sa-close-session lints one
        # entity, and a scope filter would turn this back into the silence it replaces.
        findings += layout_findings
    elif mine:
        findings += [f for f in layout_findings
                     if scope_abs is None or _within(os.path.join(REPO_ROOT, f.path), scope_abs)]

    all_entities: list[str] = []
    for root_cfg in config["scan_roots"]:
        entities = discover_entities(root_cfg)
        all_entities += entities
        # index check runs at root level (needs the full entity list)
        if mine and (scope_abs is None or _within(os.path.join(REPO_ROOT, root_cfg["path"]), scope_abs)):
            check_index(root_cfg, entities, findings)
        for entity in entities:
            if not mine or (scope_abs is not None and not _within(entity, scope_abs)):
                continue
            SCANNED += 1
            check_entity(entity, root_cfg, config, today, findings)

    # Entities found by name rather than under a scope — the company. Every check an
    # entity of a scope gets, except #2: it is nobody's child, so no index owes it a row.
    # Joins `all_entities`, so #24 holds its name against every other entity's.
    known = {os.path.abspath(e) for e in all_entities}
    for entity_cfg in config.get("single_entities") or []:
        entity = os.path.join(REPO_ROOT, entity_cfg["path"])
        if os.path.abspath(entity) in known or not os.path.isdir(entity):
            continue
        all_entities.append(entity)
        if not mine or (scope_abs is not None and not _within(entity, scope_abs)):
            continue
        SCANNED += 1
        check_entity(entity, entity_cfg, config, today, findings)

    if mine:
        for root_cfg in config.get("file_scopes", []):
            if scope_abs is None or _within(os.path.join(REPO_ROOT, root_cfg["path"]), scope_abs):
                check_index_files(root_cfg, findings)

        # An empty scope has no entity for the loops above to visit, so #31 runs once over
        # every declaration — the config's and the task contract's alike.
        check_empty_scopes(config, config_path, scope_abs, LAYOUT, findings)

        # A name collision is a property of the whole repository, so it is decided over every
        # entity and reported only where the run was scoped.
        names: list[Finding] = []
        check_entity_names(all_entities, names)
        findings += [f for f in names
                     if scope_abs is None or _within(os.path.join(REPO_ROOT, f.path), scope_abs)]

        tcfg = config.get("task_registry")
        if tcfg and (scope_abs is None or _within(os.path.join(REPO_ROOT, tcfg["registry_path"]), scope_abs)):
            check_task_registry(config, today, findings)
            # Task files are where a pasted address would land first: they are the thing an
            # agent quotes by identifier in every session.
            check_loopback_task_url(os.path.join(REPO_ROOT, tcfg["registry_path"]), tcfg, findings)

        # Indexes live at scope roots and nested inside entities alike, so #22 runs once
        # over every declared directory rather than per entity.
        if markdown:
            check_index_log(config, scope_abs, findings)

        # Same shape as #22, for the same reason: a `data/` directory sits inside an entity,
        # but the field is scoped by directory name rather than by entity, so the walk runs
        # once over the declared scopes instead of once per entity.
        check_verified_shape(config, scope_abs, findings)

        # A block "do uzgodnienia" can land in any scanned Markdown file, so #36 walks the
        # scanned trees once, as #23 does.
        check_pending_agreement(config, scope_abs, findings)

        # Links are read within the scope (relink scans only its files), so #19 runs in a
        # `--local` run too.
        check_dead_links(scope_abs, findings)

        # A file's own size, its titles and the size of a rules file are judged file by file and
        # reported where the file lies, so a `--local` run keeps them: a settled conflict that joins
        # both sides' rows can push a file over its limit.
        # A rules file sits anywhere — the root, a department, a tool's own directory — so #26
        # runs once over the whole tree rather than per entity.
        if markdown:
            check_rules_size(config, config_path, scope_abs, findings)

        # Titles and descriptions the system writes stay within the length standard; it
        # reads the tracked files rather than walking the entities, as #26 and #32 do.
        check_text_length(config, scope_abs, findings)

        # The size of the files an agent reads: a limit per kind of file, and the way to clean
        # up after it; reads the tracked files, as #26 does.
        check_file_size(config, scope_abs, findings)

    if repo:
        # Rules, skills, commands, hooks and tool settings live outside the entities as much
        # as inside them, so #25 reads the files its config names rather than walking scopes.
        check_interpreter_by_name(config, scope_abs, all_entities, findings)

        # Code sits outside the entities as much as inside them, and what #33 asks of a file
        # does not depend on where it is, so it reads the Python files git can see.
        check_subprocess_encoding(config, scope_abs, findings)

        # A station example file sits beside its tool, wherever that tool is, and a tool's
        # code sits outside the entities as much as inside them — so #28 runs over the whole
        # tree, as #26 does, and #29 over the files its config names, as #25 does.
        check_station_example(config, config_path, scope_abs, findings)
        check_identifier_in_code(config, config_path, scope_abs, all_entities, findings)

        # References to sections stand in rules, skills and roles, inside entities and outside
        # them, so #30 reads the files its config names, as #25 does.
        if markdown:
            check_section_refs(config, scope_abs, all_entities, findings)

        # A tool is mentioned in rules, skills and commands, which lie outside the tools folder,
        # so #32 runs once over the folder rather than per entity.
        check_tool_mentions(config, config_path, scope_abs, findings)

        # Same reason as #19: reachability is a property of the whole graph, not of an entity.
        graph_state = check_orphans(config, config_path, scope_abs, findings)
        # #27 reads the graph #20 just built: one walk of the base, not two.
        check_dead_code_paths(graph_state, scope_abs, findings)

    EXTERNAL_RAN = run_external_checks(config, config_path, scope_abs, findings, part)

    findings.sort(key=lambda f: (f.level != "ERROR", f.check, f.path))
    return findings


def check_entity(entity: str, root_cfg: dict, config: dict, today: _dt.date,
                 findings: list[Finding]) -> None:
    """Every per-entity check, for one entity — of a scope, or a single entity.

    One list, so an entity found by name (the company) cannot drift from the checks an
    entity found under a root gets. #2 is not here: it is decided per scope, over the
    whole list of its entities.
    """
    check_structure(entity, root_cfg, findings)
    check_catalog(entity, config, findings)
    check_catalog_row_length(entity, config, findings)
    check_names(entity, config, findings)
    check_comm_in_deliverables(entity, config, findings)
    check_status_size(entity, config, findings)
    check_status_closed_rows(entity, config, findings)
    check_status_row_length(entity, config, findings)
    check_freshness(entity, config, today, findings)
    check_inbox(entity, findings)
    check_extraction(entity, config, findings)
    check_manual_tasks(entity, config, findings)
    check_loopback_task_url(entity, config.get("task_registry") or {}, findings)
    check_entity_tasks(entity, config, today, findings)


def _within(entity: str, scope_abs: str) -> bool:
    """True when entity is inside scope, or scope is inside entity (root selected)."""
    e = os.path.abspath(entity)
    return e.startswith(scope_abs) or scope_abs.startswith(e)


def _under(path_abs: str, scope_abs: str) -> bool:
    """True when path is the scope itself or sits beneath it, by path component.

    `startswith` on the raw strings would answer yes for a sibling whose name merely
    begins with the scope's — `PROJECT` selecting `PROJECT-OLD` — and a scoped run
    that reports findings from outside its scope is worse than one that reports none.
    """
    return path_abs == scope_abs or path_abs.startswith(scope_abs + os.sep)


def emit(findings: list[Finding], as_json: bool) -> None:
    errors = sum(1 for f in findings if f.level == "ERROR")
    warns = len(findings) - errors
    if as_json:
        print(json.dumps({
            "summary": {"errors": errors, "warnings": warns, "total": len(findings)},
            "findings": [asdict(f) for f in findings],
        }, ensure_ascii=False, indent=2))
        return
    for f in findings:
        print(f.as_line())
    # The entity count is the point of this line, not decoration. A clean repo prints no
    # findings, which on its own is indistinguishable from a config that matched nothing
    # and scanned zero entities — the failure mode this tool is least able to notice.
    external = f", {EXTERNAL_RAN} external check(s)" if EXTERNAL_RAN else ""
    print(f"\n{len(findings)} findings: {errors} ERROR, {warns} WARN "
          f"({SCANNED} entities scanned{external})", file=sys.stderr)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Deterministic context/ consistency lint.")
    ap.add_argument("path", nargs="?", default=None, help="limit scan to a subtree")
    ap.add_argument("--json", action="store_true", help="emit findings as JSON")
    ap.add_argument("--config", default=DEFAULT_CONFIG, help="path to config.yaml")
    ap.add_argument("--root", default=None,
                    help="repository root (default: git toplevel, else cwd)")
    part = ap.add_mutually_exclusive_group()
    part.add_argument("--local", action="store_true",
                      help="only the checks of the scope itself, without the checks over the whole "
                           "repository and the external checks that name no path (needs a path)")
    part.add_argument("--repo-checks", action="store_true",
                      help="only what --local leaves out: the checks over the whole repository and "
                           "the external checks that name no path")
    args = ap.parse_args(argv)
    if args.local and not args.path:
        ap.error("--local needs a path")

    global REPO_ROOT
    REPO_ROOT = os.path.abspath(args.root) if args.root else default_root()

    # Windows consoles default to a legacy codepage that mangles Polish output;
    # force UTF-8 so findings stay readable and parsable downstream.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    config = load_config(args.config)
    today = _dt.date.today()
    findings = run(config, args.path, today, args.config,
                   part="local" if args.local else "repo" if args.repo_checks else "all")
    emit(findings, args.json)
    return 1 if any(f.level == "ERROR" for f in findings) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
