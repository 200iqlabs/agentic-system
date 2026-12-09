#!/usr/bin/env python3
"""context-graph — the explicit link graph of a Markdown knowledge base.

Answers the question no index answers: *what connects to this file*. The four indexes a
knowledge base keeps (`_index.md`, `catalog.md`, `status.md`, the task registry) all
describe containment — what is inside what. An edge written in prose describes a relation,
and nothing reads those edges back, so an edge dies silently the first time a file moves.

Read-only with respect to the knowledge base. Everything it writes goes to the state
directory named in the config, which the repository is expected to ignore.

What counts as a link, and where a link resolves, is NOT decided here — it is read from
`relink.py`, the tool that repairs what this one reports. One definition, three readers
(relink, lint check #19, this): a second implementation would drift, and the dead-link
count appears in two places at once (the session line and the linter), where two numbers
for one thing is the failure this knowledge base is organised against. What is added on
top is only what relink has no reason to have: traversal over configured scopes, a cache
keyed by content hash, and the query commands.

The second kind of edge — a path into the knowledge base written in the code of a script —
is defined the same way, by a module this one only reads: `code_paths.py`, beside it. A
dead link misleads a reader; a dead path in code stops the tool, and before it nothing
read those paths back.

Usage:
    tools/py <path-to>/graph.py links <file> [--config CONFIG]
    tools/py <path-to>/graph.py orphans | bridges | map
    tools/py <path-to>/graph.py stats [--line]
    tools/py <path-to>/graph.py report

Exit code: 0, except 2 on a usage error or a broken installation — a config that exists and
will not parse, a `relink.py` that will not load. The state of the knowledge base — orphans,
dead links — is the content of the answer and never a failure of the run; not being able to
answer at all is, because the caller that silences stderr reads only the code, and 0 there
leaves a stale graph standing without a word.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time


class ConfigError(Exception):
    """A config that exists and cannot be used — a different thing from no config at all.

    No config means this repository has no graph, and the answer to that is silence. A
    config that will not parse means somebody configured one and it is broken, and
    answering that with silence would report a healthy repository: the pre-commit block
    would read exit 0, say nothing, and leave the graph stale without a word.
    """


def _yaml():
    """PyYAML, imported only when something actually has to be parsed.

    The status line is global — it runs in repositories that have never heard of this
    tool, and there the contract is empty output and exit 0. A dependency check at import
    time would print an installation hint in every one of them, which is exactly the
    noise the empty-output contract exists to prevent. So the dependency is owed by a
    repository that has a config to read, and by no other.
    """
    try:
        import yaml
    except ImportError as exc:
        raise ConfigError("missing dependency PyYAML — the script was started without "
                          "tools/py, which falls back to the copy bundled in "
                          "tools/_vendor/; run it as `tools/py tools/context-graph/graph.py "
                          "...`, or install PyYAML: pip install pyyaml") from exc
    return yaml


# Console encoding: a Windows console defaults to a legacy codepage. Replace rather than
# raise — a mangled character is cosmetic, a traceback in a status line is not.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DEFAULT_CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml")
# relink.py owns the definition of a link. Loaded by path: the two tools sit in sibling
# directories of the template, not in a package — the same arrangement lint.py uses.
RELINK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                           "tasks", "relink.py")
# layout.py owns where entities live — departments, their projects and collections —
# and the linter and the task generator read the same module. Same sibling arrangement.
LAYOUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                           "tasks", "layout.py")
# code_paths.py owns the definition of a path written in code, the way relink owns the
# definition of a link. Same sibling arrangement, loaded by path.
CODE_PATHS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "code_paths.py")
# The catalog generator owns which subdirectories a catalog over its size writes as one row
# (`fold_of` in its core) and which files each such row stands for (`scope_files`); the
# linter's check #1 asks the same module. Same sibling arrangement, loaded by path.
CATALOG_CORE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                                 "catalog", "catalog_core.py")
# 3: the cache carries paths extracted from code, and the published counts carry them too.
CACHE_VERSION = 3
# Every edge carries its type, so that a second source of edges is an addition rather than
# a rewrite of everything that reads the graph. There are two, and they are different
# strengths of dependency: a dead `link` misleads whoever follows it, a dead
# `path-reference` stops the script that opens it.
EDGE_LINK = "link"
EDGE_CODE = "path-reference"
LOCK_NAME = "building.lock"
# Publishing is a second, much shorter claim, and a separate one on purpose: a build that
# takes no build lock (an ordinary `map`, or the linter) still has to publish safely.
PUBLISH_LOCK_NAME = "publishing.lock"
# How long a publish waits for the one in front of it, and how long a held publish claim
# may stand before it is assumed dead. A publish is one JSON write over a file already in
# memory, so seconds are generous; the wait is bounded because the numbers still go out
# either way.
PUBLISH_WAIT = 2.0
PUBLISH_STALE = 30.0
# Where state goes when a config does not say. Needed on one path where the config is
# exactly what could not be read — the detached build still owes its lock back.
DEFAULT_STATE_DIR = ".graph"
# How old a published graph may be before the one-line form starts a rebuild behind it.
# Overridden by `thresholds.line_max_age_seconds`; a default is needed because the line
# also runs against a config that predates the key.
DEFAULT_LINE_MAX_AGE = 60
ABSENT_LINE = "context: no graph yet — building in the background"


def write_json(path: str, payload, **dump) -> None:
    """Write via a temporary file in the same directory, then rename over the target.

    The build can be running in a process the caller is only waiting on, so a reader may
    look at exactly the wrong moment. A rename is atomic; a half-written cache read as
    complete would be a wrong answer that persists until something changes.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False, **dump)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --- the repository ----------------------------------------------------------

# Windows gives a console to any console application started by a process that has none.
# The build below is started without one deliberately (`start_background_build`), so every
# `git` call it makes was opening a window: on a host whose default terminal is Windows
# Terminal, a tab per call, taking focus off whatever was being typed, and now and then
# printing `error 2147942632 (0x800700e8)` when the handoff met stdio already closed. The
# same happens to the status line whenever its own process was started windowless. One
# flag on every spawn is the whole fix — measured: with it the child reports no console
# window at all, and git still answers normally.
#
# An empty mapping on POSIX rather than `creationflags=0`: subprocess rejects the argument
# there outright. relink.py carries the same two lines, because either tool runs when the
# other is absent and neither may import the constant from the other.
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}


def repo_root(explicit: str | None) -> str:
    if explicit:
        return os.path.abspath(explicit)
    out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, encoding="utf-8", **NO_WINDOW)
    return out.stdout.strip() if out.returncode == 0 else os.getcwd()


def load_relink():
    """relink.py as a module, or None when it will not load — for any reason at all.

    Deliberately not the three exception types an import usually fails with. Executing a
    module runs its top level, and what that raises is unbounded: a syntax error, a
    `ValueError` from a constant computed at import, anything a future edit introduces.
    Naming a few types means the rest leave as a traceback and exit 1 — while the caller
    documents exit 2 for an installation that cannot be used, and the pre-commit block
    reads that code. The linter's loader for this file already catches everything, for
    the same reason.
    """
    try:
        spec = importlib.util.spec_from_file_location("context_graph_relink", RELINK_PATH)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module          # dataclasses look themselves up here
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


def load_code_paths():
    """code_paths.py as a module, or None when it will not load — for any reason at all.

    Treated exactly like relink.py: it is the definition of one kind of edge, so without
    it there is no graph to build, and building one anyway would publish counts in which
    every dependency written in code is missing without a word.
    """
    try:
        spec = importlib.util.spec_from_file_location("context_graph_code_paths",
                                                      CODE_PATHS_PATH)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    except Exception:
        return None


def relink_fingerprint() -> str:
    """A hash of the two definitions the cache was extracted by, stored alongside it.

    The cache holds link targets extracted by relink's rules and paths extracted from code
    by code_paths' rules, keyed by the hash of the file they came from. That is sound only
    while the rules themselves hold still: change how relink masks code spans, or how a
    path in code is told from the prefix of one, and every unchanged file keeps serving
    its old answer — a graph quietly disagreeing with the check that shares its
    definition, until something happens to touch every file in the base. The fingerprint
    turns that into a one-off full rebuild, which is what it should have been. The name
    predates the second definition, and so does the cache key it is stored under.
    """
    digest = hashlib.sha256()
    for path in (RELINK_PATH, CODE_PATHS_PATH):
        try:
            with open(path, "rb") as fh:
                digest.update(fh.read())
        except OSError:
            digest.update(b"\0unknown")
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def config_fingerprint(config: dict, root: str, config_path: str | None) -> str:
    """A hash of the files that decide what the published counts mean.

    The cache is keyed by the content of each knowledge file, which answers "did this
    file change" and nothing else. Which files are looked at in the first place, where an
    entity begins, what exempts a subtree from being called an orphan — all of that comes
    from the config, and from the linter's config behind it. Change either and every
    number in the published graph can move without one knowledge file having changed, so
    a state written before the edit would keep being served as current.

    The bytes of the two files are hashed rather than the settings parsed out of them:
    this is read on the render path, where a YAML parse per draw is a cost nobody agreed
    to, and where the parse would also have to report a config it could not read. Hashing
    bytes is stricter than it needs to be — a reworded comment invalidates too — and that
    errs the right way: the line still prints instantly, it just rebuilds behind itself.
    """
    digest = hashlib.sha256()
    lint_config = config.get("lint_config")
    for path in (config_path,
                 os.path.join(root, lint_config) if lint_config else None):
        if path is None:
            digest.update(b"\0none")
            continue
        try:
            with open(path, "rb") as fh:
                digest.update(fh.read())
        except OSError:
            digest.update(b"\0unreadable")
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def load_config(path: str) -> dict | None:
    """The config, or None when there is none. `ConfigError` when there is one and it is broken.

    None is not an error: this tool ships inside a template that lands in repositories
    which have not configured it, and a status line is global. No config means no graph
    means say nothing.

    A file that exists and does not parse is the opposite case, and used to come back as
    the same `None` — so a typo in the YAML read as "this repository has no graph", the
    run ended 0, and the graph stayed as stale as it was, silently. Absence is answered
    by the path not existing; anything else is reported.
    """
    if not os.path.exists(path):
        return None
    yaml = _yaml()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            config = yaml.safe_load(fh)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        # `UnicodeError` alongside the other two: the file is opened as UTF-8, so a config
        # saved in a legacy codepage raises `UnicodeDecodeError`, which is neither an
        # `OSError` nor a YAML error. Uncaught it left a traceback where the documented
        # answer is one line naming the config — and in a status line, on a render path.
        raise ConfigError(f"{path} could not be read ({exc.__class__.__name__})") from exc
    if not isinstance(config, dict):
        raise ConfigError(f"{path} does not hold a mapping of settings")
    return config


def resolve_rules(config: dict, root: str) -> dict:
    """Scope boundaries and the orphan exemption rule.

    Both are already declared by the linter's config in a repository that has one, so
    this reads them from there rather than asking for a second copy that would drift —
    the same borrowing the linter itself does for the task-registry contract. A
    standalone config may declare them inline instead.
    """
    rules = {
        "self_index_marker": config.get("self_index_marker", "_index.md"),
        "exclude_dirs": list(config.get("exclude_dirs", [])),
        "entity_scopes": list(config.get("entity_scopes", [])),
        # Entities found by name rather than under a scope — the company the task
        # contract names. Each is one entity root, never a scope: its children are files.
        "entities": list(config.get("entities", [])),
        "structural_files": list(config.get("structural_files", [])),
    }
    lint_config = config.get("lint_config")
    if not lint_config:
        return rules
    try:
        lint = load_config(os.path.join(root, lint_config))
    except ConfigError:
        lint = None
    if lint is None:
        sys.stderr.write(
            f"context-graph: lint_config not readable ({lint_config}) — "
            "falling back to the rules declared in this config\n"
        )
        return rules
    # `is not None`, not truthiness: a config that deliberately excludes nothing declares
    # an empty list, and reading that as "unset" would silently restore the fallback —
    # the linter and this tool would then disagree about the very rule they share.
    if lint.get("self_index_marker") is not None:
        rules["self_index_marker"] = lint["self_index_marker"]
    if lint.get("catalog_exclude_dirs") is not None:
        rules["exclude_dirs"] = list(lint["catalog_exclude_dirs"])
    if lint.get("scan_roots") is not None:
        rules["entity_scopes"] = [r["path"] for r in lint["scan_roots"] if r.get("path")]
    if lint.get("structural_files") is not None:
        rules["structural_files"] = list(lint["structural_files"])
    add_layout(rules, lint, root)
    return rules


def add_layout(rules: dict, lint: dict, root: str) -> None:
    """Scopes the task contract's layout declares beyond the linter's written ones.

    A department's projects and collections are entity scopes exactly like the roots the
    linter's config names, and the directories holding departments are trees whose files
    are nodes. Both come from layout.py — the module the linter expands its own scopes
    with — so `orphans` and check #20 still answer from one definition. The company, when
    the contract names one, is an entity of its own (`entities`): its anchors are reached
    by name like any entity's, and its tree is one of the layout's top-level directories.
    """
    reg = lint.get("task_registry") or {}
    if not reg.get("schema"):
        return
    try:
        spec = importlib.util.spec_from_file_location("context_graph_layout", LAYOUT_PATH)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        schema = load_config(os.path.join(root, reg["schema"])) or {}
        from pathlib import Path
        lay = module.load(Path(root), schema)
    except Exception as exc:  # noqa: BLE001 — a status line must not die on this
        sys.stderr.write(f"context-graph: layout not read ({exc.__class__.__name__}) — "
                         "departments are not in the graph\n")
        return

    def rel(path) -> str:
        return os.path.relpath(str(path), root).replace(os.sep, "/")

    scopes = rules["entity_scopes"]
    for c in lay.containers():
        if c.shape == "folder" and c.kind != "departments" and rel(c.path) not in scopes:
            scopes.append(rel(c.path))
    for r in lay.department_roots:
        if rel(r) not in scopes:
            scopes.append(rel(r))
    company = lay.company_entity()
    if company is not None and rel(company) not in rules["entities"]:
        rules["entities"].append(rel(company))
    rules["layout_roots"] = [rel(b) for b in lay.search_bases()]
    # The file listing each container's entities. For most it is `<scope>/_index.md`,
    # which the scope rule in exempt() already covers; a department's projects are listed
    # by the department's own `_index.md`, one level up, and the Index Protocol reaches
    # that file by name just the same.
    rules["scope_indexes"] = sorted({rel(c.index) for c in lay.containers()})
    # A collection's anchor file is an entity's card, as `project.md` is: the declaration names it.
    rules["structural_files"] = list(dict.fromkeys(
        [*rules.get("structural_files", []), *(c.anchor for c in lay.containers() if c.anchor)]))


# --- the file set ------------------------------------------------------------

def node_roots(config: dict, rules: dict) -> list[str]:
    """The configured trees, plus every top-level directory the layout keeps entities in.

    Without the second half a repository that moves its knowledge into `departments/`
    would find that the graph still walks `context/` alone, and every moved file would
    silently stop being a node — no orphans, no dead links, nothing reported.
    """
    roots = list(config.get("scan_roots", []))
    for r in rules.get("layout_roots", []):
        if not any(r == x or r.startswith(x.rstrip("/") + "/") for x in roots):
            roots.append(r)
    return roots


def walk_markdown(root: str, roots: list[str]) -> list[str]:
    """Every visible `.md` file under the given roots, as the working tree has it now.

    Visible means: nothing whose own name, or the name of a directory it sits in below a
    root, starts with a dot. That is not a stray optimisation — this tool's own state
    directory lives under a root by default, and a hidden directory under a knowledge
    root is where tooling keeps its workings, not where the knowledge is. Excluding the
    state directory by name instead would need the config down here and would still walk
    every other hidden tree. A root may itself be hidden and is walked: it was named on
    purpose, which is the difference.

    Deliberately not `git ls-files`: that reads the **index**, so staging a newly created
    file would change what the graph — and therefore the linter's orphan check — reports,
    for content that did not change, and a deletion not yet staged would keep a file in
    the list that is no longer on disk. The linter's contract is that its result does not
    depend on what happens to be staged, and a walk is the only source of truth that can
    honour both that and "the answer describes the working tree".
    """
    found = []
    for base in roots:
        start = os.path.join(root, base)
        # A root may name one file. The rule file at the repository root is the clearest
        # case: it points into the knowledge base constantly, and nothing else would
        # bring it in.
        if os.path.isfile(start) and base.endswith(".md"):
            found.append(base.replace(os.sep, "/"))
            continue
        if not os.path.isdir(start):
            continue
        for dirpath, dirnames, filenames in os.walk(start):
            dirnames[:] = sorted(d for d in dirnames
                                 if d != ".git" and not d.startswith("."))
            for name in sorted(filenames):
                if name.endswith(".md") and not name.startswith("."):
                    rel = os.path.relpath(os.path.join(dirpath, name), root)
                    found.append(rel.replace(os.sep, "/"))
    return sorted(set(found))


def skipped(relink, rel: str, built: set) -> bool:
    """Files neither tool treats as a document with links of its own.

    A template's links resolve only once it is copied to where it will live; build output
    is rewritten from its source over any repair, so the source is what gets checked.
    relink draws both lines already, and drawing them differently here is what would make
    the two disagree.
    """
    return relink.is_template(rel) or rel in built


def untracked_markdown(root: str) -> set[str]:
    return untracked(root, ("*.md",))


def untracked(root: str, patterns) -> set[str]:
    """New files git can already see: on disk, not ignored, not yet added.

    `git ls-files` reads the **index**, so a file written and not yet added is missing
    from it and appears the instant it is staged. Every set derived from it inherits
    that: reachability would answer differently for a working tree that did not change,
    which is the one thing the linter's determinism contract rules out. Asking git for
    what it calls "others" closes the gap — before `git add` the file is here, after it
    is in the tracked set, and the union is the same either way. One extra call, and it
    honours `.gitignore`, so a vendored directory full of Markdown never enters.
    """
    out = subprocess.run(["git", "-C", root, "ls-files", "--others",
                          "--exclude-standard", "-z", "--", *patterns],
                         capture_output=True, encoding="utf-8",
                         errors="surrogateescape", **NO_WINDOW)
    if out.returncode != 0:
        return set()                  # not a git checkout: the walk is all there is
    return {p for p in out.stdout.split("\0") if p}


def list_nodes(relink, root: str, found: list[str], tracked: set,
               built: set) -> list[str]:
    """The knowledge files, out of one walk of the scan roots already done.

    The walk is passed in rather than repeated here: the caller needs the same list to
    ask git about build output, and walking a base of this size costs about four tenths
    of a second — spent twice per command, on a path the pre-commit hook and every lint
    run go through.

    The predicate for ignoring is "git tracks it, or git is not told to ignore it" — a
    tracked file cannot be ignored, so only the remainder is worth asking about. That is
    not merely an optimisation: asking about all 8 000 walked files costs over two seconds
    and answers "none ignored" every time, on a command a status line runs every turn. The
    tracked set is used to skip the question, never to decide what is a node, so what
    happens to be staged still cannot change the answer.

    Membership in a git listing is deliberately not the test, and the reason is a
    measurement: 28 files under a directory with a non-ASCII name came back from
    `ls-files` spelled in a different encoding than the walk produced, so a node set
    defined as "what git listed" silently lost them. Existence is a fact about the disk;
    git is asked only the question the disk cannot answer, which is what it ignores.
    """
    if not found:
        return []
    unknown = {rel for rel in found if rel not in tracked}
    ignored = relink.ignored(root, unknown) if unknown else set()
    return [rel for rel in found
            if rel not in ignored and not skipped(relink, rel, built)]


def list_sources(relink, visible: set, built: set) -> list[str]:
    """Every file whose links can reach a node — the set relink scans, read git's way.

    Not a configured list of directories. That was tried and it is the wrong shape: any
    such list is a guess at where links live, and on a real base a carefully written one
    still missed 189 files relink reads — generated analyses, editor configuration,
    presentation sources. Every one of those is a place a dead link can hide from the
    graph while the linter reports it, which is precisely the disagreement the shared
    definition exists to rule out. Asking "what does relink scan" has no such gap by
    construction.

    Read from everything git can see rather than from the index alone, for the reason
    `untracked_markdown` gives: a new skill pointing into the base makes its target
    reachable the moment it is written, and `git add` must not be what decides whether
    the orphan check agrees. Dead links are the other way round and stay keyed on the
    index — see `reportable`, which has to match a count the linter prints beside this
    one.
    """
    return sorted(rel for rel in visible
                  if rel.endswith(".md") and not relink.sealed(rel)
                  and not skipped(relink, rel, built))


def list_code_sources(code_paths, relink, candidates: list[str], built: set) -> list[str]:
    """Every code file whose paths can reach the knowledge base — read git's way, too.

    Not `tools/` and nothing else, for the reason `list_sources` gives about Markdown: a
    list of directories is a guess at where the code lives, and the first guess on the
    repository this landed in would have missed the scripts a department carries in its
    own folder since the day it moved. Every code file git can see, then, minus three
    kinds that describe something other than this tree: material put down (a record of the
    day), build output (checked in its source), and tests — a fixture builds a synthetic
    tree in a temporary directory, and its paths describe that tree.
    """
    return sorted(rel for rel in candidates
                  if not relink.sealed(rel) and rel not in built
                  and not code_paths.is_test(rel))


def file_hash(root: str, rel: str) -> str | None:
    try:
        with open(os.path.join(root, rel), "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


# --- extraction (cached per file, keyed by content) --------------------------

def extract(relink, root: str, rel: str) -> list:
    """Every checkable link target in one file, as written.

    Deliberately stops short of asking whether the target exists: existence depends on
    *other* files, which change without changing this one, so caching a resolved answer
    against this file's hash would go stale without any signal. What is cached is what
    the file itself determines — where each target points and how it may be read.
    """
    text = relink.read(root, rel)
    if text is None:
        return []
    targets = []
    for line, _start, _end, target in relink.iter_targets(text):
        path = relink.local_path(target)
        if path is None:                  # a URL, a bare anchor, a placeholder
            continue
        readings = relink.readings(rel, path)
        if not readings:                  # leaves the repository: not checkable here
            continue
        targets.append([line, target, path, readings])
    return targets


def extract_code(code_paths, root: str, rel: str, roots: list[str]) -> list:
    """Every path into the knowledge base written in one code file, as written.

    Cached against the file's hash for the same reason `extract` is: whether a path
    exists depends on other files, where it points depends on this one alone.
    """
    try:
        with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    return code_paths.extract(text, rel, roots)


def refresh(relink, root: str, sources: list[str], state_dir: str, rebuild: bool,
            persist: bool = True, code_paths=None, code_sources: list[str] = (),
            roots: list[str] = ()) -> dict:
    """Re-extract only the files whose content changed since the last run.

    `persist=False` still reads the cache — it is just not allowed to update it.
    The linter asks in that mode: its whole value rests on being read-only, and a
    check that wrote something on the way to its answer would make a clean run mean
    two different things.

    Code files are cached beside the Markdown ones, under the same content hash, with one
    difference: which paths are worth extracting from code depends on which directories
    are the knowledge base, so those entries are kept only while the roots they were read
    against are the roots now. A Markdown link is extracted whatever it points at.
    """
    cache_path = os.path.join(state_dir, "cache.json")
    fingerprint = relink_fingerprint()
    roots = sorted(roots)
    cached, cached_code = {}, {}
    if not rebuild:
        try:
            with open(cache_path, "r", encoding="utf-8") as fh:
                blob = json.load(fh)
            if (blob.get("version") == CACHE_VERSION
                    and blob.get("relink") == fingerprint):
                cached = blob.get("files", {})
                if blob.get("roots") == roots:
                    cached_code = blob.get("code", {})
        except (OSError, ValueError):
            cached, cached_code = {}, {}
    files, code, recomputed = {}, {}, 0
    for rel in sources:
        digest = file_hash(root, rel)
        if digest is None:
            continue
        hit = cached.get(rel)
        if hit and hit.get("hash") == digest:
            files[rel] = hit
            continue
        files[rel] = {"hash": digest, "targets": extract(relink, root, rel)}
        recomputed += 1
    for rel in code_sources:
        digest = file_hash(root, rel)
        if digest is None:
            continue
        hit = cached_code.get(rel)
        if hit and hit.get("hash") == digest:
            code[rel] = hit
            continue
        code[rel] = {"hash": digest, "paths": extract_code(code_paths, root, rel, roots)}
        recomputed += 1
    if persist:
        write_json(cache_path,
                   {"version": CACHE_VERSION, "relink": fingerprint, "files": files,
                    "roots": roots, "code": code},
                   sort_keys=True, separators=(",", ":"))
    return {"files": files, "code": code, "recomputed": recomputed}


# --- resolution --------------------------------------------------------------

def resolve(relink, root: str, nodes: list[str], sources: list[str],
            files: dict, tracked: set) -> dict:
    """Turn cached targets into edges and dead links against the tree as it is now.

    Sources and nodes are two different sets on purpose. A node is a knowledge file — the
    thing that can be reported as unreachable. A source is anything whose links count as
    a way of reaching one, which includes files that are not knowledge themselves: a
    skill or a tool document pointing into the base makes its target reachable, and
    calling that target an orphan would simply be false.

    Material put down is scanned and carries no edges, which is one set doing two jobs
    rather than an inconsistency. A link inside an archived file still has to be *looked
    at*: that is the set the repair tool scans, and the two dead-link counts are printed
    side by side. But it must not make its target reachable, because a file nobody reads
    by default is not a way anybody gets anywhere. Left as an edge it would quietly
    answer "something points here" for a file whose only mention is in last quarter's raw
    export — precisely the orphan the check exists to surface.

    The line is `put_down`, not `sealed`: an archived task and an aged-out status row are
    unread by exactly the same rule as a sealed directory, and drawing the line at sealed
    alone let them go on making their targets reachable.
    """
    node_set = set(nodes)
    seen: dict[str, bool] = {}

    def exists(rel: str) -> bool:
        hit = seen.get(rel)
        if hit is None:
            hit = seen[rel] = os.path.exists(os.path.join(root, rel))
        return hit

    out: dict[str, list] = {}
    inbound: dict[str, list] = {}
    dead_candidates = []
    for rel in sources:
        record = files.get(rel)
        if not record:
            continue
        reaches = not put_down(relink, rel)
        for line, target, path, readings in record["targets"]:
            hit = next((r for r in readings if exists(r)), None)
            if hit is None:
                dead_candidates.append((rel, line, target, path, readings))
                continue
            if reaches and hit.endswith(".md") and hit in node_set and hit != rel:
                out.setdefault(rel, []).append((hit, line, EDGE_LINK))
                inbound.setdefault(hit, []).append((rel, line, EDGE_LINK))
    # A target git is told to ignore exists on the station that produced it and nowhere
    # else, so its absence here does not make the link dead. relink asks git the same
    # question; asking it the same way is what keeps the two counts equal.
    #
    # "The same way" includes when it is asked at all: relink puts the question only about
    # candidates it could not repair itself, and keeps a repairable link whatever git says
    # about its target. Asking about every candidate dropped exactly the links relink
    # reports with a fix attached — one question, two answers, which is the disagreement
    # the shared definition exists to rule out.
    renames = relink.staged_renames(root)
    fixable = {i for i, c in enumerate(dead_candidates)
               if relink.repair(root, c[0], c[3], renames)}
    asked = {r + ("/" if c[3].endswith("/") else "")
             for i, c in enumerate(dead_candidates) if i not in fixable
             for r in c[4]}
    skip = {p.rstrip("/") for p in relink.ignored(root, asked)}
    dead = []
    for i, (rel, line, target, _path, readings) in enumerate(dead_candidates):
        if i not in fixable and any(r in skip for r in readings):
            continue
        dead.append({"path": rel, "line": line, "target": target,
                     "reported": reportable(relink, rel, tracked),
                     "cause": silenced_because(relink, rel, tracked)})
    for edges in out.values():
        edges.sort()
    for edges in inbound.values():
        edges.sort()
    dead.sort(key=lambda d: (d["path"], d["line"], d["target"]))
    return {"out": out, "in": inbound, "dead": dead}


_catalog_core = None
_catalog_core_tried = False


def load_catalog_core():
    """catalog_core.py as a module, loaded once per process; None when it will not load. Its
    own imports lie beside it (`catalog_header`), so its folder is on the path while it loads."""
    global _catalog_core, _catalog_core_tried
    if not _catalog_core_tried:
        _catalog_core_tried = True
        folder = os.path.dirname(os.path.abspath(CATALOG_CORE_PATH))
        sys.path.insert(0, folder)
        try:
            spec = importlib.util.spec_from_file_location("context_graph_catalog_core", CATALOG_CORE_PATH)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            _catalog_core = module
        except Exception:  # noqa: BLE001 — any failure is "will not load", said by the caller
            _catalog_core = None
        finally:
            sys.path.remove(folder)
    return _catalog_core


def resolve_folded(relink, root: str, files: dict, graph: dict, nodes: list[str],
                   rules: dict) -> None:
    """Add the edges a catalog's folded row stands for: catalog → every file of the folder.

    A catalog over its size limit lists a subdirectory as ONE row, a link to the folder,
    where it listed each file before (the catalog generator, `tools/catalog/`). A link to a
    directory is no edge, so every file only the catalog linked would turn into an orphan the
    moment its folder folded — reachable exactly as before, through the row, and reported as
    unreachable. The row stands for the rows it replaced, so it gets their edges: one from
    the catalog to each file the generator would have listed one by one (`scope_files`), for
    each folder the generator says it folds (`fold_of`) — its answer, not a rule of this file,
    the same answer check #1 of the linter takes. A link to any other folder still reaches
    nothing, and a folder whose row is not in the catalog gets no edges either.

    Asked only of a catalog that links a folder inside its entity which neither indexes itself
    nor is catalogued by folder (`exclude_dirs`) — the only shape a folded row has — so a base
    where nothing folds pays nothing for it.
    """
    marker = rules.get("self_index_marker")
    wanted: dict[str, list[tuple[int, str]]] = {}
    for rel, record in files.items():
        if os.path.basename(rel) != "catalog.md" or put_down(relink, rel):
            continue
        entity = os.path.dirname(rel)
        for line, _target, _path, readings in record["targets"]:
            hit = next((r.rstrip("/") for r in readings
                        if os.path.isdir(os.path.join(root, r))), None)
            if (hit is None or not hit.startswith(entity + "/")
                    or os.path.basename(hit) in rules["exclude_dirs"]
                    or (marker and os.path.isfile(os.path.join(root, hit, marker)))):
                continue
            wanted.setdefault(entity, []).append((line, hit))
    if not wanted:
        return
    core = load_catalog_core()
    if core is None:
        sys.stderr.write(f"context-graph: {CATALOG_CORE_PATH} could not be loaded — files of folders "
                         "a large catalog lists as one row have no edge from it\n")
        return
    try:
        from pathlib import Path
        crules = core.load_rules(Path(root))
        repo = core.Repo.load(crules)
        tree = core.WorkTree(crules.root)
    except Exception as exc:  # noqa: BLE001 — the build goes on, and says what is missing
        sys.stderr.write(f"context-graph: the catalog generator could not say which folders it lists "
                         f"as one row ({exc}) — their files have no edge from the catalog\n")
        return
    node_set = set(nodes)
    for entity, links in sorted(wanted.items()):
        if entity not in repo.entities:
            continue
        fold = core.fold_of(tree, crules, repo, entity)
        if fold is None or not fold.dirs:
            continue
        catalog = entity + "/catalog.md"
        scope = [r.rel for r in core.scope_files(tree, crules, repo, entity)]
        reached = {t for t, _line, _kind in graph["out"].get(catalog, ())}
        for line, folder in links:
            if folder not in fold.dirs:
                continue
            for hit in scope:
                if hit.startswith(folder + "/") and hit in node_set and hit not in reached:
                    reached.add(hit)
                    graph["out"].setdefault(catalog, []).append((hit, line, EDGE_LINK))
                    graph["in"].setdefault(hit, []).append((catalog, line, EDGE_LINK))
    for edges in graph["out"].values():
        edges.sort()
    for edges in graph["in"].values():
        edges.sort()


def resolve_code(relink, root: str, code: dict, graph: dict) -> list:
    """Add the paths written in code to the graph as edges; return the ones that are dead.

    A path resolves from the repository root and nowhere else — scripts are run from the
    root, and the paths in them are written that way. It may name a directory as well as a
    file, since a script walking `departments/EXAMPLE_SALES/data` depends on that directory existing, and
    it need not name a `.md` file: most of what code opens is YAML, CSV and JSON. So the
    target of a `path-reference` edge is any path that exists, and only an edge that ends
    on a node takes part in the orphan rule — which it does, because a knowledge file a
    script reads is in use, and calling it unreachable invites somebody to delete what a
    tool depends on.

    A path resolves from the repository root first — scripts are run from there, and most
    paths in them are written that way — and then from each directory above the script,
    nearest first, because that is how a script spells a base it does not run from:
    `Path(__file__).parents[3] / "departments" / "_template.md"` names a file in the tree
    the script ships in, which in a repository carrying a template in a subdirectory is not
    the repository root. The first reading that exists wins, the way relink's readings do.

    A path that does not exist is dead unless git is told to ignore it: output a script
    writes, a key file kept on one station, a state directory — present where they were
    produced and nowhere else, and not a fault anywhere. Code put down, like Markdown put
    down, carries no edges and reports nothing.
    """
    seen: dict[str, bool] = {}

    def exists(rel: str) -> bool:
        hit = seen.get(rel)
        if hit is None:
            hit = seen[rel] = os.path.exists(os.path.join(root, rel))
        return hit

    candidates = []
    for rel in sorted(code):
        if put_down(relink, rel):
            continue
        bases = []
        parent = os.path.dirname(rel)
        while parent:
            bases.append(parent + "/")
            parent = os.path.dirname(parent)
        for line, written in code[rel]["paths"]:
            readings = list(written) + [b + r for b in bases for r in written]
            hit = next((r for r in readings if exists(r)), None)
            if hit is None:
                candidates.append((rel, line, readings))
                continue
            graph["out"].setdefault(rel, []).append((hit, line, EDGE_CODE))
            graph["in"].setdefault(hit, []).append((rel, line, EDGE_CODE))
    # Asked with and without a trailing slash: a pattern for a directory matches only the
    # second, and a path that does not exist cannot say which of the two it would be.
    asked = {r + tail for _rel, _line, readings in candidates for r in readings
             for tail in ("", "/")}
    skip = {p.rstrip("/") for p in relink.ignored(root, asked)}
    dead = [{"path": rel, "line": line, "target": readings[0]}
            for rel, line, readings in candidates
            if not any(r in skip for r in readings)]
    for key in ("out", "in"):
        for edges in graph[key].values():
            edges.sort()
    return dead


def count_edges(graph: dict, kind: str) -> int:
    return sum(1 for edges in graph["out"].values() for e in edges if e[2] == kind)


def put_down(relink, rel: str) -> bool:
    """Material that records what happened as it happened, and is not read by default.

    Sealed directories and closed history — archived tasks, aged-out status rows — are one
    category, not two: both are written once and then left, and the reading rules keep an
    agent out of both. One predicate, because the two places that ask are asking the same
    question. `resolve` asks it to decide whether a file's links are a way of reaching
    anything, and `reportable` to decide whether a dead link in it is worth telling anybody
    about. Splitting it is what let an archived task keep a `data/` file out of the orphan
    list while the same file's only other mention was in a sealed export.
    """
    return relink.sealed(rel) or relink.unread_by_default(rel)


def reportable(relink, rel: str, tracked: set) -> bool:
    """Whether a dead link in this file is worth telling anybody about.

    Material that records what happened as it happened — sealed directories, archived
    tasks, aged-out status rows — describes the state of the day it was put down, so a
    link that has since died is an accurate record, not a fault. relink draws that line
    already; this reuses it rather than redrawing it.

    Untracked files are excluded for a narrower reason: relink scans what git tracks, so
    a dead link in a file nobody has committed is invisible to check #19. Reporting it
    here would make the two counts differ — and they are shown side by side, one in the
    session line and one in the linter. The node set still includes untracked files,
    because reachability is this tool's own question and does not have to match.
    """
    return not (put_down(relink, rel) or rel not in tracked)


def silenced_because(relink, rel: str, tracked: set) -> str | None:
    """Which of `reportable`'s two reasons kept this dead link quiet, or None if neither.

    The two are not interchangeable and must not be counted as one. "Material put down"
    is a statement about the knowledge base — a record of the day it was written, and
    nothing to repair. "Not tracked yet" is a statement about one file on one station:
    the link may well be a fault, it is simply invisible to the check whose count this
    one has to match, and it stops being invisible at `git add`. Reporting the sum under
    the first name would let a scratch file nobody has committed inflate a figure that
    reads as closed history.
    """
    if put_down(relink, rel):
        return "put-down"
    if rel not in tracked:
        return "untracked"
    return None


# --- entities and the orphan exemption ---------------------------------------

def entity_of(rel: str, scopes: list[str],
              entities: list[str] | tuple[str, ...] = ()) -> tuple[str, str] | None:
    """(entity name, entity root) for a file inside a folder-shaped entity, else None.

    `scopes` hold entities as their children; `entities` are entity roots themselves —
    the company, which is nobody's child. The deepest matching root wins: a department's
    projects sit inside the department, so a file in a project matches both the
    department root and `projects/`, and only the deeper one names the entity the file
    belongs to.
    """
    found: tuple[str, str] | None = None
    for scope in scopes:
        prefix = scope.rstrip("/") + "/"
        if not rel.startswith(prefix):
            continue
        rest = rel[len(prefix):].split("/")
        if len(rest) >= 2:                      # a file directly in the scope is not one
            root = prefix + rest[0]
            if found is None or len(root) > len(found[1]):
                found = (rest[0], root)
    for entity in entities:
        root = entity.rstrip("/")
        if root and rel.startswith(root + "/") and (found is None or len(root) > len(found[1])):
            found = (root.rsplit("/", 1)[-1], root)
    return found


def exempt(root: str, rel: str, rules: dict) -> bool:
    """Whether a file with no inbound link is exempt from being called an orphan.

    A subtree that indexes itself answers "how do I reach this file" on its own, and the
    machine-written research directories that make up the bulk of this base do exactly
    that. The ancestor walk stops at the entity root on purpose: a scope-level index
    lists entities, not their internals, so letting it exempt anything would exempt
    everything — measured at 100% of candidates, which is a check that never fires.

    The anchors are exempt for a different reason: the Index Protocol reaches them by
    name — the scope's own index first, then an entity's structural files at its root —
    so a missing inbound link says nothing about whether they can be found. Reporting
    them made roughly a fifth of all orphans a list of files every session opens, and
    the only repair on offer was a link row added to `status.md`, the file read in full
    on every entry. Only the entity root counts: a `catalog.md` or `README.md` deeper
    down is not where the protocol looks, so it still has to be linked.
    """
    if any(part in rules["exclude_dirs"] for part in rel.split("/")[:-1]):
        return True
    marker = rules["self_index_marker"]
    if any(rel == scope.rstrip("/") + "/" + marker for scope in rules["entity_scopes"]):
        return True
    if rel in rules.get("scope_indexes", ()):
        return True
    found = entity_of(rel, rules["entity_scopes"], rules.get("entities", ()))
    if not found:
        return False
    _name, entity_root = found
    if (os.path.dirname(rel) == entity_root
            and os.path.basename(rel) in rules.get("structural_files", [])):
        return True
    directory = os.path.dirname(rel)
    while directory and directory != entity_root and directory.startswith(entity_root + "/"):
        # `isfile`, not `exists`: the linter looks the marker up among a directory's file
        # names, so a *directory* that happens to carry the marker's name would exempt a
        # whole subtree here and nothing there — one rule, two answers.
        if os.path.isfile(os.path.join(root, directory, marker)):
            return True
        directory = os.path.dirname(directory)
    return False


def orphans(root: str, nodes: list[str], graph: dict, rules: dict) -> tuple[list, int]:
    reported, waived = [], 0
    for rel in nodes:
        if graph["in"].get(rel):
            continue
        if exempt(root, rel, rules):
            waived += 1
        else:
            reported.append(rel)
    return reported, waived


# --- one build at a time -----------------------------------------------------

def lock_path(state_dir: str, name: str = LOCK_NAME) -> str:
    return os.path.join(state_dir, name)


def new_token() -> str:
    """The identity of one build, written into the lock file it holds."""
    return f"{os.getpid()}-{time.time_ns()}"


def take_lock(state_dir: str, stale_after: float, name: str = LOCK_NAME) -> str | None:
    """Claim the right to build: the token of the claim, or None if somebody holds it.

    Without this a cold start is a stampede: the status line renders every turn, finds no
    cache every time because the first build has not finished yet, and launches another
    full build on each render. The lock is a file created with O_EXCL, so the claim is
    atomic; a stale one is reclaimed, because a build that died holding it must not keep
    the graph from ever being built.

    The token is what makes reclaiming safe. Age cannot tell a dead build from a slow
    one, so a build that outruns the stale threshold has its lock taken from under it —
    and if releasing were unconditional, that build would then delete the lock of the
    one that replaced it, and the next render would start a third against the same
    directory. A release that checks the token first does nothing at all in that case.
    """
    path = lock_path(state_dir, name)
    token = new_token()
    try:
        os.makedirs(state_dir, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, token.encode("ascii"))
        os.close(fd)
        return token
    except FileExistsError:
        try:
            age = time.time() - os.path.getmtime(path)
        except OSError:
            return None
        if age <= stale_after:
            return None
        try:
            os.unlink(path)
        except OSError:
            return None
        return take_lock(state_dir, stale_after, name)
    except OSError:
        return None


def drop_lock(state_dir: str, token: str, name: str = LOCK_NAME) -> None:
    """Give the lock back, but only while it is still the one this build took.

    Reading the token and then unlinking are two operations, and a stale reclaim can land
    between them: the read says "mine", the reclaim replaces the file, and the unlink
    then removes a lock belonging to the build that took over — leaving the way open for
    a third. So the file is moved out of the way first, under a name carrying this
    build's own token. A rename is atomic and exactly one caller can move any one file,
    so from that point on nothing else can be removed by accident. Ours: it is gone,
    which is what releasing means. Not ours: the claim goes back with `O_EXCL`, which
    cannot overwrite whoever holds the lock by then.
    """
    path = lock_path(state_dir, name)
    claimed = f"{path}.{token}"
    try:
        os.rename(path, claimed)
    except OSError:
        return               # no lock to give back, or somebody moved it first
    try:
        with open(claimed, "r", encoding="ascii", errors="replace") as fh:
            held = fh.read().strip()
    except OSError:
        held = token         # unreadable: treat as ours and let it go
    try:
        os.unlink(claimed)
    except OSError:
        pass
    if held == token:
        return
    try:                     # reclaimed as stale and handed on while we were letting go
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, held.encode("ascii", errors="replace"))
        os.close(fd)
    except OSError:
        pass                 # a third build holds it now, which is claim enough


def publish(state_dir: str, started: float, payload: dict) -> None:
    """Write the graph, unless a build that started later has already written its own.

    Builds are deliberately not serialised: an ordinary `orphans` or `map` runs while a
    detached build is going, because making one wait for the other would trade three
    duplicated seconds for a stalled command. What must not follow from that is the
    slower of the two finishing last and laying its older view of the tree over the
    newer one — the file would then describe a tree that no longer exists, and go on
    doing so until something rebuilt it. Every published graph carries the moment its
    build started, and a publish yields to one that started later.

    Reading that stamp and writing over it are two operations, so the comparison alone
    settles nothing: both builds can read the same older file, the newer one can write,
    and the older one can then pass a test it has already invalidated and overwrite the
    newer — precisely the outcome the stamp exists to prevent, only in a narrower window.
    So the pair is taken under a claim of its own. It is not the build lock: a `map`, a
    `report` and the linter all build without ever claiming that one, and they publish
    too. It is short-lived by construction, one JSON write over a payload already in
    memory, which is why waiting for it is bounded in seconds rather than in builds.

    Failing to claim it means giving the publish up, not doing it unclaimed. The answer
    is unaffected either way — the numbers are already computed and already on their way
    to whoever asked; only the file is skipped. And the claim can only be unavailable
    because somebody else is mid-publish, so the file does get written, by them. Writing
    it here anyway would run the read-and-write pair with nothing ordering it against
    theirs, which is the stale overwrite this claim exists to prevent, reintroduced in
    the one case it was taken out for.

    The hash cache needs no such guard. It is keyed by content, so an entry written by
    either build is valid for exactly the file it came from; the worst an overwrite costs
    there is re-extracting a file whose entry went missing.
    """
    path = os.path.join(state_dir, "graph.json")
    deadline = time.time() + PUBLISH_WAIT
    token = take_lock(state_dir, PUBLISH_STALE, PUBLISH_LOCK_NAME)
    while token is None and time.time() < deadline:
        time.sleep(0.05)
        token = take_lock(state_dir, PUBLISH_STALE, PUBLISH_LOCK_NAME)
    if token is None:
        return               # somebody else holds it and is writing; theirs stands
    try:
        previous = read_graph(path)
        if previous is not None and previous.get("started_at", 0) > started:
            return
        write_json(path, payload, sort_keys=True, indent=1)
    finally:
        drop_lock(state_dir, token, PUBLISH_LOCK_NAME)


# --- assembling the answer ---------------------------------------------------

def build(config: dict, root: str, rebuild: bool = False,
          persist: bool = True, config_path: str | None = None) -> dict | None:
    relink = load_relink()
    if relink is None:
        sys.stderr.write(f"context-graph: relink.py could not be loaded ({RELINK_PATH})\n")
        return None
    code_paths = load_code_paths()
    if code_paths is None:
        sys.stderr.write(f"context-graph: code_paths.py could not be loaded "
                         f"({CODE_PATHS_PATH})\n")
        return None
    rules = resolve_rules(config, root)
    state_dir = os.path.join(root, config.get("state_dir", DEFAULT_STATE_DIR))
    started = time.time()
    tracked = set(relink.tracked_files(root))
    # Everything git can see, index or working tree. Which of the two a new file is in
    # depends on whether somebody has run `git add`, and no answer here may.
    patterns = ("*.md",) + tuple("*" + ext for ext in code_paths.CODE_EXTENSIONS)
    visible = tracked | untracked(root, patterns)
    roots = node_roots(config, rules)
    walked = walk_markdown(root, roots)
    code_candidates = sorted(r for r in visible if code_paths.is_code(r))
    # One question to git about build output, over everything either set can contain.
    built = relink.generated(root, sorted(set(walked) | set(code_candidates)
                                          | {r for r in visible if r.endswith(".md")}))
    nodes = list_nodes(relink, root, walked, tracked, built)
    code_sources = list_code_sources(code_paths, relink, code_candidates, built)
    # Everything whose links are read at all. The nodes are folded in because git's
    # spelling of a path and the walk's are not always the same byte for byte — measured
    # on a directory with a non-ASCII name — and a node missing here would take its own
    # links with it. Material put down is in this set and carries no edges: `resolve`
    # draws that line, because the two questions want different answers from one scan.
    sources = sorted(set(nodes) | set(list_sources(relink, visible, built)))
    state = refresh(relink, root, sources, state_dir, rebuild, persist,
                    code_paths=code_paths, code_sources=code_sources,
                    roots=[r for r in roots if not r.endswith(".md")])
    # What was actually read, not what git listed. `tracked_files` answers from the index,
    # so a file deleted from the working tree and not yet staged is still in it; `refresh`
    # skips it, having nothing to hash, and `resolve` has no record for it either. Counting
    # it as a source anyway would have the one number describing the source set disagree
    # with the tree the rest of the answer describes.
    sources = sorted(state["files"])
    graph = resolve(relink, root, nodes, sources, state["files"], tracked)
    resolve_folded(relink, root, state["files"], graph, nodes, rules)
    dead_code = resolve_code(relink, root, state["code"], graph)
    elapsed = time.time() - started
    reported, waived = orphans(root, nodes, graph, rules)
    # `edges` stays what it always was — links — so the number beside the prompt means
    # what it meant yesterday; paths in code are counted apart, as a different strength.
    edges = count_edges(graph, EDGE_LINK)
    code_refs = count_edges(graph, EDGE_CODE)
    budget = (config.get("thresholds") or {}).get("build_seconds")
    if budget and elapsed > budget:
        # Load-bearing, not decorative: crossing it means the base outgrew the number in
        # the config, and the session line is about to become something that is waited on.
        sys.stderr.write(
            f"context-graph: build took {elapsed:.1f}s against a {budget}s budget — "
            "raise thresholds.build_seconds or narrow scan_roots\n")
    result = {
        "root": root, "state_dir": state_dir, "rules": rules,
        "nodes": nodes, "sources": sources, "graph": graph,
        "orphans": reported, "waived": waived,
        "edges": edges, "dead": [d for d in graph["dead"] if d["reported"]],
        "dead_all": graph["dead"], "seconds": elapsed,
        "dead_put_down": sum(1 for d in graph["dead"] if d["cause"] == "put-down"),
        "dead_untracked": sum(1 for d in graph["dead"] if d["cause"] == "untracked"),
        "recomputed": state["recomputed"],
        "code_sources": sorted(state["code"]), "code_refs": code_refs,
        "dead_code": dead_code,
    }
    if not persist:
        return result
    publish(state_dir, started, {
        "version": CACHE_VERSION,
        "config": config_fingerprint(config, root, config_path),
        "built": time.strftime("%Y-%m-%dT%H:%M:%S"),
        # Unrounded, unlike `seconds` below: this one is compared, not read. Rounded to
        # milliseconds it stopped being a total order — two builds a fraction of a
        # millisecond apart could land on the same stamp, and the older one would then
        # pass the yield test it had just failed and write over the newer result.
        "started_at": started,
        "seconds": round(elapsed, 3),
        "counts": {"nodes": len(nodes), "sources": len(sources), "edges": edges,
                   "orphans": len(reported), "waived": waived,
                   "dead": len(result["dead"]), "code_sources": len(state["code"]),
                   "code_refs": code_refs, "dead_code": len(dead_code)},
        "out": {k: [{"to": t, "line": ln, "type": ty} for t, ln, ty in v]
                for k, v in sorted(graph["out"].items())},
        "dead": result["dead"],
        "dead_code": dead_code,
        "orphan_paths": reported,
    })
    return result


# --- commands ----------------------------------------------------------------

def cmd_links(state: dict, target: str) -> int:
    """What depends on a path, and what it depends on — asked before moving it.

    A knowledge file answers as it always has, with the code that names it now among its
    inbound edges. Three more kinds of path answer too, because a move is where the
    question gets asked and what code opens is mostly not Markdown: a code file (the paths
    it names), any other existing file or directory (the code naming it, or for a
    directory anything inside it — the blast radius of moving it), and a path that no
    longer exists (the code still naming it — what a move left behind).
    """
    root = state["root"]
    rel = os.path.relpath(os.path.abspath(target), root).replace(os.sep, "/").rstrip("/")
    graph = state["graph"]
    if rel in set(state["nodes"]):
        inbound = graph["in"].get(rel, [])
        outbound = graph["out"].get(rel, [])
        print(f"{rel}")
        print(f"  inbound: {len(inbound)}")
        for src, line, kind in inbound:
            print(f"    <- {src}:{line} ({kind})")
        print(f"  outbound: {len(outbound)}")
        for dst, line, kind in outbound:
            print(f"    -> {dst} (line {line}, {kind})")
        return 0
    if rel in set(state.get("code_sources", ())):
        outbound = graph["out"].get(rel, [])
        dead = [d for d in state.get("dead_code", []) if d["path"] == rel]
        print(f"{rel} — code; the knowledge-base paths it names")
        print(f"  outbound: {len(outbound)}")
        for dst, line, kind in outbound:
            print(f"    -> {dst} (line {line}, {kind})")
        print(f"  dead: {len(dead)}")
        for item in dead:
            print(f"    x  {item['target']} (line {item['line']})")
        return 0
    inside = rel + "/"
    if os.path.exists(os.path.join(root, rel)):
        refs = sorted((src, line, dst) for dst, edges in graph["in"].items()
                      if dst == rel or dst.startswith(inside)
                      for src, line, kind in edges if kind == EDGE_CODE)
        if refs or os.path.isdir(os.path.join(root, rel)):
            kind = "directory" if os.path.isdir(os.path.join(root, rel)) else "file"
            print(f"{rel} — {kind}, not a knowledge-file node; the code naming it"
                  + (" or anything inside it" if kind == "directory" else ""))
            print(f"  inbound: {len(refs)}")
            for src, line, dst in refs:
                shown = "" if dst == rel else f" -> {dst}"
                print(f"    <- {src}:{line} ({EDGE_CODE}{shown})")
            return 0
    else:
        dead = [d for d in state.get("dead_code", [])
                if d["target"] == rel or d["target"].startswith(inside)]
        if dead:
            print(f"{rel} — does not exist; the code still naming it")
            print(f"  dead: {len(dead)}")
            for item in dead:
                shown = "" if item["target"] == rel else f" -> {item['target']}"
                print(f"    x  {item['path']}:{item['line']}{shown}")
            return 0
    scopes = ", ".join(state["rules"]["entity_scopes"]) or "none configured"
    print(f"`{rel}` is not in the graph — it covers .md files in the configured "
          f"scopes ({scopes}), and no code names it.")
    return 0


def cmd_orphans(state: dict, limit: int) -> int:
    reported = state["orphans"]
    print(f"orphans: {len(reported)}   exempt by rule: {state['waived']}")
    for rel in reported[:limit]:
        print(f"  {rel}")
    if len(reported) > limit:
        print(f"  ... and {len(reported) - limit} more — raise --limit to see them all")
    return 0


def entity_labels(state: dict) -> dict:
    """Entity root -> the shortest name that still identifies it.

    The root is the identity, never the folder name: the configuration carries several
    scopes at once, so two entities may share a name. Keyed by name, their edges would be
    merged into one pair and — worse — an edge between them would be read as internal and
    dropped. The name is kept as the label only while it is unique.
    """
    scopes = state["rules"]["entity_scopes"]
    singles = state["rules"].get("entities", ())
    roots: dict[str, str] = {}
    for rel in state["nodes"]:
        found = entity_of(rel, scopes, singles)
        if found:
            roots[found[1]] = found[0]
    seen: dict[str, int] = {}
    for name in roots.values():
        seen[name] = seen.get(name, 0) + 1
    return {root: (name if seen[name] == 1 else root) for root, name in roots.items()}


def bridge_pairs(state: dict) -> list:
    scopes = state["rules"]["entity_scopes"]
    singles = state["rules"].get("entities", ())
    labels = entity_labels(state)
    pairs: dict[tuple[str, str], int] = {}
    for src, edges in state["graph"]["out"].items():
        a = entity_of(src, scopes, singles)
        if not a:
            continue
        for dst, _line, kind in edges:
            # Links only, as before paths in code were edges: a script inside one entity
            # reading its own data would otherwise read as entanglement it is not.
            if kind != EDGE_LINK:
                continue
            b = entity_of(dst, scopes, singles)
            if not b or b[1] == a[1]:
                continue
            key = tuple(sorted((labels.get(a[1], a[1]), labels.get(b[1], b[1]))))
            pairs[key] = pairs.get(key, 0) + 1
    return sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0]))


def cmd_bridges(state: dict, limit: int) -> int:
    pairs = bridge_pairs(state)
    total = sum(n for _, n in pairs)
    print(f"edges between entities: {total} across {len(pairs)} pair(s)")
    for (a, b), count in pairs[:limit]:
        print(f"  {count:5d}  {a} <-> {b}")
    if len(pairs) > limit:
        print(f"  ... and {len(pairs) - limit} more pair(s)")
    return 0


def cmd_map(state: dict, limit: int) -> int:
    scopes = state["rules"]["entity_scopes"]
    print(f"nodes: {len(state['nodes'])}   edges: {state['edges']}   "
          f"orphans: {len(state['orphans'])} (exempt: {state['waived']})   "
          f"dead links: {len(state['dead'])}")
    print(f"paths in code: {state['code_refs']} from {len(state['code_sources'])} "
          f"code files   dead paths in code: {len(state['dead_code'])}")
    hubs = link_hubs(state)
    print("\nbiggest hubs (inbound links):")
    for count, rel in hubs[:limit]:
        print(f"  {count:5d}  {rel}")
    linked = set()
    for (a, b), _ in bridge_pairs(state):
        linked.update((a, b))
    entities = sorted(entity_labels(state).values())
    alone = [e for e in entities if e not in linked]
    print(f"\nentities with no outside link: {len(alone)} of {len(entities)}")
    for name in alone:
        print(f"  {name}")
    return 0


def link_hubs(state: dict) -> list:
    """(inbound links, node), biggest first — links only, as the hubs always were."""
    return sorted(((sum(1 for e in v if e[2] == EDGE_LINK), k)
                   for k, v in state["graph"]["in"].items()
                   if any(e[2] == EDGE_LINK for e in v)), reverse=True)


def line_from_counts(counts: dict, note: str) -> str:
    """The one sentence. Dead paths in code appear only when there are some.

    The line is drawn beside every prompt, so its width is paid for on every turn; a
    count that is zero on a healthy base would be width spent on nothing. A dead path in
    code is the opposite case — it is the one number here that means a tool will fail —
    so the moment it is not zero it is in the sentence, beside the dead links.
    """
    dead_code = counts.get("dead_code", 0)
    code = f" · {dead_code} dead code paths" if dead_code else ""
    return (f"context: {counts['nodes']} nodes · {counts['edges']} edges · "
            f"{counts['orphans']} orphans · {counts['dead']} dead links{code} · {note}")


def age_label(seconds: float) -> str:
    """How long ago these counts were published — the one thing the line can prove.

    `fresh` is a claim about the tree: it says the numbers were checked against the files
    and match. Only a command that walked the files may make it, and the one-line form
    deliberately walks nothing — it reads what the last build left behind. Labelling that
    `fresh` was wrong in exactly the way that is hardest to notice: the line kept saying
    the base was clean while a link added a minute ago was already dead, and looked no
    different from the line that had checked.

    An age says less and is always true. It also tells the reader the one thing they need
    in order to know whether to trust it, which `fresh` never did. Coarse on purpose —
    this is drawn beside a prompt, and a second of precision after the first minute is
    width spent on nothing.
    """
    if seconds < 60:
        return f"published {int(seconds)}s ago"
    if seconds < 3600:
        return f"published {int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"published {int(seconds // 3600)}h ago"
    return f"published {int(seconds // 86400)}d ago"


def stats_line(state: dict) -> str:
    """The headline of a form that walked the files before answering.

    `fresh` unconditionally, because that is what this form is: it recomputed every file
    whose content moved and only then spoke, which is precisely the claim the one-line
    form may not make. It used to say `<n> recomputed` when the cache had been cold, and
    that made two calls over an unchanged repository return different text for the same
    state — the one thing the contract says a query may not do. How much work the build
    did is not a fact about the knowledge base; it is on the `build:` line below, where
    the seconds already are.
    """
    return line_from_counts(
        {"nodes": len(state["nodes"]), "edges": state["edges"],
         "orphans": len(state["orphans"]), "dead": len(state["dead"]),
         "dead_code": len(state["dead_code"])}, "fresh")


def cmd_stats(state: dict, one_line: bool) -> int:
    if one_line:
        print(stats_line(state))
        return 0
    print(stats_line(state))
    print(f"  link sources outside the node scopes: "
          f"{len(state['sources']) - len(state['nodes'])}")
    print(f"  exempt by the self-indexing subtree rule: {state['waived']}")
    print(f"  dead links in material put down (not reported): "
          f"{state['dead_put_down']}")
    print(f"  dead links in files git does not track yet (not reported): "
          f"{state['dead_untracked']}")
    print(f"  code files read for paths: {len(state['code_sources'])}, "
          f"paths into the knowledge base: {state['code_refs']}, "
          f"dead: {len(state['dead_code'])}")
    print(f"  build: {state['seconds']:.2f}s, files re-extracted: {state['recomputed']}")
    return 0


def cmd_report(state: dict, limit: int) -> int:
    path = os.path.join(state["state_dir"], "report.md")
    outside = len(state["sources"]) - len(state["nodes"])
    lines = [
        "# Knowledge base link graph",
        "",
        "Generated and strictly local — it is not committed. The content is a function of "
        "the repository alone: two runs over an unchanged tree write the same bytes, so "
        "two reports can be diffed against each other. When it was built, and how long "
        "that took, are in `graph.json` and in `stats`, deliberately not here.",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| nodes (.md files in the scopes) | {len(state['nodes'])} |",
        f"| link sources outside those scopes | {outside} |",
        f"| edges (.md -> .md links) | {state['edges']} |",
        f"| dead links (files read by default) | {len(state['dead'])} |",
        # The two silenced counts are named apart here for the same reason `stats` names
        # them apart: subtracting the reported ones from the total lumps a dead link in a
        # file nobody has committed yet together with closed history, and reads it out
        # under the label that says there is nothing to repair.
        f"| dead links in material put down | {state['dead_put_down']} |",
        f"| dead links in files git does not track yet | {state['dead_untracked']} |",
        f"| orphans | {len(state['orphans'])} |",
        f"| exempt by the self-indexing subtree rule | {state['waived']} |",
        f"| code files read for paths | {len(state['code_sources'])} |",
        f"| paths into the knowledge base written in code | {state['code_refs']} |",
        f"| dead paths in code | {len(state['dead_code'])} |",
        "",
        "## Dead paths in code",
        "",
    ]
    if state["dead_code"]:
        for item in state["dead_code"]:
            lines.append(f"- `{item['path']}:{item['line']}` -> `{item['target']}`")
    else:
        lines.append("None.")
    lines += [
        "",
        "## Dead links",
        "",
    ]
    if state["dead"]:
        for item in state["dead"]:
            lines.append(f"- `{item['path']}:{item['line']}` -> `{item['target']}`")
    else:
        lines.append("None.")
    lines += ["", "## Biggest hubs", ""]
    for count, rel in link_hubs(state)[:limit]:
        lines.append(f"- {count} inbound — `{rel}`")
    lines += ["", "## Bridges between entities", ""]
    for (a, b), count in bridge_pairs(state)[:limit]:
        lines.append(f"- {count} — {a} <-> {b}")
    lines += ["", "## Orphans", ""]
    if state["orphans"]:
        for rel in state["orphans"][:limit]:
            lines.append(f"- `{rel}`")
        if len(state["orphans"]) > limit:
            lines.append(f"- ... and {len(state['orphans']) - limit} more")
    else:
        lines.append("None.")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"report: {os.path.relpath(path, state['root']).replace(os.sep, '/')}")
    return 0


# --- the cold path -----------------------------------------------------------

def start_background_build(config_path: str, root: str, state_dir: str,
                           token: str) -> None:
    """Build the graph in a process nobody waits for.

    The child is handed the parent's token **and the directory that token was taken in**,
    and releases the lock on every way out of its own process, not only on the way out
    through a build that worked: ownership travels with the build, and a build that cannot
    even read the config still owes the lock back. The directory has to travel with it for
    exactly those ways out — the config is where `state_dir` is written, so on the path
    where the config is what could not be read, the child has nothing left to derive it
    from and used to fall back to the default. In a repository that configures a different
    one that released nothing, and left the real claim standing until it went stale.
    If the spawn fails the lock is dropped here and now — otherwise every later call would
    wait out the full budget while nothing at all was building.
    """
    # Absolute before it travels: the caller may have written a path relative to the
    # directory it was invoked from, and the child starts in the repository root. The
    # same text would then name a file that is not there, and the build would end
    # without a graph, having burned the lock for nothing.
    config_path = os.path.abspath(config_path)
    flags = {}
    if os.name == "nt":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP — no console, no signal inheritance.
        # Having no console is what this child is for, and it is also what used to make it
        # flash windows: Windows gives a console to a console application whose parent has
        # none, so every `git` this build runs was opening one. The fix is NO_WINDOW at
        # each of those calls, not here — CREATE_NO_WINDOW is *ignored* when it travels
        # with DETACHED_PROCESS, so adding it to this line would read like the guard and
        # be none. Do not "simplify" it back out of the git calls.
        flags["creationflags"] = 0x00000008 | 0x00000200
    else:
        flags["start_new_session"] = True
    try:
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "report",
             "--release-lock", token, "--lock-dir", os.path.abspath(state_dir),
             "--config", config_path, "--root", root],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, cwd=root, **flags)
    except OSError:
        drop_lock(state_dir, token)


def lock_stale_after(budget: float) -> float:
    """How old a build's lock may grow before it is taken for a dead build's: three budgets, at least a minute."""
    return max(budget * 3, 60)


def detach_report(config: dict, root: str, config_path: str) -> int:
    """`report --detach`: the report rebuilt by a process nobody waits for, under the build lock.

    The pre-commit hook's form (task example-department-8775, cut 7): the refresh after every commit
    cost the commit six seconds of waiting for a report nothing in the commit reads. What the block
    used to say to the committer stays said here, synchronously: a config that will not parse
    (exit 2, in `main`) and a definition of a link that will not load (exit 2 below) — the two
    ways a build fails before it reads a single file. The build itself then runs detached, like the
    one the one-line form starts, holding the same lock: while a build is already running none is
    started, and that build, or the refresh in front of the next command, describes the tree. A
    build that dies in the background leaves its lock to go stale, as the one-line form's does.
    """
    if load_relink() is None or load_code_paths() is None:
        sys.stderr.write("context-graph: relink.py or code_paths.py will not load — "
                         "there is no definition of a link to build against\n")
        return 2
    state_dir = os.path.join(root, config.get("state_dir", DEFAULT_STATE_DIR))
    budget = float((config.get("thresholds") or {}).get("build_seconds") or 0)
    token = take_lock(state_dir, stale_after=lock_stale_after(budget))
    if token:
        start_background_build(config_path, root, state_dir, token)
    return 0


def released_in(lock_dir: str | None, root_arg: str | None,
                config: dict | None = None, root: str | None = None) -> str:
    """Where a lock handed to this process is to be given back.

    The directory the claim was taken in, when the spawn passed it — that is a fact about
    a file that already exists, and it is right on every way out, including the two that
    are ways out of reading the config. Only a process nobody handed one falls back to
    working it out, and then a config that did load beats the default.
    """
    if lock_dir:
        return lock_dir
    base = root if root is not None else repo_root(root_arg)
    return os.path.join(base, (config or {}).get("state_dir", DEFAULT_STATE_DIR))


def state_file(config: dict, root: str, name: str) -> str:
    return os.path.join(root, config.get("state_dir", DEFAULT_STATE_DIR), name)


def is_cold(config: dict, root: str, config_path: str | None = None) -> bool:
    """Whether answering would mean a full build rather than a cheap refresh.

    Not merely "is there a cache file". A cache written by an older version, or by a
    different `relink.py`, is discarded on read — so it exists and is worth nothing, and
    the counts standing next to it describe a definition of a link that no longer holds.
    The one-line form uses this to decide whether what it found on disk is worth standing
    behind at all: a graph published a moment ago over a cache since invalidated is
    recent and wrong, and recency alone would let it through. A missing `graph.json`
    counts too: it is what the waiting call reads its numbers from.

    The config is the third way the same thing happens. Widen `scan_roots`, rename the
    self-index marker, exclude one directory more in the linter's config, and every count
    in the published graph can move while every knowledge file stands still — nothing in
    a content-keyed cache would notice. So the fingerprint of the configuration is
    compared as well, and a graph built under a different one is treated as cold.
    """
    published = read_graph(state_file(config, root, "graph.json"))
    if published is None:
        return True
    if published.get("config") != config_fingerprint(config, root, config_path):
        return True
    try:
        with open(state_file(config, root, "cache.json"), "r", encoding="utf-8") as fh:
            blob = json.load(fh)
    except (OSError, ValueError):
        return True
    return not (blob.get("version") == CACHE_VERSION
                and blob.get("relink") == relink_fingerprint())


def read_graph(path: str) -> dict | None:
    """The counts a build published, or None when there is nothing usable to read."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            blob = json.load(fh)
    except (OSError, ValueError):
        return None
    return blob if blob.get("version") == CACHE_VERSION and "counts" in blob else None


def await_graph(path: str, budget: float, state_dir: str) -> dict | None:
    """Wait for a detached build to publish its counts, up to the budget.

    Waiting on `graph.json` rather than on the cache is what keeps the first call from
    doing the work twice: the counts are already in that file, so there is nothing left
    to compute once it appears. Only ever called when there was nothing to read — an
    artefact already on disk is never waited for, and never called fresh.

    There are two ways to stop early, and the second one matters as much as the first:
    the counts appear, or the lock is gone. The build gives its lock back on every way
    out of its process, so a lock that has vanished with nothing published says the build
    is over and failed — a `relink.py` that would not load, a spawn that never started.
    Sleeping out the rest of the budget for it would turn one failed build into a stall
    on every call until the stale threshold. The file is read before the lock is checked,
    because publishing happens before releasing: nothing can be missed that way round.
    """
    deadline = time.time() + budget
    while True:
        blob = read_graph(path)
        if blob is not None:
            return blob
        if not os.path.exists(lock_path(state_dir)):
            return None      # nobody is building any more, and nothing was published
        if time.time() >= deadline:
            return None
        time.sleep(0.2)


def published_age(path: str) -> float | None:
    """How long ago the graph on disk was published, or None when there is none."""
    try:
        return max(0.0, time.time() - os.path.getmtime(path))
    except OSError:
        return None


def line_answer(config: dict, root: str, config_path: str) -> None:
    """Print the one-line answer — without ever building in the process that prints it.

    This is the one form on a render path. A status line is drawn every turn, and the
    refresh behind the other commands walks and hashes the whole base whether or not
    anything changed: measured at around three seconds on eight thousand files, which is
    three seconds of every render, and unbounded besides — the budget used to apply only
    when there was no cache at all, so exactly the case the documentation promised was
    covered was the one that was not. So the one-line form reads what the last build
    published and hands any rebuilding to a detached process. Every other command still
    refreshes before it answers, because none of them is drawn on a timer.

    `line_max_age_seconds` is the whole of the trade. Inside that window the published
    counts are the answer and nothing is started; outside it the counts still go out at
    once, labelled as being rebuilt, and the build runs for whoever asks next. So the
    line is never older than one window plus one build, and never costs more than a file
    read.

    The budget is what the repository declares it will tolerate when there is nothing to
    print at all: under it, a first call gets real numbers; over it, the line says the
    graph is not there yet. Either way nobody waits longer than the number in the config.

    Cold does not always mean empty. A cache discarded for its version, its `relink.py`
    fingerprint or the configuration it was built under leaves the last build's
    `graph.json` behind, and those counts are worth printing — they are simply known to
    be out of date, which is why a rebuild was just launched. They go out at once,
    labelled as being rebuilt, and the next call reads the new ones.

    Nothing on this path is ever labelled `fresh`, including the branch inside the age
    window. That word says the numbers were checked against the files, and this form
    checks nothing by design: a link written seconds after a build is already missing
    from counts that are seconds old. What the line can prove is when they were
    published, so that is what it says — see `age_label`.
    """
    state_dir = os.path.join(root, config.get("state_dir", DEFAULT_STATE_DIR))
    thresholds = config.get("thresholds") or {}
    budget = float(thresholds.get("build_seconds") or 0)
    # `is None`, not truthiness: `line_max_age_seconds: 0` is a repository saying "never
    # serve a published build without starting a rebuild behind it", and reading that as
    # "unset" would answer it with the default minute — the opposite instruction.
    declared = thresholds.get("line_max_age_seconds")
    max_age = float(DEFAULT_LINE_MAX_AGE if declared is None else declared)
    path = state_file(config, root, "graph.json")
    published = read_graph(path)          # read before the rebuild can replace it
    age = published_age(path)
    if (published is not None and age is not None and age <= max_age
            and not is_cold(config, root, config_path)):
        print(line_from_counts(published["counts"], age_label(age)))
        return
    token = take_lock(state_dir, stale_after=lock_stale_after(budget))
    if token:
        start_background_build(config_path, root, state_dir, token)
    if published is not None:
        print(line_from_counts(published["counts"], "rebuilding"))
        return
    blob = await_graph(path, budget, state_dir)
    if blob is None:
        print(ABSENT_LINE)
        return
    print(line_from_counts(blob["counts"], age_label(published_age(path) or 0.0)))


# --- entry point -------------------------------------------------------------

def main(argv: list[str]) -> int:
    # The shared flags are attached to the top level AND to every subcommand, so that
    # `graph.py stats --line --config X` works as readily as `graph.py --config X stats`.
    # A hook writes the first form without thinking about it, and argparse would
    # otherwise reject it. SUPPRESS keeps the two copies from fighting: an option absent
    # from the command line sets no attribute at all, so whichever side supplied it wins
    # instead of the subcommand's default silently overwriting the top level's value.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS,
                        help="path to config.yaml (default: next to this script)")
    common.add_argument("--root", default=argparse.SUPPRESS,
                        help="repository root (default: git rev-parse)")
    common.add_argument("--rebuild", action="store_true", default=argparse.SUPPRESS,
                        help="recompute everything, ignoring the cache")
    common.add_argument("--release-lock", metavar="TOKEN", default=argparse.SUPPRESS,
                        help=argparse.SUPPRESS)   # internal: the token this build holds
    common.add_argument("--lock-dir", metavar="DIR", default=argparse.SUPPRESS,
                        help=argparse.SUPPRESS)   # internal: where that token was taken
    common.add_argument("--limit", type=int, default=argparse.SUPPRESS,
                        help="how many rows a list prints (default 15)")
    parser = argparse.ArgumentParser(
        prog="context-graph", parents=[common],
        description="The explicit link graph between knowledge base files.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_links = sub.add_parser("links", parents=[common],
                             help="inbound and outbound links of one file")
    p_links.add_argument("file")
    sub.add_parser("orphans", parents=[common],
                   help="files with no inbound link at all")
    sub.add_parser("bridges", parents=[common],
                   help="edges crossing an entity boundary, by entity pair")
    sub.add_parser("map", parents=[common],
                   help="size distribution: nodes, edges, hubs, entities")
    p_stats = sub.add_parser("stats", parents=[common], help="state of the graph")
    p_stats.add_argument("--line", action="store_true",
                         help="one sentence, for a status line or session hook")
    p_report = sub.add_parser("report", parents=[common],
                              help="write the Markdown report into the state directory")
    p_report.add_argument("--detach", action="store_true",
                          help="start the build in a process nobody waits for and return "
                               "(the pre-commit hook's form)")
    args = parser.parse_args(argv)
    config_path = getattr(args, "config", DEFAULT_CONFIG)
    limit = getattr(args, "limit", 15)

    # Set only on the detached build the cold path spawned. This process holds the lock
    # and owes it back on EVERY way out, not only on the way out through a build that
    # worked: a config that cannot be read, a relink that will not load, an exception
    # halfway through — each used to end the process before the release and leave the
    # lock standing until it went stale, with every status line in between waiting out
    # the full budget for a build that was no longer running.
    token = getattr(args, "release_lock", None)
    # The directory the token was taken in, sent along with it. Not derived from the
    # config here, because two of the three ways out are ways out of reading the config.
    lock_dir = getattr(args, "lock_dir", None)
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        # A config that exists and is broken is not the same as no config, and must not
        # be answered with the silence owed to a repository that never configured one:
        # the pre-commit block reads the exit code, and 0 here would leave a stale graph
        # behind without a word.
        sys.stderr.write(f"context-graph: {exc}\n")
        if token:
            drop_lock(released_in(lock_dir, getattr(args, "root", None)), token)
        return 2
    if config is None:
        if token:
            drop_lock(released_in(lock_dir, getattr(args, "root", None)), token)
        return 0            # no config: this repository has no graph, so say nothing
    root = repo_root(getattr(args, "root", None))
    try:
        # Before building, because the point is not to build here at all: only the
        # one-line form is on a render path, so only it refuses to wait — cold or warm,
        # since a warm refresh costs the same walk over every file and used to run
        # synchronously past the very budget that exists to stop it.
        if (args.command == "stats" and getattr(args, "line", False)
                and not getattr(args, "rebuild", False)):
            line_answer(config, root, config_path)
            return 0
        if args.command == "report" and getattr(args, "detach", False) and not token:
            return detach_report(config, root, config_path)
        state = build(config, root, rebuild=getattr(args, "rebuild", False),
                      config_path=config_path)
        if state is None:
            # relink.py would not load, so there is no definition of a link to build
            # against. Not the state of the knowledge base — a broken installation, and
            # the same case as a config that will not parse: the pre-commit block reads
            # the exit code and silences stderr, so 0 here left a stale graph behind
            # without a word, which is precisely what the graph is meant to prevent.
            return 2
        if args.command == "links":
            return cmd_links(state, args.file)
        if args.command == "orphans":
            return cmd_orphans(state, limit)
        if args.command == "bridges":
            return cmd_bridges(state, limit)
        if args.command == "map":
            return cmd_map(state, limit)
        if args.command == "stats":
            return cmd_stats(state, getattr(args, "line", False))
        if args.command == "report":
            return cmd_report(state, limit)
        return 2
    finally:
        if token:
            # `lock_dir` first even here, where the config did load: it says where the
            # claim was actually taken, while the config only says where a claim taken
            # now would go. Those differ if the config was edited after the spawn, and
            # then the lock that exists is the one this process does not release.
            drop_lock(released_in(lock_dir, getattr(args, "root", None), config, root),
                      token)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
