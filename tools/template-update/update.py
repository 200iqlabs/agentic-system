#!/usr/bin/env python3
"""Take new versions of the tools from the template this knowledge base was created from.

A repository made with "Use this template" has no link back to the template: no shared
history, no "Sync fork" button, nothing to pull. A fork would have that link, but a fork
of a public repository cannot be private, and a knowledge base has to be. So the template
keeps changing every week and every repository made from it stays on the day it was made.

This script is the way back. It clones the template — for a client, the vendor's private
repository of foundation releases — compares it with this repository and replaces the
template's files under the foundation paths: the tools (`tools/`, `skills/`,
`.claude/commands/`), the rules core and identity (`FOUNDATION.md`, `IDENTITY.md`), the
hook starters (`.githooks/`) and the foundation's per-path rules.
The foundation rule store (`rules.yaml`) is merged, not replaced: the counters the client
raised survive the release's new text. Outside the foundation paths it writes one thing: the
lines of the template's `.gitattributes` that yours lacks, appended at its end — the tools
rely on them (a shell script checked out with CRLF breaks), and your own lines are never
changed or reordered. Your knowledge (`context/`, `departments/`, `company/`) and the lesson
banks (`lessons/`) are never replaced, and `CLAUDE.md` is only compared, because they carry
your own work. The one way the update changes a file you write is a migration the release
carries (`tools/template-update/migrations/`): when a release changes the shape of a register
or a store you fill in, its migration rewrites your file in the new shape and keeps every
value — listed in the plan first, run after the release's files are written. After `--apply`
it gives a foundation skill that arrived its empty lesson bank, rebuilds the settings block
when its sources changed, and writes the deployment's self-description
(`.foundation/manifest.yaml`).

Five properties are deliberate:

  plan first   Without `--apply` nothing is written: you see what would be added,
               replaced and removed, and what is left alone and why.
  keep         The files `/setup` and you fill in — the task contract, the tool
               configurations — are on the `keep` list. They are added when missing and
               never overwritten; a difference is reported, with the top-level keys the
               template has and yours lacks.
  hands off    A file with uncommitted changes is skipped. So is a tool file changed here
               since the last update — told apart by the fingerprint the last `--apply`
               recorded in `tools/template-update/synced.json`.
  evidence     A file is removed only when the last update recorded it as the template's,
               the template no longer has it, and nobody changed it here. Your own files
               in the same directories are never touched.
  selective    `--only <path>` limits the run to the given files or directories.

Before its first write `--apply` keeps a restore point in this clone's git directory, and `--rollback` returns every
file the last update changed to what it was before — an update an older script wrote, which kept no restore point, is
found from the history of `synced.json`. Like the update, the rollback shows its plan first and writes with `--apply`.

Usage:
    tools/py tools/template-update/update.py                       # plan, write nothing
    tools/py tools/template-update/update.py --apply               # write
    tools/py tools/template-update/update.py --rollback [--apply]  # back to before the last update
    tools/py tools/template-update/update.py --only tools/tasks
    tools/py tools/template-update/update.py --source ../kb-template --ref main

A repository that does not have this script yet runs it from a clone of the template:

    git clone https://github.com/200iqlabs/agentic-system ../kb-template
    ../kb-template/tools/py ../kb-template/tools/template-update/update.py --target .

Exit: 0 when the plan was shown or applied; 2 on a usage, git or source error, or when a
migration of your files cannot run (nothing is written). Console output is English — it
leaves no trace in the repository.
"""

from __future__ import annotations

import argparse
import ast
import datetime as _dt
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

try:
    import yaml
except ImportError:  # pragma: no cover - environment guard
    sys.exit(
        "template-update: missing dependency PyYAML — the script was started without tools/py,\n"
        "  which falls back to the copy bundled in tools/_vendor/. Run it as:\n"
        "    tools/py tools/template-update/update.py [args]\n"
        "  or install PyYAML into this interpreter:  pip install pyyaml"
    )

CONFIG_PATH = "tools/template-update/config.yaml"
STATE_PATH = "tools/template-update/synced.json"
# The config's list of paths the template kept once and keeps no longer — taken off the merged `keep` list.
NO_LONGER_KEPT = "no_longer_kept"
# The deployment's one update station: `update_station` in the deployment file beside this tool, in the repository
# being updated. Only there does `--apply` write — two stations that both write the update fight over the record,
# the deployment's self-description and the foundation rule store (gap L13 of the update tests of 24.10.2026).
DEPLOYMENT_FILE = "tools/template-update/deployment.yaml"
UPDATE_STATION_KEY = "update_station"
# The tools/ this script ships in — the readers of the deployment file and of the station file are borrowed from it.
CODE_ROOT = Path(__file__).resolve().parents[1]
# The installed hook runs the hook file of the tree being committed, so only a change to
# the installer itself calls for installing again.
HOOK_INSTALLER = "tools/hooks/install.sh"
ATTRIBUTES = ".gitattributes"

# Used only when neither the template nor this repository carries `config.yaml` — a
# template published before this tool existed. The shipped config says the same.
DEFAULT_SOURCE = "https://github.com/200iqlabs/agentic-system"
DEFAULT_REF = "main"
DEFAULT_PATHS = ["tools/", "skills/", ".claude/commands/"]
DEFAULT_KEEP = [
    "tools/tasks/schema.yaml",
    "tools/context-lint/config.yaml",
    "tools/context-graph/config.yaml",
    CONFIG_PATH,
]
DEFAULT_COMPARE = ["CLAUDE.md", ".gitignore"]
# A file beside this tool that marks the repository the foundation and the template are built in: its `tools/` are
# the source of what the template ships, so an update must never pull the template into them.
SOURCE_MARKER = "source-repository.md"
# The foundation rule store. Merged rule by rule instead of replaced: a client raises the counters of foundation
# rules (tools/rules/counter.py), and its own rules belong in its own store.
RULE_STORE = "rules.yaml"
# Tags of a foundation release, the same name in the vendor's repository and in the repository of releases.
RELEASE_TAGS = "wydanie-*"
# Steps run in this repository after `--apply`, each skipped when its script is not here.
LESSON_BANK = "skills/sa-skill-creator/scripts/lesson_bank.py"
SETTINGS = "tools/settings/settings.py"
# Migrations of the files the client writes (registers, task headers, stores), shipped with the release: a
# script `NNNN-<slug>.py` in this folder, run in the order of the names (contract: MIGRATIONS/README.md).
MIGRATIONS = "tools/template-update/migrations"
MIGRATION_NAME = re.compile(r"^\d{4}-[a-z0-9][a-z0-9-]*\.py$")
MIGRATION_TIMEOUT = 600  # seconds for one run of one migration
# Never a migration's to write: git itself, the update's own record, and the history — the events ledger and
# the session register are rewritten under new names only by a person's own command.
MIGRATION_OFF_LIMITS = (".git/", STATE_PATH, "events/", "sessions/")
# The restore point `--apply` keeps right before its first write — the commit the update starts from, what was
# uncommitted then and, once the write and its steps are done, every file the update changed. It lies in this clone's
# git directory, never in the tree: nothing to commit, and another clone keeps its own (gap L18 of the update tests of
# 24.10.2026). `--rollback` reads it; an update written by an older script that kept none is found from
# the history of `synced.json` instead.
RESTORE_POINTS = "template-update/restore-points.json"
RESTORE_POINTS_KEPT = 10
UPDATE_RUN_SLACK = 5  # seconds around one update's writes, for an untracked file its record does not name
# Written by an update outside the foundation paths: the merged rule store, the lines of `.gitattributes`, and what the
# steps after the write rebuild — the deployment's self-description and the settings block.
UPDATE_ALSO_WRITES = (STATE_PATH, RULE_STORE, ATTRIBUTES, ".foundation/", ".claude/settings.json")
# The lesson banks: an update only ever creates one, for a foundation skill that arrived — never writes one that is there.
LESSON_BANKS = "lessons/"
# History is never rolled back — not the events ledger, not the session register, not the consent given for the update.
NEVER_ROLLED_BACK = ("events/", "sessions/")
# Steps this station owes the files an update or a rollback changed, shown with their commands, never run: each writes
# outside what git tracks, or a file that is the person's (gaps N2, N3 and L12 of the update tests).
SYNC_SKILLS = "tools/sync-skills.sh"
LINKED = ("skills/", "tools/skill-links/", SYNC_SKILLS)

LINK_NOTE = "a link (symbolic link or junction) on the way here — not followed, nothing written"
UNCOMMITTED_NOTE = ("uncommitted changes, or an untracked or ignored file, here — commit, "
                    "stash or move it, then run again")

# Report order, and the word that opens each line.
ACTIONS = ["ADD", "UPDATE", "MERGE", "REMOVE", "APPEND", "MIGRATE", "KEEP", "SKIP", "CONFLICT", "LOCAL", "DIFFERS"]
# The actions that write a file of the template's, or a line of its `.gitattributes`.
WRITES = ("ADD", "UPDATE", "MERGE", "REMOVE", "APPEND")


class UpdateError(Exception):
    """A usage, git or source problem. Nothing has been written when it is raised."""


@dataclass
class Item:
    action: str
    path: str
    note: str = ""
    # For ADD/UPDATE/MERGE/REMOVE/APPEND: the fingerprint of the file here when the plan was
    # made (None when absent). `apply` refuses to write if it no longer matches.
    seen: str | None = None
    # For APPEND: the text written at the end of the file. For MERGE: the whole new file.
    text: str = ""
    # For a line a migration brought (MIGRATE, or the SKIP or CONFLICT that holds it back): the migration's
    # path in the release.
    migration: str = ""


@dataclass
class Plan:
    items: list[Item] = field(default_factory=list)
    # Files that differ from the template's and that this update has nothing to write into: the merged rule store
    # with what was done here in it. Recorded as they are, like a file the update merged.
    settled: set[str] = field(default_factory=set)
    # Values written here that the merge of the rule store overwrites or drops (rule_backup.py), and the file `--apply`
    # kept them in before writing the store.
    backup: list = field(default_factory=list)
    backup_file: Path | None = None

    def add(self, action, path, note="", seen=None, text="", migration=""):
        self.items.append(Item(action, path, note, seen, text, migration))

    def of(self, action):
        return [i for i in self.items if i.action == action]


# -- git and files ---------------------------------------------------------------------


def git(repo, *args):
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip()
        raise UpdateError(f"git {' '.join(args)} failed in {repo}: {msg}")
    return proc.stdout.decode("utf-8", "replace")


def ls_files(repo):
    return [p for p in git(repo, "ls-files", "-z").split("\0") if p]


def literal(path):
    """A path as a pathspec git takes word for word — no glob in a file name read as a pattern."""
    return f":(literal){path}"


class DirtySet(set):
    """Paths git reported as not clean. An entry ending in `/` is a whole directory — git
    may report an ignored or untracked directory instead of its files — and covers every
    path under it. `fold` makes the match case-insensitive where the file system is: there
    `skills/research/SKILL.md` opens the user's `skills/Research/SKILL.md`."""

    def __init__(self, items=(), fold=None):
        super().__init__(items)
        self.fold = fold or (lambda s: s)

    def __contains__(self, path):
        p = self.fold(str(path))
        return any(self.fold(d) == p or (d.endswith("/") and p.startswith(self.fold(d)))
                   for d in self)


def folding(repo):
    """How this repository compares names: case-insensitively where git says the file
    system is (`core.ignorecase`, the default on Windows and macOS)."""
    try:
        ignore = git(repo, "config", "--type=bool", "core.ignorecase").strip() == "true"
    except UpdateError:  # unset: git's default is false
        ignore = False
    return str.casefold if ignore else (lambda s: s)


def dirty_paths(repo, paths, fold=None):
    """Paths under `paths` with uncommitted changes, untracked and ignored files included —
    each would be lost if overwritten. Ignored files count too: a file kept out of git on
    purpose is still somebody's."""
    out = git(repo, "status", "--porcelain", "-z", "--untracked-files=all",
              "--ignored=traditional", "--", *paths)
    entries = out.split("\0")
    paths = DirtySet(fold=fold)
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        paths.add(path)
        if "R" in status or "C" in status:  # rename/copy: the next entry is the origin
            paths.add(entries[i])
            i += 1
    return paths


EXEC, PLAIN = "100755", "100644"


def index_modes(repo):
    """git's mode of every tracked file — `100644` or `100755` for a regular file. The
    index is the one place a Windows checkout keeps the executable bit."""
    modes = {}
    for entry in git(repo, "ls-files", "-s", "-z").split("\0"):
        if "\t" in entry:
            meta, path = entry.split("\t", 1)
            modes[path] = meta.split(" ", 1)[0]
    return modes


def reads_file_mode(repo) -> bool:
    """Whether git takes the executable bit from the file system here (off on Windows)."""
    try:
        return git(repo, "config", "--type=bool", "core.fileMode").strip() != "false"
    except UpdateError:  # unset: git's default is true
        return True


def local_mode(kb: Path, path, modes, file_mode: bool):
    """The mode git would record for `path` here: the file system's bit where git reads
    it, the index otherwise. None for an untracked file on a system without the bit."""
    target = kb / path
    if file_mode and target.is_file():
        return EXEC if os.stat(target).st_mode & 0o111 else PLAIN
    return modes.get(path)


def entry(record):
    """A `synced.json` entry as (fingerprint, mode, was).

    `fingerprint:mode` — the content and the mode the update left. `fingerprint:mode:was`
    — where git ignores the file system bit and the index held `was` when the report asked
    the user to stage `mode`; until they do, the index still shows `was`, which is a step
    not yet taken rather than a local change. Entries written before modes were recorded
    carry the fingerprint alone; their mode is unknown and not compared."""
    parts = str(record).split(":")
    fp = parts[0]
    mode = parts[1] if len(parts) > 1 and parts[1] else None
    was = parts[2] if len(parts) > 2 and parts[2] else None
    return fp, mode, was


def normalized(data: bytes) -> bytes:
    """Text compares without line endings: Windows checkouts turn LF into CRLF."""
    return data if b"\0" in data else data.replace(b"\r\n", b"\n")


def fingerprint(path: Path) -> str:
    return hashlib.sha256(normalized(path.read_bytes())).hexdigest()


def same(a: Path, b: Path) -> bool:
    return normalized(a.read_bytes()) == normalized(b.read_bytes())


def has_crlf(path: Path) -> bool:
    data = path.read_bytes()
    return b"\0" not in data and b"\r\n" in data


def pinned_lf(repo, paths):
    """The paths whose attributes in `repo` pin LF line endings (`eol=lf`, `text` not
    unset). For such a file the line endings are part of the content: a shell script
    checked out with CRLF — `core.autocrlf=true`, before the attribute reached this
    repository — breaks at its shebang, so "the same text" is not the same file."""
    if not paths:
        return set()
    proc = subprocess.run(["git", "-C", str(repo), "check-attr", "-z", "--stdin", "text", "eol"],
                          input="\0".join(paths).encode("utf-8"), capture_output=True)
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip()
        raise UpdateError(f"git check-attr failed in {repo}: {msg}")
    fields = proc.stdout.decode("utf-8", "replace").split("\0")
    attrs = {}
    for i in range(0, len(fields) - 2, 3):
        path, name, value = fields[i:i + 3]
        attrs.setdefault(path, {})[name] = value
    return {p for p, a in attrs.items() if a.get("eol") == "lf" and a.get("text") != "unset"}


# -- .gitattributes --------------------------------------------------------------------


def attribute_key(line):
    """A `.gitattributes` line as (pattern, attributes): spacing and the order of the
    attributes do not change what it says."""
    parts = line.split()
    return parts[0], tuple(sorted(parts[1:]))


def attribute_blocks(text):
    """The template's `.gitattributes` as blocks of (comment lines, attribute lines) — the
    comment that explains a group of lines travels with them. A blank line or a comment
    after attribute lines starts a new block; a comment with no lines after it explains
    nothing that could be appended, and is dropped."""
    blocks, comments, lines = [], [], []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or (line.startswith("#") and lines):
            if lines:
                blocks.append((comments, lines))
            comments, lines = [], []
        if line:
            (comments if line.startswith("#") else lines).append(line)
    if lines:
        blocks.append((comments, lines))
    return blocks


def plan_attributes(kb: Path, tpl: Path, tpl_modes, plan: Plan, fold):
    """The lines of the template's `.gitattributes` that the one here lacks, appended at
    its end — the one file outside the tool paths the update writes. The tools rely on
    those lines (a script checked out with CRLF breaks), and a repository created before
    a line was added would never get it otherwise. Lines here are never changed or
    reordered. A line here with the same pattern and other attributes is yours: it is kept,
    the template's line is not appended — it would override yours — and both are reported.
    Nothing is recorded in the state: a line already here is the evidence."""
    theirs = tpl / ATTRIBUTES
    if tpl_modes.get(ATTRIBUTES) != PLAIN or theirs.is_symlink() or not theirs.is_file():
        return
    try:
        blocks = attribute_blocks(theirs.read_bytes().decode("utf-8"))
    except UnicodeDecodeError:
        plan.add("SKIP", ATTRIBUTES, "the template's file is not UTF-8 text — nothing written")
        return
    if not blocks:
        return
    reason = blocked(kb, ATTRIBUTES)
    if reason:
        plan.add("SKIP", ATTRIBUTES, reason)
        return
    mine = kb / ATTRIBUTES
    data = mine.read_bytes() if mine.is_file() else b""
    try:
        here = data.decode("utf-8")
    except UnicodeDecodeError:
        plan.add("SKIP", ATTRIBUTES, "not UTF-8 text here — nothing written")
        return

    have, by_pattern = set(), {}
    for raw in here.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            have.add(attribute_key(line))
            by_pattern[attribute_key(line)[0]] = line  # the last one wins, as in git
    missing = []
    for comments, lines in blocks:
        need = []
        for line in lines:
            key = attribute_key(line)
            if key in have:
                continue
            if key[0] in by_pattern:
                plan.add("DIFFERS", ATTRIBUTES, f"`{by_pattern[key[0]]}` here, `{line}` in the "
                                                "template — yours kept, review it")
            else:
                need.append(line)
        if need:
            missing.append((comments, need))
    if not missing:
        return
    if ATTRIBUTES in dirty_paths(kb, [ATTRIBUTES], fold):
        plan.add("SKIP", ATTRIBUTES, UNCOMMITTED_NOTE)
        return

    # Written in the file's own line endings, after a blank line that keeps it apart
    # from the lines above — which stay byte for byte as they are.
    body = here.replace("\r\n", "\n")
    lead = ""
    if body.strip():
        lead = "" if body.endswith("\n") else "\n"
        if not (body + lead).endswith("\n\n"):
            lead += "\n"
    text = lead + "\n\n".join("\n".join(c + n) for c, n in missing) + "\n"
    if b"\r\n" in data:
        text = text.replace("\n", "\r\n")
    added = [f"`{line}`" for _, need in missing for line in need]
    plan.add("APPEND", ATTRIBUTES,
             f"lines the template's tools rely on, added at the end: {', '.join(added)}",
             seen=fingerprint(mine) if mine.is_file() else None, text=text)


def under(path, prefixes):
    for p in prefixes:
        p = p.strip().replace("\\", "/").removeprefix("./")
        if path == p.rstrip("/") or path.startswith(p.rstrip("/") + "/"):
            return True
    return False


def through_link(root: Path, rel: str) -> bool:
    """True when `root/rel`, or a directory on the way to it, is a link — a symbolic link
    or a Windows junction. Writing or removing there could land outside the repository,
    so the plan skips it instead of following it."""
    real_root = os.path.realpath(root)
    here, expected = root, real_root
    for part in rel.split("/"):
        here, expected = here / part, os.path.join(expected, part)
        if not os.path.lexists(here):
            return False
        if here.is_symlink() or (os.path.normcase(os.path.realpath(here))
                                 != os.path.normcase(expected)):
            return True
    return False


def blocked(root: Path, rel: str):
    """Why `root/rel` cannot be written safely, or None. A link on the way, a file where
    the template needs a folder, or a folder where it has a file — each would either
    redirect the write or abort it halfway."""
    if through_link(root, rel):
        return LINK_NOTE
    parts = rel.split("/")
    here = root
    for part in parts[:-1]:
        here = here / part
        if os.path.lexists(here) and not here.is_dir():
            return "a file stands where the template needs a folder — nothing written"
    target = root / rel
    if os.path.lexists(target) and not target.is_file():
        return "a folder (or other non-file) stands where the template has a file — nothing written"
    return None


def read_yaml(path: Path):
    """A YAML file for the `KEEP` note only — unreadable means "no key list", never a crash:
    the user's own config may be in another encoding, and it is not ours to judge."""
    if not path.is_file():
        return None
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError, OSError):
        return None


def missing_keys(local: Path, template: Path):
    mine, theirs = read_yaml(local), read_yaml(template)
    if not isinstance(mine, dict) or not isinstance(theirs, dict):
        return []
    return [k for k in theirs if k not in mine]


# -- settings --------------------------------------------------------------------------


def load_config(root: Path, where: str):
    """The update's config, or {} when there is none. A config that exists and cannot be
    read stops the run: read as empty, it would drop the `keep` list and let `--apply`
    overwrite exactly the files somebody protected."""
    path = root / CONFIG_PATH
    if not os.path.lexists(path):
        return {}
    if not path.is_file():
        raise UpdateError(f"{CONFIG_PATH} in {where} exists but is not a readable file — "
                          "fix it first; without it the update cannot tell which files are yours")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise UpdateError(f"{CONFIG_PATH} in {where} cannot be read ({exc}) — fix it first; "
                          "without it the update cannot tell which files are yours")
    except yaml.YAMLError as exc:
        raise UpdateError(f"{CONFIG_PATH} in {where} is not valid YAML ({exc}) — fix it "
                          "first; without it the update cannot tell which files are yours")
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise UpdateError(f"{CONFIG_PATH} in {where} must be a mapping of settings")
    for key in ("source", "ref"):
        if key in data and not isinstance(data[key], str):
            raise UpdateError(f"{CONFIG_PATH} in {where}: `{key}` must be a string")
    for key in ("paths", "keep", NO_LONGER_KEPT, "compare"):
        value = data.get(key)
        if value is not None and not (isinstance(value, list)
                                      and all(isinstance(v, str) for v in value)):
            raise UpdateError(f"{CONFIG_PATH} in {where}: `{key}` must be a list of paths, "
                              "one `- path` per line")
    return data


def union(*lists):
    seen = []
    for items in lists:
        for item in items or []:
            if item not in seen:
                seen.append(item)
    return seen


# The only places the template owns: the tools, and the foundation's files beside them —
# the rules core and identity, the hook starters, the per-path rules, the rule store, and the
# registers in the root (`registry/`), whose files of the client are on the `keep` list.
# A `paths` entry must lie inside one of them, so no config — stale, mistyped or
# shipped by a compromised template — can hand the update `context/`, `company/`,
# `AGENTS.md`, `CLAUDE.md`, `.gitignore`, `.claude/settings*`, the lesson banks or git itself.
TOOL_ROOTS = ("tools/", "skills/", ".claude/commands/")
FOUNDATION_ROOTS = (*TOOL_ROOTS, ".githooks/", ".claude/rules/", "FOUNDATION.md", "IDENTITY.md", "placement.yaml",
                    RULE_STORE, "registry/", "inbox/README.md")
# Inside a root, yet the client's: the deployment's own per-path rules.
CLIENT_INSIDE = (".claude/rules/company/",)


def check_paths(paths):
    """Refuse a `paths` entry outside the foundation roots, or one that climbs out with `..`."""
    for raw in paths:
        p = raw.strip().replace("\\", "/").removeprefix("./")
        parts = [x for x in p.split("/") if x]
        if (not parts or p.startswith("/") or ":" in parts[0] or ".." in parts
                or not under(p, FOUNDATION_ROOTS) or under(p, CLIENT_INSIDE)):
            raise UpdateError(f"`paths` holds `{raw}`, which lies outside the foundation the template "
                              f"owns ({', '.join(FOUNDATION_ROOTS)}) — fix {CONFIG_PATH}")


def effective_settings(shipped, local):
    """The template's lists merged with this repository's, `paths` checked. An entry the template lists under
    `no_longer_kept` leaves the merged `keep` list even when this repository's copy of the config still names it:
    that copy is on its own `keep` list, so without this the union would keep a path the template stopped keeping
    in every repository that ever took it (the rhythm declarations, gap L10 of the update tests of 24.10.2026)."""
    def bare(entry):
        return entry.strip().replace("\\", "/").removeprefix("./").rstrip("/")

    dropped = {bare(entry) for entry in shipped.get(NO_LONGER_KEPT) or []}
    keep = union(shipped.get("keep") or DEFAULT_KEEP, local.get("keep"))
    settings = {
        "paths": union(shipped.get("paths") or DEFAULT_PATHS, local.get("paths")),
        "keep": [entry for entry in keep if bare(entry) not in dropped],
        "compare": union(shipped.get("compare") or DEFAULT_COMPARE, local.get("compare")),
        NO_LONGER_KEPT: sorted(dropped),
        # The entries this repository's own copy still keeps although the template no longer does: named in the
        # plan, so the person can take the line out of their file.
        "unkept_here": [entry for entry in local.get("keep") or [] if bare(entry) in dropped],
    }
    check_paths(settings["paths"])
    return settings


def load_state(root: Path):
    path = root / STATE_PATH
    if not path.is_file():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise UpdateError(f"{STATE_PATH} is not valid JSON ({exc}) — fix or delete it")
    if not isinstance(state, dict) or not isinstance(state.get("files"), dict):
        raise UpdateError(f"{STATE_PATH} has no `files` map — fix or delete it")
    return state


def foundation_version(root: Path) -> str | None:
    """The foundation version this repository stands on: the template commit and the date
    of the last `--apply`, from the record that run left. None when there is no readable
    record — a repository that never took an update, or one that holds the template in its
    own tree.

    The one way in for every other tool (an incident report names this version). The
    deployment's self-description is to grow out of this record; when the version moves
    there, this function reads it there and its callers do not change.
    """
    try:
        state = json.loads((Path(root) / STATE_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    commit = str(state.get("commit") or "").strip() if isinstance(state, dict) else ""
    if not commit:
        return None
    date = str(state.get("date") or "").strip()
    return f"{commit[:12]} ({date})" if date else commit[:12]


def foundation_release(root: Path) -> str | None:
    """The name of the foundation release this repository stands on — the `wydanie-*` tag
    the last `--apply` found on the commit it took — or None: no readable record, or a
    commit that carries no release tag. `foundation_version` keeps its shape; this is the
    name to match against the tags of the source."""
    try:
        state = json.loads((Path(root) / STATE_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    release = str(state.get("release") or "").strip() if isinstance(state, dict) else ""
    return release or None


def _code_module(name: str, rel: str):
    """A module of the tools this script ships with, loaded by its path: the deployment file and the station file
    each have one reader, and the update borrows it instead of parsing either file itself."""
    path = CODE_ROOT / rel
    spec = importlib.util.spec_from_file_location(f"template_update_{name}", path) if path.is_file() else None
    if spec is None or spec.loader is None:
        raise UpdateError(f"{path} is missing — the update reads {DEPLOYMENT_FILE} with it")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def update_station(kb: Path):
    """(the station the deployment names as the one that writes the update, this station's name): (None, None) when
    the deployment names none — no file, or an empty `update_station`; this station's name is None when its station
    file (CLAUDE.local.md) names none. An unreadable deployment file stops the run: read as empty, it would let a
    second station write the update."""
    if not (kb / DEPLOYMENT_FILE).is_file():
        return None, None
    deployment = _code_module("deployment", "deployment/deployment.py")
    try:
        wanted = deployment.read(kb / DEPLOYMENT_FILE).get(UPDATE_STATION_KEY)
    except (deployment.DeploymentError, OSError, UnicodeDecodeError) as exc:
        raise UpdateError(f"{DEPLOYMENT_FILE} cannot be read ({exc}) — fix it first; nothing written") from None
    if not wanted:
        return None, None
    identity = _code_module("station_identity", "tasks/station_identity.py")
    try:
        here = identity.find_station(kb)[1]
    except (identity.StationError, OSError, UnicodeDecodeError):
        here = None
    return wanted, here


def station_line(wanted, here) -> str:
    """The plan's line about the update station."""
    if not wanted:
        return (f"Update station: not named — any station may write the update; name the one that does in "
                f"{DEPLOYMENT_FILE} (`{UPDATE_STATION_KEY}`), so that two never write it at once.")
    if wanted == here:
        return f"Update station: {wanted} — this station."
    this = f"this station is {here}" if here else "this station names itself nowhere (no `station:` in CLAUDE.local.md)"
    return (f"Update station: {wanted} — {this}, so --apply writes nothing here; the update comes here from "
            f"{wanted} with the team's changes.")


# -- the rule store --------------------------------------------------------------------


class MergeError(Exception):
    """The rule store cannot be merged safely — the plan says CONFLICT and writes nothing."""


ID_LINE = re.compile(r"^  - id:[ ]*(?P<id>\S+)[ ]*$")
COUNTER_LINE = re.compile(r"^(?P<indent>[ ]+)counter:[ ]*(?P<n>\d+)[ ]*(?P<rest>(?:#.*)?)$")
SOURCE_LINE = re.compile(r"^(?P<indent>[ ]+)source:[ ]*(?P<value>.*)$")
BLOCK_SCALAR = re.compile(r"^[>|](?:[-+][1-9]?|[1-9][-+]?)?[ ]*(?:#.*)?$")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _spans(lines: list[str], which: str) -> dict:
    """id -> (start, end) of each record: from its `  - id:` line to the next line indented
    two spaces or less — the next record, a section comment, a top-level key — without the
    blank lines at its end."""
    spans, i = {}, 0
    while i < len(lines):
        m = ID_LINE.match(lines[i])
        if not m:
            i += 1
            continue
        start, i = i, i + 1
        while i < len(lines) and (not lines[i].strip() or _indent(lines[i]) > 2):
            i += 1
        end = i
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        if m.group("id") in spans:
            raise MergeError(f"rule `{m.group('id')}` stands twice in {which}")
        spans[m.group("id")] = (start, end)
    return spans


def _rules(text: str, which: str):
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise MergeError(f"{which} is not valid YAML ({exc})")
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise MergeError(f"{which} has no list `rules`")
    rules = {}
    for rule in data["rules"]:
        if not isinstance(rule, dict) or not isinstance(rule.get("id"), str):
            raise MergeError(f"{which} has a rule without an id")
        rules[rule["id"]] = rule
    return data, rules


def _counter(rule, rid: str, which: str) -> int:
    value = rule.get("counter")
    if not isinstance(value, int) or isinstance(value, bool):
        raise MergeError(f"rule `{rid}` in {which} has no whole-number `counter`")
    return value


def _source(rule) -> str:
    signal = rule.get("source_signal")
    return " ".join(str(signal.get("source") or "").split()) if isinstance(signal, dict) else ""


def _without_counter(rule):
    """The record without the two fields tools/rules/counter.py changes."""
    rule = json.loads(json.dumps(rule, default=str))
    rule.pop("counter", None)
    if isinstance(rule.get("source_signal"), dict):
        rule["source_signal"].pop("source", None)
    return rule


def _raise_counter(lines: list[str], span, rid: str, count: int, suffix: str) -> None:
    """In the release's record: `counter` set to `count`, and `suffix` added as a new line at
    the end of the `source` block scalar — what tools/rules/counter.py does to a record."""
    start, end = span
    counters = [i for i in range(start, end) if COUNTER_LINE.match(lines[i])]
    if len(counters) != 1:
        raise MergeError(f"rule `{rid}` in the release has {len(counters)} `counter` lines")
    m = COUNTER_LINE.match(lines[counters[0]])
    lines[counters[0]] = f"{m.group('indent')}counter: {count}" + (f" {m.group('rest')}" if m.group("rest") else "")
    if not suffix:
        return
    sources = [i for i in range(start, end) if SOURCE_LINE.match(lines[i])]
    if len(sources) != 1:
        raise MergeError(f"rule `{rid}` in the release has {len(sources)} `source` lines")
    at = sources[0]
    m = SOURCE_LINE.match(lines[at])
    if not BLOCK_SCALAR.match(m.group("value").strip()):
        raise MergeError(f"the `source` of `{rid}` in the release is not a block scalar")
    key, j, body = len(m.group("indent")), at + 1, None
    while j < end and (not lines[j].strip() or _indent(lines[j]) > key):
        if lines[j].strip() and body is None:
            body = _indent(lines[j])
        j += 1
    while j > at + 1 and not lines[j - 1].strip():
        j -= 1
    if body is None:
        raise MergeError(f"the `source` of `{rid}` in the release is an empty block")
    lines.insert(j, " " * body + suffix)


def _header_line(lines: list[str], key: str):
    rx = re.compile(rf"^{key}:")
    hits = [i for i, line in enumerate(lines) if rx.match(line)]
    return hits[0] if len(hits) == 1 else None


def merge_rule_store(base: str | None, ours: str, theirs: str):
    """The foundation rule store after an update, and notes on what the merge kept. The text
    is the release's (`theirs`); what the client did here (`ours`) since the previous release
    (`base`, when the source still has it) survives only in what tools/rules/counter.py and
    the setup do to this store:

    - a counter the client raised is raised by as much in the release's record, and the
      sources the client appended to its `source` are appended there too;
    - a rule the client added here — in neither the previous release nor this one — stays,
      at the end, with a note: its home is the client's own store;
    - a rule the release dropped is dropped here too;
    - the covering role the client set stays; `last_updated` is the later of the two.

    Any other edit of a foundation rule here is not carried over: the notes name it, git
    keeps it, and the vendor takes it into the foundation. Without `base` an edit
    cannot be told from the vendor's, so counters are kept by the higher value and a rule
    found only here is kept. Raises MergeError when a text cannot be read safely."""
    ours, theirs = ours.replace("\r\n", "\n"), theirs.replace("\r\n", "\n")
    o_data, o_rules = _rules(ours, "the store here")
    t_data, t_rules = _rules(theirs, "the release's store")
    b_data, b_rules = _rules(base.replace("\r\n", "\n"), "the previous release's store") if base else (None, None)
    o_lines, lines = ours.split("\n"), theirs.split("\n")
    o_spans, t_spans = _spans(o_lines, "the store here"), _spans(lines, "the release's store")
    if set(o_spans) != set(o_rules) or set(t_spans) != set(t_rules):
        raise MergeError("a rule is written in a form this merge does not read (`  - id:` at two spaces)")

    notes, raises, expected = [], [], {rid: _counter(r, rid, "the release") for rid, r in t_rules.items()}
    for rid in t_rules:
        if rid not in o_rules:
            continue
        o, t = o_rules[rid], t_rules[rid]
        ref = b_rules.get(rid) if b_rules is not None else None
        o_n, t_n = _counter(o, rid, "the store here"), expected[rid]
        if ref is not None:
            raised = o_n - _counter(ref, rid, "the previous release")
            if _without_counter(o) != _without_counter(ref):
                notes.append(f"rule `{rid}` was edited here — the release's text kept; send the edit to "
                             "the vendor")
        else:
            raised = max(0, o_n - t_n)
        if raised <= 0:
            continue
        before = _source(ref if ref is not None else t)
        here = _source(o)
        suffix = here[len(before):].strip() if before and here.startswith(before) else ""
        raises.append((t_spans[rid], rid, t_n + raised, suffix))
        expected[rid] = t_n + raised
        notes.append(f"rule `{rid}`: counter {t_n} → {t_n + raised}, raised here by {raised}")
    for span, rid, count, suffix in sorted(raises, reverse=True):
        _raise_counter(lines, span, rid, count, suffix)

    kept = [rid for rid in o_rules if rid not in t_rules and not (b_rules is not None and rid in b_rules)]
    dropped = [rid for rid in o_rules if rid not in t_rules and rid not in kept]
    for rid in dropped:
        notes.append(f"rule `{rid}` dropped, as the release dropped it")
    if kept:
        while lines and not lines[-1].strip():
            lines.pop()
        for rid in kept:
            start, end = o_spans[rid]
            lines += ["", *o_lines[start:end]]
            expected[rid] = _counter(o_rules[rid], rid, "the store here")
            notes.append(f"rule `{rid}` is only here — kept; its home is company/rules.yaml, move it there")
        lines.append("")

    at, mine = _header_line(lines, "covering_role"), _header_line(o_lines, "covering_role")
    started = (b_data if b_data is not None else t_data).get("covering_role")
    if at is not None and mine is not None and o_data.get("covering_role") != started:
        lines[at] = o_lines[mine]
        notes.append("covering role set here kept")
    at, mine = _header_line(lines, "last_updated"), _header_line(o_lines, "last_updated")
    if at is not None and mine is not None and str(o_data.get("last_updated")) > str(t_data.get("last_updated")):
        lines[at] = o_lines[mine]

    text = "\n".join(lines)
    _, merged = _rules(text, "the merged store")
    got = {rid: _counter(r, rid, "the merged store") for rid, r in merged.items()}
    if got != expected:
        raise MergeError("the merged store does not hold the rules and counters it should — nothing written")
    return text, notes


def rule_backup():
    """The module beside this script that keeps the values a merge of the rule store overwrites."""
    path = Path(__file__).resolve().parent / "rule_backup.py"
    spec = importlib.util.spec_from_file_location("template_update_rule_backup", path) if path.is_file() else None
    if spec is None or spec.loader is None:
        raise UpdateError(f"{path} is missing — the update keeps the values it overwrites in the rule store with it")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# -- plan ------------------------------------------------------------------------------


def plan_rule_store(plan: Plan, path, mine: Path, theirs: Path, base, eol_change=False):
    """The rule store differs from the release's: merged (`merge_rule_store`), or plainly
    replaced when the merge comes out as the release's text, or CONFLICT when it cannot run. A
    merge that comes out as the text already here writes nothing: the last update merged it, and
    a rule only here or a raised counter is no work of this one (the rule is still named, LOCAL).
    Line endings alone make no merge, unless the template pins LF here (`eol_change`)."""
    try:
        ours_text, theirs_text = mine.read_bytes().decode("utf-8"), theirs.read_bytes().decode("utf-8")
        text, notes = merge_rule_store(base, ours_text, theirs_text)
    except UnicodeDecodeError:
        plan.add("CONFLICT", path, "the rule store is not UTF-8 text — merge by hand, nothing written")
        return
    except MergeError as exc:
        plan.add("CONFLICT", path, f"the rule store cannot be merged: {exc} — merge by hand, nothing written")
        return
    keeper = rule_backup()
    plan.backup = keeper.overwritten(base, ours_text, theirs_text, text, path)
    note = "; ".join(n for n in (*notes, keeper.note(plan.backup)) if n)
    if text == theirs_text.replace("\r\n", "\n"):
        plan.add("UPDATE", path, note, seen=fingerprint(mine))
    elif text == ours_text.replace("\r\n", "\n") and not eol_change:
        plan.settled.add(path)
        own = "; ".join(n for n in notes if " is only here" in n)
        if own:
            plan.add("LOCAL", path, own)
    else:
        plan.add("MERGE", path, note or "the release's rules with what was done here", seen=fingerprint(mine),
                 text=text)


def build_plan(kb: Path, tpl: Path, tpl_files, settings, state, only, rule_base=None):
    plan = Plan()
    paths, keep = settings["paths"], settings["keep"]
    recorded = (state or {}).get("files", {})
    fold = folding(kb)
    dirty = dirty_paths(kb, paths, fold)
    tpl_modes, kb_modes = index_modes(tpl), index_modes(kb)
    file_mode = reads_file_mode(kb)
    local_files = ls_files(kb)
    local_by_name = {}
    for p in local_files:
        local_by_name.setdefault(fold(p), p)

    def in_scope(p):
        return under(p, paths) and (not only or under(p, only))

    def changed_here(p):
        """Changed since the last update — content, or the mode git would record."""
        fp, mode, was = entry(recorded[p])
        if fingerprint(kb / p) != fp:
            return True
        now = local_mode(kb, p, kb_modes, file_mode)
        if mode is None or now is None or now == mode:
            return False
        return now != was  # still the mode the report asked to change: not staged yet

    def mode_change(p):
        """`mode 100644 → 100755` when git here would record another mode than the template's."""
        now, want = local_mode(kb, p, kb_modes, file_mode), tpl_modes.get(p)
        if now in (EXEC, PLAIN) and want in (EXEC, PLAIN) and now != want:
            return f"mode {now} → {want}"
        return ""

    template_set = {p for p in tpl_files if in_scope(p)}
    pinned = pinned_lf(tpl, sorted(template_set))

    def eol_change(p):
        """`line endings CRLF → LF` when the template pins LF and the checkout here has CRLF."""
        if p in pinned and (kb / p).is_file() and has_crlf(kb / p):
            return "line endings CRLF → LF, as the template's .gitattributes pins them"
        return ""

    def unkept_note(p):
        """The note on a file under a path the template no longer keeps, while no update has recorded it: kept until
        now, so no fingerprint tells a change made here from an older version of the template's."""
        if p in recorded or not under(p, settings.get(NO_LONGER_KEPT) or []):
            return ""
        return "kept until now, the template's from now on — no record tells a change made here from an older version"

    for path in sorted(template_set):
        mine, theirs = kb / path, tpl / path
        tmode = tpl_modes.get(path)
        if tmode not in (EXEC, PLAIN) or theirs.is_symlink():
            # Judged by git's mode, not the checkout: a symlink cloned where links are off
            # arrives as a plain file, and a submodule as an empty folder.
            plan.add("SKIP", path, f"not a regular file in the template (git mode {tmode}) — not copied")
            continue
        other = local_by_name.get(fold(path))
        if other is not None and other != path:
            plan.add("SKIP", path, f"differs only in letter case from {other} here, and this file "
                                   "system treats them as one file — rename one of them; nothing written")
            continue
        reason = blocked(kb, path)
        if reason:
            plan.add("SKIP", path, reason)
            continue
        if under(path, keep):
            if not mine.exists():
                if path in dirty:
                    plan.add("SKIP", path, UNCOMMITTED_NOTE)
                else:
                    plan.add("ADD", path, "configuration the template ships; yours from now on")
            elif not same(mine, theirs):
                keys = missing_keys(mine, theirs)
                note = "yours, kept; the template's version differs"
                if keys:
                    note += "; keys you lack: " + ", ".join(map(str, keys))
                if path == CONFIG_PATH and settings.get("unkept_here"):
                    note += ("; your `keep` list still names " + ", ".join(settings["unkept_here"])
                             + ", which the template no longer keeps — not kept any more; take the line out")
                plan.add("KEEP", path, note)
            continue
        unchanged = mine.exists() and same(mine, theirs)
        if unchanged and not mode_change(path) and not eol_change(path):
            continue
        if path in dirty:
            plan.add("SKIP", path, UNCOMMITTED_NOTE)
        elif not mine.exists():
            plan.add("ADD", path)
        elif path == RULE_STORE and not unchanged:
            plan_rule_store(plan, path, mine, theirs, rule_base, bool(eol_change(path)))
        elif path in recorded and changed_here(path):
            plan.add("CONFLICT", path,
                     "changed here since the last update and in the template — "
                     "merge by hand, nothing written")
        else:
            # The line-endings note only where they are the reason: with other content
            # changes the note would read as if nothing else changed.
            notes = [mode_change(path), eol_change(path) if unchanged else "", unkept_note(path)]
            plan.add("UPDATE", path, "; ".join(n for n in notes if n), seen=fingerprint(mine))

    template_names = {fold(p) for p in template_set}
    for path in sorted(p for p in local_files if in_scope(p) and fold(p) not in template_names):
        if under(path, keep) or path == STATE_PATH:
            continue
        if path not in recorded:
            plan.add("LOCAL", path, "yours, not in the template — left alone"
                     + ("; the template no longer keeps this path, so a file it shipped under an older name is "
                        "not told apart from yours — remove it if it was the template's" if unkept_note(path) else ""))
        elif blocked(kb, path):
            plan.add("SKIP", path, blocked(kb, path))
        elif path in dirty:
            plan.add("SKIP", path, "dropped from the template, but has uncommitted changes here")
        elif not changed_here(path):
            plan.add("REMOVE", path, "dropped from the template", seen=fingerprint(kb / path))
        else:
            plan.add("SKIP", path, "dropped from the template, but changed here — left in place")

    if not only or under(ATTRIBUTES, only):
        plan_attributes(kb, tpl, tpl_modes, plan, fold)

    if not only:
        for path in settings["compare"]:
            mine, theirs = kb / path, tpl / path
            if theirs.is_file() and (not mine.is_file() or compared(mine) != compared(theirs)):
                plan.add("DIFFERS", path, "the template's version differs — review it, never written")
    return plan


# A block a station's tool keeps in a compared file — `tools/sync-skills.sh` writes the station's links into
# `.gitignore` between `# BEGIN <name> (auto-managed …)` and `# END <name>` — is the station's, not a difference from
# the template; without this every plan shows `DIFFERS .gitignore` (gap L15 of the update tests of 24.10.2026).
MANAGED_BLOCK = re.compile(r"^# BEGIN (\S+) \(auto-managed\b[^\n]*\n.*?^# END \1[ \t]*$\n?", re.M | re.S)


def compared(path: Path) -> list[str]:
    """A compared file as the comparison reads it: line endings, trailing spaces and blank lines aside, and without
    the blocks a station's tool keeps in it."""
    text = MANAGED_BLOCK.sub("", normalized(path.read_bytes()).decode("utf-8", "replace"))
    return [line.rstrip() for line in text.split("\n") if line.strip()]


# -- migrations of the client's files ----------------------------------------------------
#
# A release that changes the shape of a file the client writes — a register, a task header, a store — ships a
# migration that rewrites the file in the new shape and keeps every value in it (README.md → "A file your
# repository writes into"). Every migration is idempotent, so the update runs all the release carries on every
# run, with nothing recorded about which already ran: a file in the new shape is no change. The plan runs them in
# turn on a copy of this repository — each without `--write`, then with it there, so the next one reads its
# result — and lists each file they would rewrite; `--apply` runs them with `--write` here after the template's
# files are written, then once more without it — a second run that still finds work is a fault.


def migrations_in(tpl: Path, tpl_files, tpl_modes):
    """The release's migrations — `NNNN-<slug>.py` directly in MIGRATIONS, regular files — in the order of their
    names. The helper and the tests beside them do not match the name, so they are never run as migrations."""
    found = []
    for path in tpl_files:
        folder, _, name = path.rpartition("/")
        if (folder == MIGRATIONS and MIGRATION_NAME.match(name) and tpl_modes.get(path) in (EXEC, PLAIN)
                and not (tpl / path).is_symlink()):
            found.append(path)
    return sorted(found)


def migration_from(script: Path):
    """`FROM_RELEASE` of a migration — the last release whose files have the old shape — read without running
    it, or None."""
    try:
        tree = ast.parse(script.read_bytes())
    except (SyntaxError, ValueError, OSError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "FROM_RELEASE"
                                                for t in node.targets):
            try:
                value = ast.literal_eval(node.value)
            except ValueError:
                return None
            return value if isinstance(value, str) and value.strip() else None
    return None


def run_migration(tpl: Path, root: Path, script: str, write: bool):
    """One run of a release's migration on the repository at `root` — the plan's copy, or this repository at
    `--apply`: (changes, problem) — the files it would rewrite (or rewrote) as [(path, note)], and a sentence
    when it could not run. Run from the release, so the plan and the write use the same code, with this
    interpreter — the one `tools/py` chose."""
    cmd = [sys.executable, str(tpl / script), str(root), *(["--write"] if write else [])]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    try:
        proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=MIGRATION_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return [], f"did not finish in {MIGRATION_TIMEOUT} s"
    except OSError as exc:
        return [], f"could not start ({exc})"
    if proc.returncode != 0:
        said = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        return [], f"refused (exit {proc.returncode}): {said[-1] if said else 'no message'}"
    try:
        data = json.loads(proc.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return [], "printed something other than its JSON result"
    changes = data.get("changes") if isinstance(data, dict) else None
    if not isinstance(changes, list) or not all(isinstance(c, dict) and isinstance(c.get("path"), str)
                                                for c in changes):
        return [], "printed a result without a list `changes` of {path, note}"
    return [(c["path"].replace("\\", "/").removeprefix("./"), str(c.get("note") or "")) for c in changes], None


def migration_path_problem(kb: Path, path: str, settings, written, fold):
    """Why a migration may not rewrite `path`, or None. A migration rewrites the client's files — those outside
    the foundation paths, and the `keep` files the client fills in — and nothing the update writes itself."""
    parts = path.split("/")
    if not path or path.startswith("/") or ":" in parts[0] or ".." in parts or "" in parts:
        return "a path outside the repository"
    if under(path, MIGRATION_OFF_LIMITS):
        return "git, the update's own record or the history (`events/`, `sessions/`), which no migration writes"
    if under(path, settings["paths"]) and not under(path, settings["keep"]):
        return "a file of the foundation, which the update itself writes"
    if fold(path) in written:
        return "a file this update writes itself"
    if through_link(kb, path):
        return LINK_NOTE
    return None


def migration_copy(kb: Path, into: Path):
    """The copy of this repository the plan runs the migrations on: git's list of the files tracked here, as the
    index holds it, and those files as they stand here, byte for byte; untracked and ignored files stay behind.
    Each migration's result is written there for the next one to read, so a migration that builds on an earlier
    one is planned on the files it will meet — and the repository itself is never touched by the plan."""
    git(into.parent, "clone", "--quiet", "--shared", "--no-checkout", str(kb), str(into))
    listing = subprocess.run(["git", "-C", str(kb), "ls-files", "-s", "-z"], capture_output=True)
    if listing.returncode != 0:
        raise UpdateError(f"git ls-files failed in {kb}: {listing.stderr.decode('utf-8', 'replace').strip()}")
    filled = subprocess.run(["git", "-C", str(into), "update-index", "-z", "--index-info"], input=listing.stdout,
                            capture_output=True)
    if filled.returncode != 0:
        raise UpdateError(f"could not set the copy's index: {filled.stderr.decode('utf-8', 'replace').strip()}")
    for rel in ls_files(kb):
        source = kb / rel
        if source.is_symlink() or not source.is_file() or through_link(kb, rel):
            continue  # the plan judges a link here by this repository, never by the copy
        target = into / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    subprocess.run(["git", "-C", str(into), "update-index", "-q", "--refresh"], capture_output=True)


def plan_migrations(kb: Path, tpl: Path, tpl_files, plan: Plan, settings):
    """The release's migrations, in the order of their names, each run without `--write` on a copy of this
    repository and then with it there, so the next one reads its result (`migration_copy`). Each file one of
    them would rewrite is a MIGRATE line. A migration that cannot run, or names a file no migration may write,
    is a CONFLICT; one whose file has uncommitted changes here holds that file as a SKIP. Either stops `--apply`
    before its first write (`migration_blockers`): new tools over files left in the old shape are the very
    failure migrations exist for. The migrations after it are not run — they would read files it left in the
    old shape — until it is fixed."""
    scripts = migrations_in(tpl, tpl_files, index_modes(tpl))
    if not scripts:
        return 0
    fold = folding(kb)
    written = {fold(i.path) for i in plan.items if i.action in WRITES}
    after = " — the migrations after it run once it is fixed" if len(scripts) > 1 else ""

    with tempfile.TemporaryDirectory(prefix="tu-mig-", ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / "r"
        try:
            migration_copy(kb, copy)
        except (UpdateError, OSError) as exc:
            plan.add("CONFLICT", MIGRATIONS, f"the release's migrations were not run: the plan could not copy this "
                                             f"repository to run them on ({exc}) — nothing written",
                     migration=MIGRATIONS)
            return len(scripts)

        def status():
            return git(copy, "status", "--porcelain", "-z", "--untracked-files=all")

        for script in scripts:
            name = script.rpartition("/")[2]
            since = migration_from(tpl / script)
            label = f"migration {name}" + (f" (files of {since} and older)" if since else "")
            before = status()
            changes, problem = run_migration(tpl, copy, script, write=False)
            if status() != before:
                # Without `--write` a migration only reads; one that wrote anyway broke the promise the plan rests
                # on — say so, and let nothing of the release be written.
                problem = "changed files although it ran without --write (git status differs) — report it"
            if not problem and changes:
                bad = [(p, why) for p, _ in changes if (why := migration_path_problem(kb, p, settings, written, fold))]
                if bad:
                    plan.add("CONFLICT", script, f"{label} would rewrite {bad[0][0]}, {bad[0][1]} — nothing "
                                                 f"written; report it to the vendor's support{after}", migration=script)
                    break
                dirty = dirty_paths(kb, [literal(p) for p, _ in changes], fold)
                held = [p for p, _ in changes if p in dirty]
                if held:
                    for path in held:
                        plan.add("SKIP", path, f"{label} would rewrite it, but it has uncommitted changes, or an "
                                               f"untracked file stands there — commit, stash or move it, then run "
                                               f"again{after}", migration=script)
                    break
                _, problem = run_migration(tpl, copy, script, write=True)
                problem = problem and f"failed writing its changes on the plan's copy: {problem}"
            if problem:
                plan.add("CONFLICT", script, f"{label} {problem} — nothing written; fix what it names, or report it "
                                             f"to the vendor's support{after}", migration=script)
                break
            for path, note in changes:
                target = kb / path
                plan.add("MIGRATE", path, label + (f": {note}" if note else ""),
                         seen=fingerprint(target) if target.is_file() else None, migration=script)
    return len(scripts)


def migration_blockers(plan: Plan):
    """The lines that keep a migration from running — while any stands, `--apply` writes nothing."""
    return [i for i in plan.items if i.migration and i.action in ("SKIP", "CONFLICT")]


def write_migrations(kb: Path, tpl: Path, plan: Plan):
    """The migrations the plan showed, now with `--write`, each followed by a run without it: a migration must
    leave nothing for the next run, so one that still finds work is reported, as is a file rewritten beyond the
    plan. A failure is reported with the command to run again; it never undoes the update. The number failed."""
    order = []
    for item in plan.of("MIGRATE"):
        if item.migration not in order:
            order.append(item.migration)
    failed = 0
    for script in order:
        name = script.rpartition("/")[2]
        planned = {i.path for i in plan.of("MIGRATE") if i.migration == script}
        again = f"run it again: tools/py {script} . --write"
        changes, problem = run_migration(tpl, kb, script, write=True)
        if problem:
            failed += 1
            print(f"  FAILED  migration {name} {problem} — {again}")
            continue
        left, problem = run_migration(tpl, kb, script, write=False)
        if problem or left:
            failed += 1
            why = f"a second run still finds {len(left)} file(s) to rewrite" if left else f"a second run {problem}"
            print(f"  FAILED  migration {name}: {why} — the files are written; report it to the vendor's support")
            continue
        done = {p for p, _ in changes}
        beyond = sorted(done - planned)
        print(f"  done    migration {name}: {len(done)} file(s) rewritten"
              + (f"; beyond the plan: {', '.join(beyond)}" if beyond else ""))
    return failed


# -- apply -----------------------------------------------------------------------------


def preflight(kb: Path, plan: Plan, settings):
    """Everything the plan assumed, checked again right before the first write, so a
    change made since — by another session, an editor, a link — stops the run while
    nothing has been written yet."""
    reason = blocked(kb, STATE_PATH)
    if reason:
        raise UpdateError(f"{STATE_PATH}: {reason} — the update record could not be kept; "
                          "nothing written")
    migrated = [literal(i.path) for i in plan.of("MIGRATE")]
    dirty = dirty_paths(kb, [*settings["paths"], ATTRIBUTES, *migrated], folding(kb))
    for item in plan.items:
        if item.action not in (*WRITES, "MIGRATE"):
            continue
        target = kb / item.path
        reason = blocked(kb, item.path)
        now = fingerprint(target) if target.is_file() else None
        if reason or item.path in dirty or now != item.seen:
            raise UpdateError(f"{item.path} changed since the plan was made"
                              f"{' (' + reason + ')' if reason else ''} — nothing written, "
                              "run again")


def apply(kb: Path, tpl: Path, tpl_files, plan: Plan, settings, state, only, commit, source, ref, release=None):
    preflight(kb, plan, settings)
    plan.backup_file = rule_backup().write(kb, plan.backup) if plan.backup else None
    tpl_modes, kb_modes = index_modes(tpl), index_modes(kb)
    file_mode = reads_file_mode(kb)
    chmod = {"+x": [], "-x": []}  # where git here cannot take the bit from the file system
    for item in plan.items:
        target = kb / item.path
        if item.action in ("ADD", "UPDATE"):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(tpl / item.path, target)
            want = tpl_modes.get(item.path)
            bits = os.stat(target).st_mode
            os.chmod(target, bits | 0o111 if want == EXEC else bits & ~0o111)
            if not file_mode:
                have = kb_modes.get(item.path)
                if want == EXEC and have != EXEC:
                    chmod["+x"].append(item.path)
                elif want == PLAIN and have == EXEC:
                    chmod["-x"].append(item.path)
        elif item.action == "MERGE":
            target.write_bytes(item.text.encode("utf-8"))
        elif item.action == "REMOVE":
            target.unlink()
        elif item.action == "APPEND":
            with open(target, "ab") as fh:
                fh.write(item.text.encode("utf-8"))

    files = dict((state or {}).get("files", {}))
    removed = {i.path for i in plan.of("REMOVE")}
    for path in removed:
        files.pop(path, None)
    # What the plan left alone keeps its old record: it was not synced by this run, and
    # comparing it would follow the very link or read the very file the plan refused.
    untouched = {i.path for i in plan.items if i.action in ("SKIP", "CONFLICT")}
    # A merged file is recorded as the merge left it, so the next update tells what was
    # done here since from what this one wrote.
    merged = {i.path for i in plan.of("MERGE")} | plan.settled
    for path in tpl_files:
        if not under(path, settings["paths"]) or (only and not under(path, only)):
            continue
        if under(path, settings["keep"]):
            files.pop(path, None)
            continue
        if (path in untouched or tpl_modes.get(path) not in (EXEC, PLAIN)
                or (tpl / path).is_symlink() or blocked(kb, path)):
            continue
        mine = kb / path
        if mine.is_file() and (same(mine, tpl / path) or path in merged):
            # The mode the update leaves: where git reads the bit, the file's (set above);
            # where it does not, the template's — the one the report asks the user to stage.
            # Recording the stale index mode instead would turn that staging into a
            # "local change" and the next content update into a false CONFLICT.
            # A file git does not track yet gets 100644 from `git add` where git ignores
            # the file system bit — so that, not "unknown", is what the index will show.
            want, have = tpl_modes.get(path), kb_modes.get(path) or PLAIN
            if not file_mode and want in (EXEC, PLAIN):
                record = f"{fingerprint(mine)}:{want}"
                if have in (EXEC, PLAIN) and have != want:
                    record += f":{have}"  # the report asked to stage `want`; not done yet
            else:
                mode = local_mode(kb, path, kb_modes, file_mode)
                record = f"{fingerprint(mine)}:{mode}" if mode else fingerprint(mine)
            files[path] = record
    record = {
        "source": redact(source),
        "ref": ref,
        "commit": commit,
        **({"release": release} if release else {}),
        "date": _dt.date.today().isoformat(),
        "files": dict(sorted(files.items())),
    }
    # The fingerprints of the files outside this tool's reach as the release left them, carried
    # from record to record, so the move to Pro tells a file you changed from the release's
    # (tools/template-update/to_full_version.py). A file this run wrote there is recorded as it left it: a kept file
    # it added, and lines it appended to a file you had not changed.
    shipped = dict((state or {}).get("as_shipped") or {})
    if shipped:
        for item in plan.items:
            if ((item.action == "ADD" and under(item.path, settings["keep"]))
                    or (item.action == "APPEND" and shipped.get(item.path) == item.seen)):
                shipped[item.path] = fingerprint(kb / item.path)
        record["as_shipped"] = dict(sorted(shipped.items()))
    state_file = kb / STATE_PATH
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return len(files), chmod


# -- report ----------------------------------------------------------------------------


def changes_since(tpl: Path, state, commit, paths):
    previous = (state or {}).get("commit")
    if not previous or previous == commit:
        return []
    try:
        git(tpl, "cat-file", "-e", previous + "^{commit}")
    except UpdateError:
        return []
    log = git(tpl, "log", "--format=%h %s", f"{previous}..{commit}", "--", *paths)
    return [ln for ln in log.splitlines() if ln.strip()]


def release_of(tpl: Path):
    """The release tag (`wydanie-*`) on the commit taken, the latest by name when there are
    several, or None."""
    tags = [t for t in git(tpl, "tag", "--points-at", "HEAD", "--list", RELEASE_TAGS).split() if t]
    return sorted(tags)[-1] if tags else None


def previous_text(tpl: Path, state, path):
    """`path` as the previous release had it — the base of a merge — or None when the
    record names no commit or the source no longer has it."""
    commit = str((state or {}).get("commit") or "").strip()
    if not commit:
        return None
    try:
        return git(tpl, "show", f"{commit}:{path}")
    except UpdateError:
        return None





def after_apply(kb: Path, plan: Plan):
    """What an update owes the repository after it wrote, each by the repository's own
    script — the one the update has just written — and skipped when that script is not here:
    the lesson bank of each foundation skill that arrived, set up as the build of a client's
    repository sets it up (`lesson_bank.py init`; a foundation skill's bank lies in `lessons/`
    and appears with its first lesson), and the settings block when its sources changed. A step that fails is
    reported; it never undoes the update. Run with this interpreter — the one `tools/py` chose."""
    touched = [i.path for i in plan.items if i.action in ("ADD", "UPDATE", "MERGE", "REMOVE")]
    steps = []
    for item in plan.of("ADD"):
        parts = item.path.split("/")
        if (len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md"
                and not (kb / "lessons" / f"{parts[1]}.yaml").exists()):
            steps.append((f"lesson bank of skills/{parts[1]}", [LESSON_BANK, "init", f"skills/{parts[1]}"]))
    if any(under(p, ["tools/settings/"]) for p in touched):
        steps.append(("settings block rebuilt from its sources", [SETTINGS, "build"]))
    failed = 0
    for what, (script, *args) in steps:
        if not (kb / script).is_file():
            continue
        proc = subprocess.run([sys.executable, script, *args], cwd=kb, capture_output=True)
        said = (proc.stdout + proc.stderr).decode("utf-8", "replace").strip().splitlines()[-1:]
        if proc.returncode == 0:
            print(f"  done    {what}" + (f": {said[0]}" if said else ""))
        else:
            failed += 1
            print(f"  FAILED  {what} (exit {proc.returncode}): {' '.join(said)} — run it again: "
                  f"tools/py {script} {' '.join(args)}")
    return failed


def report(plan: Plan):
    width = max(len(a) for a in ACTIONS)
    for action in ACTIONS:
        for item in plan.of(action):
            note = f"  — {item.note}" if item.note else ""
            print(f"  {action:<{width}} {item.path}{note}")
    counts = ", ".join(f"{len(plan.of(a))} {a.lower()}" for a in ACTIONS if plan.of(a))
    print(f"\nPlan: {counts or 'nothing to do — the tools match the template'}.")


def station_steps(kb: Path, touched) -> list[str]:
    """What this station still owes the files an update or a rollback changed, each line with its command; none is run
    here. The hook installer and the links (or copies) of skills in `.claude/` live outside what git tracks,
    so every station takes them on its own. Each script is the repository's own, and its step is left out when the
    script is not here."""
    lines = []
    touched = set(touched)
    if HOOK_INSTALLER in touched:
        lines.append(f"The hook installer changed: run `bash {HOOK_INSTALLER}` again. A change "
                     "to a hook itself needs nothing — the installed hook runs the file of the "
                     "working tree being committed.")
    if (kb / SYNC_SKILLS).is_file() and any(under(p, LINKED) for p in touched):
        lines.append(f"Skills changed: run `bash {SYNC_SKILLS}` — this station's harness sees them through the "
                     "links (or copies) the script keeps in .claude/, which git does not track; every other station "
                     "runs it after it pulls.")
    return lines


# -- restore point and rollback --------------------------------------------------------


def restore_points_path(kb: Path) -> Path:
    raw = git(kb, "rev-parse", "--git-path", RESTORE_POINTS).strip()
    path = Path(raw)
    return path if path.is_absolute() else kb / path


def read_restore_points(kb: Path) -> list[dict]:
    path = restore_points_path(kb)
    if not path.is_file():
        return []
    try:
        points = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UpdateError(f"the restore points of this clone ({path}) cannot be read ({exc}) — move the file aside, "
                          "then run again; nothing written") from None
    if not isinstance(points, list) or not all(isinstance(p, dict) for p in points):
        raise UpdateError(f"the restore points of this clone ({path}) are not a list of records — move the file "
                          "aside, then run again; nothing written")
    return points


def write_restore_points(kb: Path, points: list[dict]) -> None:
    path = restore_points_path(kb)
    if not points:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(points[-RESTORE_POINTS_KEPT:], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def head_commit(kb: Path) -> str | None:
    """The commit checked out here, or None in a repository with no commit yet."""
    proc = subprocess.run(["git", "-C", str(kb), "rev-parse", "--verify", "--quiet", "HEAD^{commit}"],
                          capture_output=True)
    return (proc.stdout.decode("utf-8", "replace").strip() or None) if proc.returncode == 0 else None


def is_ancestor(kb: Path, older: str, newer: str) -> bool:
    return subprocess.run(["git", "-C", str(kb), "merge-base", "--is-ancestor", older, newer],
                          capture_output=True).returncode == 0


def uncommitted(kb: Path, untracked_only=False) -> set[str]:
    """Every path whose content here differs from the commit checked out — changed, deleted or staged, and untracked
    files git does not ignore; with `untracked_only` the untracked files alone."""
    out = git(kb, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
    return {e[3:] for e in out.split("\0") if len(e) >= 4 and (not untracked_only or e[:2] == "??")}


def mark_restore_point(kb: Path, state, commit, release):
    """The restore point, kept right before the first write; None in a repository with no commit — nothing to go
    back to."""
    head = head_commit(kb)
    if head is None:
        return None
    point = {"head": head, "from": (state or {}).get("commit"), "from_release": (state or {}).get("release"),
             "to": commit, "to_release": release,
             "at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
             "uncommitted_before": sorted(uncommitted(kb)), "written": None}
    write_restore_points(kb, [*read_restore_points(kb), point])
    return point


def left_by_update(kb: Path, path: str):
    """The fingerprint of a file as it lies here, or None when it is gone — what a restore point keeps of each file
    its update wrote, so a rollback can tell a later change from the update's own content."""
    target = kb / path
    return fingerprint(target) if target.is_file() and not target.is_symlink() else None


def close_restore_point(kb: Path, point, wrote=()) -> None:
    """Once the write and its steps are done: the files this update changed — the ones its plan wrote, and every one
    uncommitted now that was not before — each with the content the update left. The plan's files are named outright
    because git's own view can miss one: a file rewritten to the same length within the second git last looked at it
    reads as unchanged until something makes git read it again. Until then the point says `written: null`, and a
    rollback reads an update that stopped half-way."""
    if point is None:
        return
    before = set(point["uncommitted_before"])
    paths = {p for p in uncommitted(kb) if p not in before} | {p for p in wrote if p not in before}
    point["written"] = {p: left_by_update(kb, p) for p in sorted(paths)}
    points = read_restore_points(kb)
    for i in range(len(points) - 1, -1, -1):
        if points[i].get("head") == point["head"] and points[i].get("at") == point["at"]:
            points[i] = point
            break
    else:
        points.append(point)
    write_restore_points(kb, points)


def state_at(kb: Path, rev: str):
    """`synced.json` as the commit `rev` has it, or None."""
    try:
        data = json.loads(git(kb, "show", f"{rev}:{STATE_PATH}"))
    except (UpdateError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def first_parent(kb: Path, commit: str) -> str | None:
    proc = subprocess.run(["git", "-C", str(kb), "rev-parse", "--verify", "--quiet", f"{commit}^1"],
                          capture_output=True)
    return (proc.stdout.decode("utf-8", "replace").strip() or None) if proc.returncode == 0 else None


def base_from_history(kb: Path, current: str, head: str):
    """(commit, how) the update to `current` started from, read from the history of `synced.json` alone — the way back
    from an update its script kept no restore point for (every script before this one). Not committed yet: the commit
    checked out. Committed: the parent of the commit that first recorded `current`. None when that record goes back
    to the installation."""
    if (state_at(kb, head) or {}).get("commit") != current:
        return head, "the update is not committed — back to the commit checked out"
    for commit in git(kb, "log", "--format=%H", head, "--", STATE_PATH).split():
        parent = first_parent(kb, commit)
        if parent is None:
            return None, "the record goes back to the installation — there is no state before it to return to"
        if (state_at(kb, parent) or {}).get("commit") != current:
            return parent, f"the commit before {commit[:8]}, which recorded this release"
    return None, f"no commit here records {current[:8]}"


@dataclass
class Rollback:
    base: str
    how: str
    current: str | None
    release: str | None
    restore: list[str] = field(default_factory=list)   # back to the base's content
    drop: list[str] = field(default_factory=list)      # not in the base — removed
    leave: list[str] = field(default_factory=list)     # changed since, not the update's — left as they are
    later: set[str] = field(default_factory=set)       # the update's, changed after it too — that change goes as well
    points: list[dict] = field(default_factory=list)   # the restore points this rollback consumes


def differ_from(kb: Path, base: str, paths) -> set[str]:
    """The paths whose content here is not what `base` holds, read from the files themselves — never from git's cache
    of file times, which a same-length rewrite within one second slips past."""
    paths = sorted(paths)
    if not paths:
        return set()
    blobs = {}
    for start in range(0, len(paths), 200):
        for row in git(kb, "--literal-pathspecs", "ls-tree", "-r", "-z", base, "--", *paths[start:start + 200]).split("\0"):
            if "\t" in row:
                meta, path = row.split("\t", 1)
                blobs[path] = meta.split()[2]
    present = [p for p in paths if (kb / p).is_file() and not (kb / p).is_symlink()]
    hashed = {}
    if present:
        proc = subprocess.run(["git", "-C", str(kb), "hash-object", "--stdin-paths"], input="\n".join(present) + "\n",
                              capture_output=True, text=True, encoding="utf-8")
        if proc.returncode == 0:
            hashed = dict(zip(present, proc.stdout.split()))
    return {p for p in paths if p not in hashed or hashed[p] != blobs.get(p)
            if p in blobs or (kb / p).exists() or (kb / p).is_symlink()}


def changed_by(kb: Path, commit: str) -> set[str]:
    parent = first_parent(kb, commit)
    if parent is None:
        return set()
    return {p for p in git(kb, "diff", "--name-only", "--no-renames", "-z", parent, commit).split("\0") if p}


def plan_rollback(kb: Path, state) -> Rollback:
    """What a rollback of the last update writes: every file the update changed goes back to what it was at the
    commit the update started from. Which files are the update's is said in the body, source by source; anything else
    that changed since is somebody's work and stays as it is."""
    head = head_commit(kb)
    if head is None:
        raise UpdateError("this repository has no commit — there is nothing to roll back to")
    current = (state or {}).get("commit")
    live = []
    for p in read_restore_points(kb):
        start = p.get("head")
        if not start or not is_ancestor(kb, start, head):
            continue
        if p.get("to") == current:
            live.append(p)
        elif p.get("from") == current and start == head and p.get("written") is None:
            live.append(p)  # stopped before it wrote its record: an update half-way
    halfway = [p for p in live if p.get("to") != current]
    if halfway:
        base, how = halfway[-1]["head"], "the restore point of an update that stopped before it finished writing"
        live = halfway[-1:]
        target = halfway[-1].get("to")
    else:
        if not current:
            raise UpdateError(f"no update is recorded here ({STATE_PATH} is missing) — nothing to roll back")
        target = current
        starts = [(p["head"], "the restore point the update kept before it wrote") for p in live]
        found, why = base_from_history(kb, current, head)
        if found:
            starts.append((found, why))
        if not starts:
            raise UpdateError(f"nothing to roll back: {why}")
        base, how = starts[0]
        for candidate, said in starts[1:]:
            if is_ancestor(kb, candidate, base):
                base, how = candidate, said
            elif not is_ancestor(kb, base, candidate):
                raise UpdateError(f"the restore points disagree: {base[:8]} and {candidate[:8]} lie on different "
                                  "lines of history — nothing written; ask the vendor's support")
    rb = Rollback(base=base, how=how, current=target,
                  release=next((p.get("to_release") for p in live if p.get("to_release")), None)
                  or (state or {}).get("release"), points=live)

    # The update's files, from the most exact source there is. A finished restore point at the base lists every file
    # its update wrote, with the content it left: nothing else is the update's. Without one — an update by a script
    # that kept none — they are the files its record (`synced.json`) took in or let go since the base, the files the
    # commits carrying that record changed, and the few an update writes outside the record. An update that stopped
    # half-way left neither: there it is whatever changed under the foundation paths since it began.
    exact = (not halfway and any(p["head"] == base for p in live)
             and all(isinstance(p.get("written"), (dict, list)) for p in live))
    known, before, left = set(), set(), {}
    for p in live:
        written = p.get("written") or {}
        known |= set(written)
        if isinstance(written, dict):
            left.update(written)
        before |= set(p.get("uncommitted_before") or [])
    commits = git(kb, "rev-list", f"{base}..{head}").split() if base != head else []
    carrying = git(kb, "rev-list", f"{base}..{head}", "--", STATE_PATH).split() if commits else []
    touched_by = {c: changed_by(kb, c) for c in commits}
    recorded = (state or {}).get("files", {}) if not halfway else {}
    in_record, window = set(), None
    if not exact and not halfway:
        for c in carrying:
            known |= touched_by[c]
        was = (state_at(kb, base) or {}).get("files", {})
        in_record = {p for p, fp in recorded.items() if was.get(p) != fp}
        in_record |= {p for p in was if p not in recorded and not (kb / p).exists()}  # removed by the update
        # The configuration a tool ships, which an update adds where it is missing and never records — the file is
        # yours from then on. While the update is not committed such a file is in no commit — untracked, or only staged
        # by a commit the hook refused — so no checkout set its file time: that time is the update's write, within the
        # run that wrote the files the record took in, the record itself last. Once the update is committed the commit
        # carrying the record names the file, and file times say nothing — a checkout sets them.
        stamps = [(kb / p).stat().st_mtime for p in in_record if (kb / p).is_file()]
        if base == head and stamps and (kb / STATE_PATH).is_file():
            window = (min(stamps) - UPDATE_RUN_SLACK, (kb / STATE_PATH).stat().st_mtime + UPDATE_RUN_SLACK)
    in_base = {p for p in git(kb, "ls-tree", "-r", "--name-only", "-z", base).split("\0") if p}
    changed = {p for p in git(kb, "diff", "--name-only", "--no-renames", "-z", base, "--").split("\0") if p}
    changed |= uncommitted(kb, untracked_only=True)
    changed |= differ_from(kb, base, (known | in_record) - changed)

    def the_updates(p):
        if under(p, NEVER_ROLLED_BACK):
            return False
        if p in known or p in in_record:
            return True
        if exact or p in before or under(p, CLIENT_INSIDE):
            return False
        if under(p, LESSON_BANKS):
            return p not in in_base
        if halfway:
            return under(p, FOUNDATION_ROOTS) or under(p, UPDATE_ALSO_WRITES)
        if (window and p not in in_base and under(p, FOUNDATION_ROOTS) and (kb / p).is_file()
                and window[0] <= (kb / p).stat().st_mtime <= window[1]):
            return True
        return under(p, UPDATE_ALSO_WRITES)

    for p in sorted(changed):
        if under(p, NEVER_ROLLED_BACK):
            continue
        if not the_updates(p):
            rb.leave.append(p)
            continue
        (rb.restore if p in in_base else rb.drop).append(p)
    # A file of the update that is no longer as the update left it was changed after it, committed or not: that
    # change is rolled back too, and the plan says so. The content the update left is in its restore point, else in
    # its record; a file in neither counts as changed when a commit after the one carrying the record touched it.
    after_record = set(git(kb, "rev-list", f"{carrying[0]}..{head}").split()) if carrying else set()
    for p in set(rb.restore) | set(rb.drop):
        if p in left:
            if left_by_update(kb, p) != left[p]:
                rb.later.add(p)
        elif p in recorded:
            if left_by_update(kb, p) != entry(recorded[p])[0]:
                rb.later.add(p)
        elif any(p in touched_by[c] for c in after_record):
            rb.later.add(p)
    return rb


def report_rollback(rb: Rollback) -> None:
    to = rb.release or (rb.current or "?")[:8]
    print(f"Rollback of the update to {to} — back to {rb.base[:8]} ({rb.how}).")
    for word, paths in (("RESTORE", rb.restore), ("DROP", rb.drop)):
        for p in paths:
            note = "  — changed after the update too; that change goes as well" if p in rb.later else ""
            print(f"  {word:<7} {p}{note}")
    for p in rb.leave:
        print(f"  LEAVE   {p}  — changed since, not the update's: left as it is")
    counts = [f"{len(rb.restore)} restore", f"{len(rb.drop)} drop", f"{len(rb.leave)} leave"]
    print(f"\nRollback: {', '.join(counts)}."
          if rb.restore or rb.drop else "\nRollback: nothing to write — the files are as they were before the update.")


def write_rollback(kb: Path, rb: Rollback) -> None:
    """Every file of the rollback back to the base, in the working tree and the index — ready for one commit. The
    attributes go first: they decide how git writes the other files."""
    restore = sorted(rb.restore, key=lambda p: p != ATTRIBUTES)
    for group in ([p for p in restore if p == ATTRIBUTES], [p for p in restore if p != ATTRIBUTES]):
        for start in range(0, len(group), 200):
            batch = group[start:start + 200]
            # Gone first, so git writes each one: a file it takes for unchanged by its cache of file times — rewritten
            # to the same length within a second — it would otherwise leave as it is.
            for p in batch:
                target = kb / p
                if target.is_file() or target.is_symlink():
                    target.unlink()
            git(kb, "--literal-pathspecs", "restore", f"--source={rb.base}", "--staged", "--worktree", "--", *batch)
    tracked = {p for p in git(kb, "ls-files", "-z").split("\0") if p}
    gone = [p for p in rb.drop if p in tracked]
    for start in range(0, len(gone), 200):
        git(kb, "--literal-pathspecs", "rm", "-q", "-f", "--cached", "--ignore-unmatch", "--",
            *gone[start:start + 200])
    for p in rb.drop:
        target = kb / p
        if target.is_file() or target.is_symlink():
            target.unlink()
        parent = target.parent
        while parent != kb and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
    left = [p for p in read_restore_points(kb) if p not in rb.points]
    write_restore_points(kb, left)


def unfinished_line(kb: Path, state) -> str | None:
    """The line a plan opens with when the previous update is not finished: its record written and not committed,
    or a restore point of an update that stopped before it wrote its record (gap L17 of the update tests)."""
    head = head_commit(kb)
    if head is None:
        return None
    try:
        points = read_restore_points(kb)
    except UpdateError as exc:
        return f"Restore points: {exc}"
    current = (state or {}).get("commit")
    if any(p.get("head") == head and p.get("written") is None and p.get("from") == current for p in points):
        return ("Previous update not finished: it stopped before it wrote its record — roll it back first "
                "(--rollback shows what returns), then take the update again.")
    if state is not None and state_at(kb, head) != state:
        to = state.get("release") or str(current or "?")[:8]
        return (f"Previous update not finished: {to} is written here and not committed — commit it "
                f"(/update-tools step 6) or roll it back (--rollback) before taking another.")
    return None


def run_rollback(kb: Path, args) -> int:
    if args.only or args.source or args.ref:
        raise UpdateError("--rollback takes none of --only, --source and --ref: it returns this repository to the "
                          "state before its last update and fetches nothing")
    wanted, here = update_station(kb)
    elsewhere = bool(wanted) and wanted != here
    rb = plan_rollback(kb, load_state(kb))
    report_rollback(rb)
    if not args.apply:
        print(f"\nDry run — nothing written. --rollback --apply writes only on {wanted}, the update station."
              if elsewhere else "\nDry run — nothing written. Run again with --rollback --apply to write.")
        return 0
    if elsewhere:
        raise UpdateError(f"{DEPLOYMENT_FILE} names {wanted} as the station that writes the update, and "
                          + (f"this one is {here}" if here else "this one names itself nowhere")
                          + f" — nothing written. Roll the update back on {wanted}; it comes here with the team's "
                            "changes")
    # Checked for every file before the first write, as the update checks its own: a link or a junction on the way
    # would carry a restore or a removal outside the repository.
    stuck = [(p, reason) for p in (*rb.restore, *rb.drop) if (reason := blocked(kb, p))]
    if stuck:
        raise UpdateError("the rollback cannot write " + "; ".join(f"{p} ({reason})" for p, reason in stuck[:5])
                          + (f" and {len(stuck) - 5} more" if len(stuck) > 5 else "")
                          + " — the rollback wrote nothing; put back a plain folder where a link stands, then "
                            "run again")
    write_rollback(kb, rb)
    if not (rb.restore or rb.drop):
        return 0
    head = head_commit(kb)
    print(f"\nRolled back: {len(rb.restore) + len(rb.drop)} file(s) are as they were at {rb.base[:8]}"
          + (" — the update was never committed, so there is nothing to commit." if rb.base == head else
             f", staged. Commit them as one commit with the system scope, naming the rollback of "
             f"{rb.release or 'the update'}."))
    for line in station_steps(kb, [*rb.restore, *rb.drop]):
        print(line)
    return 0


# -- main ------------------------------------------------------------------------------


def redact(source: str) -> str:
    """The source as it may be printed and committed: an HTTP(S) URL loses its user and
    password. `synced.json` is committed, and a token pasted into `--source` would stay in
    the history for good; git's credential helper or SSH carry the authentication instead."""
    parts = urlsplit(source)
    if parts.scheme in ("http", "https") and (parts.username or parts.password):
        host = parts.hostname or ""
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return source


def resolve_target(target):
    root = Path(target or ".").resolve()
    if not root.is_dir():
        raise UpdateError(f"target {root} is not a directory")
    try:
        top = git(root, "rev-parse", "--show-toplevel").strip()
    except UpdateError:
        raise UpdateError(f"{root} is not inside a git repository — the update needs git "
                          "to tell committed files from work in progress")
    top = Path(top).resolve()
    # The repository the template is built in marks itself (SOURCE_MARKER): its `tools/` are the source,
    # and pulling the older template into them would overwrite the source with its own copy.
    if (top / "tools" / "template-update" / SOURCE_MARKER).is_file():
        raise UpdateError(f"{top} is the repository the template is built in — change the tools here, "
                          "there is nothing to pull")
    return top


def fetch(source, ref, into: Path):
    # Files are copied byte for byte as the template stores them. With the machine's
    # autocrlf a Windows clone would hand out CRLF, and a hook script with CRLF breaks bash.
    # Blobs are left out of the clone and come down with the checkout of `ref` alone: the
    # report needs every commit and tree (`changes_since`), but no file of an older version.
    # No checkout at clone time either, or the default branch's files would come down too
    # whenever `ref` names another revision. A shallow clone would lose that history; a
    # server or a local path that cannot filter clones in full, which only costs the
    # download this saves.
    proc = subprocess.run(["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
                           "-c", "core.autocrlf=false", source, str(into)],
                          capture_output=True)
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip().replace(source, redact(source))
        raise UpdateError(f"cannot clone the template from {redact(source)}: {msg}")
    try:
        git(into, "checkout", "--quiet", ref)
    except UpdateError:
        raise UpdateError(f"the template at {redact(source)} has no revision `{ref}`")
    return git(into, "rev-parse", "HEAD").strip()


def run(args):
    kb = resolve_target(args.target)
    if args.rollback:
        return run_rollback(kb, args)
    local = load_config(kb, "this repository")
    state = load_state(kb)
    unfinished = unfinished_line(kb, state)
    if unfinished:
        print(unfinished + "\n")
    source = args.source or local.get("source") or DEFAULT_SOURCE
    ref = args.ref or local.get("ref") or DEFAULT_REF
    only = args.only or []
    wanted, here = update_station(kb)
    elsewhere = bool(wanted) and wanted != here

    with tempfile.TemporaryDirectory(prefix="template-update-", ignore_cleanup_errors=True) as tmp:
        tpl = Path(tmp) / "template"
        commit = fetch(source, ref, tpl)
        shipped = load_config(tpl, "the template")
        settings = effective_settings(shipped, local)
        tpl_files = ls_files(tpl)
        release = release_of(tpl)

        print(f"Template: {redact(source)} @ {commit[:8]} ({ref})"
              + (f" — release {release}" if release else ""))
        if state:
            print(f"Last update: {str(state.get('commit', ''))[:8]} on {state.get('date', '?')}"
                  + (f" — release {state['release']}" if state.get("release") else ""))
        else:
            print("Last update: none recorded — a tool file changed here cannot be told from an "
                  "older template version, so only uncommitted changes are protected this time.")
        print(station_line(wanted, here))
        news = changes_since(tpl, state, commit, settings["paths"])
        if news:
            print("\nTemplate changes since the last update:")
            for line in news:
                print(f"  {line}")
        if only:
            print(f"Limited to: {', '.join(only)}")
        print()

        plan = build_plan(kb, tpl, tpl_files, settings, state, only,
                          rule_base=previous_text(tpl, state, RULE_STORE))
        # A migration rewrites files outside the paths `--only` names, so a limited run leaves them to the run
        # of the whole release.
        shipped_migrations = migrations_in(tpl, tpl_files, index_modes(tpl)) if only else []
        if not only:
            plan_migrations(kb, tpl, tpl_files, plan, settings)
        report(plan)
        if shipped_migrations:
            print(f"Migrations of your files: not run — the run is limited with --only; the release carries "
                  f"{len(shipped_migrations)}, and they run with the whole release.")
        blockers = migration_blockers(plan)
        if blockers:
            print("A migration of your files cannot run (SKIP or CONFLICT above, naming the migration) — --apply "
                  "writes nothing until that is fixed.")

        if not args.apply:
            print(f"\nDry run — nothing written. --apply writes only on {wanted}, the update station."
                  if elsewhere else "\nDry run — nothing written. Run again with --apply to write.")
            return 0
        if elsewhere:
            raise UpdateError(f"{DEPLOYMENT_FILE} names {wanted} as the station that writes the update, and "
                              + (f"this one is {here}" if here else "this one names itself nowhere")
                              + f" — nothing written. Run the update on {wanted} and take it here with the team's "
                                f"changes; when {wanted} is gone for good, change `{UPDATE_STATION_KEY}` first")
        if blockers:
            raise UpdateError("a migration of your files cannot run: "
                              + "; ".join(f"{i.action} {i.path}" for i in blockers)
                              + " — nothing written: under the new tools your files would stay in the old shape. "
                                "Fix what the plan names, then run again")

        preflight(kb, plan, settings)
        point = mark_restore_point(kb, state, commit, release)
        try:
            recorded, chmod = apply(kb, tpl, tpl_files, plan, settings, state, only, commit, source, ref, release)
        except UpdateError:  # raised before the first write: there is nothing to go back from
            if point is not None:
                write_restore_points(kb, [p for p in read_restore_points(kb) if p != point])
            raise
        print(f"\nApplied. {STATE_PATH} records {recorded} template files — commit it "
              "together with the update.")
        if plan.backup_file:
            print(rule_backup().summary(kb, plan.backup_file, plan.backup))
        failed = 0
        if plan.of("MIGRATE"):
            print("Migrations of your files (each keeps your values, in the new shape):")
            failed += write_migrations(kb, tpl, plan)
        print("After the update:")
        failed += after_apply(kb, plan)
        close_restore_point(kb, point, [STATE_PATH, *(i.path for i in plan.items if i.action in (*WRITES, "MIGRATE"))])
        rewritten = " and the files the migrations rewrote" if plan.of("MIGRATE") else ""
        print(f"Commit the update with what these steps wrote (lessons/, .claude/settings.json, .foundation/){rewritten}."
              if not failed else "A step failed — the files are updated; run the step named above, then commit.")
        if chmod["+x"] or chmod["-x"]:
            print("git here does not read the executable bit from files (core.fileMode=false), "
                  "so stage the template's mode yourself before committing:")
            for flag, paths in chmod.items():
                if paths:
                    print(f"  git add --chmod={flag} {' '.join(paths)}")
        touched = [i.path for i in plan.items if i.action in ("ADD", "UPDATE", "REMOVE")]
        for line in station_steps(kb, touched):
            print(line)
        if plan.of("MERGE"):
            print(f"{RULE_STORE} was merged: the release's rules with the counters raised here. A rule "
                  "named in the plan as only here belongs in company/rules.yaml — move it there.")
        if plan.of("APPEND"):
            print(f"Lines appended to {ATTRIBUTES} — commit it with the update. Another clone "
                  "that pulls them keeps the files it has already checked out as they are: run "
                  "the update there too, and its plan rewrites the template's files these lines "
                  "pin to LF.")
        if point is not None:
            print(f"To go back to {point['head'][:8]}, the commit this update started from: --rollback shows what "
                  "returns, --rollback --apply writes it.")
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", help="template repository: URL or local path "
                                     "(default: `source` in the config, else the public template)")
    ap.add_argument("--ref", help="branch, tag or commit of the template (default: `ref` in the config, else main)")
    ap.add_argument("--target", help="knowledge base to update (default: the repository you are in)")
    ap.add_argument("--only", nargs="+", metavar="PATH", help="limit the run to these files or directories")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: show the plan only)")
    ap.add_argument("--rollback", action="store_true",
                    help="return the files of the last update to what they were before it (with --apply: write it)")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except UpdateError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    # A Windows console defaults to a legacy codepage; the report carries dashes.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
