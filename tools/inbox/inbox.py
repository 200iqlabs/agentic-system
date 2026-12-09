#!/usr/bin/env python3
"""The inbox at the repository root — one way in for raw material, taken in by a script.

A person drops files (whole folders too) into `inbox/` at the repository root without knowing
the repository's structure. Nothing in the inbox is in git; what goes into git is the register
of intakes — a pair of types of the events ledger, `przyjecie` (the file was seen) and
`rozliczenie_przyjecia` (after a person accepted the plan, the original left the inbox) — and
what the intake into knowledge made of the material. This script is the only writer of both
types, through tools/events/append.py.

    intake [--background | --hook] [--file PATH --source S --channel C --sender P] [--session ID]
            take in every file in inbox/ that has no intake on this station yet; idempotent
    signal  JSON for the heartbeat (`command` kind): files waiting on this station's disk
    list --json
            the files waiting here with their intakes, the intakes waiting on other stations,
            and the kind list — the input of the intake into knowledge
    settle FILE --kind K [--to PATH | --original PATH] --entities E [E …] --by P [--dry-run] [--json]
            the original leaves the inbox: kept in the repository, in the station's store, or
            deleted — the script derives which from the kind list, the size threshold and, for a
            large file, the Git LFS rules of the repository; a duplicate of a file kept in the repository that came
            by another way (`--original`) only when its content or its header's meeting matches
    track PATH
            the Git LFS line for one repository path, into the Git LFS block of .gitattributes —
            what settle writes for a file above the threshold; the fix the pre-commit hook names
    check-staged
            the pre-commit hook's check: a staged file above the threshold, or under a Git LFS
            rule, whose content is a plain blob instead of going through Git LFS — or a Git LFS
            pointer no rule of the commit covers
    paste --by P --source "…" [--sender P] [--slug S] [--meeting TOOL:ID]
            text from stdin, verbatim, into inbox/<date>-wklejka-<slug>.md, taken in at once
    source REF [--json]
            where an original lies: a repository path, or `przyjecie:<id>`
    migrate [--dry-run]
            the entities' own `inbox/` folders: an empty one removed, files of the rest moved
            into the inbox at the root

Exit codes:
    intake   0 done, nothing to do, no inbox, or another intake holds the lock;
             1 the ledger refused or could not be written; 2 wrong usage
    signal   0 always, with JSON; 1 only when the configuration cannot be read
    list     0; 1 when the configuration cannot be read
    settle   0 settled (or would be, with --dry-run); 1 refused with a named reason, or failed and
             undone; 2 wrong usage
    paste    0 written and taken in; 1 refused (nothing left behind); 2 wrong usage
    source   0 the original is here (path printed); 1 cannot be resolved; 3 it lies on another
             station (named; nothing opened)
    migrate  0; 1 a move failed (the rest is reported)
    track    0 the line written, or the path already goes through Git LFS; 1 refused with a named
             reason (nothing written)
    check-staged
             0 nothing to stop (silent); 1 a staged file to fix — each named with its fix, on
             stderr; 2 could not judge

A large file — a recording or video at any size, or any file above the threshold — goes where the
row on large files of the placement rule set puts it (placement.yaml): into the
repository with its content in Git LFS, once the root .gitattributes holds Git LFS rules. What
the row says is executed by git's own files, so this script asks git, never the prose: `git
check-attr filter` for the Git LFS rules (a department that keeps large files elsewhere takes its
folder out with a `!filter` line) and `git check-ignore`. Where Git LFS is not switched on, a
large file goes to the station's store of raw material as before: the folder `surowiec/` in the
station's state directory (tools/state, $AGENT_STATE_DIR), taken from the MAIN working tree, so
every worktree of a session on this station sees one store. Prose: tools/inbox/README.md.
Openspec change `inbox-w-korzeniu-repozytorium`; the
large files through Git LFS: the settlement and the pre-commit check.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CODE_ROOT = HERE.parents[1]
EVENTS = CODE_ROOT / "tools" / "events"
sys.path.insert(0, str(EVENTS))
import ledger as L  # noqa: E402

CONFIG_PATH = HERE / "config.yaml"
INBOX = "inbox"
INTAKE, SETTLEMENT = "przyjecie", "rozliczenie_przyjecia"
STORE = "surowiec"
STATE_SUB = "inbox"                      # this tool's folder in the station's state directory
STAGING = ".rozliczanie"                 # hidden folder inside the inbox: a file staged for deletion
SOURCE_PREFIX = "przyjecie:"
LOCK_STALE = timedelta(hours=1)          # hashing a large video takes a minute, not an hour
LOCK_WAIT_S = 60                         # how long paste and `intake --file` wait for a running intake
APPEND_TIMEOUT_S = 300                   # append.py reads the whole ledger before it writes
LOG_KEEP = 200
CHUNK = 1 << 20
MIB = 1024 * 1024
NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
# DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP: a
# windowless pythonw.exe nobody waits for. Its own children carry CREATE_NO_WINDOW (`NO_WINDOW`).
DETACHED = 0x00000008 | 0x00000200
HIDDEN_ATTRS = 0x2 | 0x4                 # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM
# A valid id that no writer mints — for checking an entry before append.py allocates its real one.
PROBE_ID = "EV-20000101T000000.000Z-inbox-0000"
EXT_RE = re.compile(r"^\.[a-z0-9]{1,10}$")
KIND_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,60}$")
# A meeting, as the intake's `spotkanie` names it: the meeting tool and the tool's id of the meeting.
MEETING_RE = re.compile(r"^(?P<tool>[a-z0-9][a-z0-9-]*):(?P<id>[A-Za-z0-9._-]+)$")
# The `opis` the transcript script wrote before intakes carried `spotkanie` (until 2026-12-05) — its fixed shape
# `<tool> · spotkanie <id> · <date> · <title>`.
LEGACY_MEETING_OPIS = re.compile(r"^(?P<tool>[a-z0-9][a-z0-9-]*) · spotkanie (?P<id>[A-Za-z0-9._-]+) · ")
# The line the transcript script writes into a transcript's header (build_text()).
SOURCE_LINE = re.compile(r"^Źródło: (?P<tool>[a-z0-9][a-z0-9-]*), spotkanie (?P<id>[A-Za-z0-9._-]+)\s*$")
HEADER_LINES = 60                        # how far into a file its header is looked for
HEADER_BYTES = 64 * 1024
POLISH = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")


class Refused(Exception):
    """A named reason the command will not act; nothing was changed."""


class GitError(Refused):
    """git could not answer a question the command needs answered; nothing was changed."""


# ─────────────────────────────── helpers from other tools ───────────────────────────────

def _load(name: str, path: Path):
    """A sibling tool's module, imported by path under a name of its own (nothing on sys.path shadowed)."""
    key = f"_inbox_{name}"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


def main_checkout(root: Path) -> Path:
    return _load("checkout", CODE_ROOT / "tools" / "scheduler" / "checkout.py").main_checkout(root)


def state_dir(root: Path) -> Path:
    """The station's state directory for the checkout at `root` — tools/state's rule."""
    return _load("patch", CODE_ROOT / "tools" / "state" / "patch.py").state_dir(None, root=root)


def store_dir(root: Path) -> Path:
    """The station's store of raw material: one per station, taken from the main working tree."""
    return state_dir(main_checkout(root)) / STORE


def inbox_dir(root: Path) -> Path:
    return root / INBOX


def console_interpreter() -> str:
    """The console python beside a windowless pythonw.exe: CREATE_NO_WINDOW hides a console program's window,
    and a GUI program's children would each open a window of their own."""
    exe = Path(sys.executable)
    if os.name == "nt" and exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        return str(exe.with_name("python.exe"))
    return str(exe)


def background_interpreter() -> str:
    """pythonw.exe beside the interpreter on Windows — no console at all; else this one."""
    exe = Path(sys.executable)
    if os.name == "nt" and exe.name.lower() != "pythonw.exe" and exe.with_name("pythonw.exe").exists():
        return str(exe.with_name("pythonw.exe"))
    return str(exe)


# ─────────────────────────────── configuration ───────────────────────────────

@dataclass
class Kind:
    id: str
    name: str
    recognition: str
    extensions: list[str]
    fate: str
    large_file: bool
    duplicate: bool
    place: str

    def as_json(self) -> dict:
        return {"id": self.id, "name": self.name, "recognition": self.recognition, "extensions": self.extensions,
                "fate": self.fate, "large_file": self.large_file, "duplicate": self.duplicate,
                "place": self.place}


@dataclass
class Config:
    threshold_bytes: int
    quiet_seconds: int
    root_files: set[str]
    suffixes: tuple[str, ...]
    prefixes: tuple[str, ...]
    names: set[str]
    kinds: dict[str, Kind]
    technical_copy: str

    @property
    def large_extensions(self) -> set[str]:
        """Extensions that make a file a large one whatever kind the plan names — those of the kinds that are large
        at any size (recordings and video)."""
        return {e for k in self.kinds.values() if k.large_file for e in k.extensions}


class ConfigError(Exception):
    pass


# The kind keys before the English names (2026-10-22) — a kept configuration still carrying them is refused
# by name, not read as a kind with no fate.
RENAMED_KIND_KEYS = {"nazwa": "name", "rozpoznanie": "recognition", "rozszerzenia": "extensions", "los": "fate",
                     "duzy_plik": "large_file", "duplikat": "duplicate", "miejsce": "place"}


def load_config(path: Path = CONFIG_PATH, contract: dict | None = None) -> Config:
    """The tool's configuration, checked: a kind list that would delete anything but a duplicate or the
    contract's technical copy is refused — the original is kept as a reference."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path}: unreadable ({exc.__class__.__name__}: {exc})") from exc
    contract = contract or L.load_contract()
    technical = str(contract.get("technical_copy_kind") or "")
    problems: list[str] = []
    kinds: dict[str, Kind] = {}
    for n, row in enumerate(data.get("kinds") or [], start=1):
        if not isinstance(row, dict):
            problems.append(f"kinds[{n}]: not a mapping")
            continue
        kid = str(row.get("id") or "")
        if not KIND_ID_RE.match(kid):
            problems.append(f"kinds[{n}]: id {kid!r} is not kebab-case")
            continue
        if kid in kinds:
            problems.append(f"kinds[{n}]: id {kid!r} used twice")
            continue
        if "zawsze_magazyn" in row:
            problems.append(f"kind {kid}: `zawsze_magazyn` is now `large_file` — a large file goes where the row on "
                            "large files of the placement rule set puts it, not always to the store")
        polish = [k for k in RENAMED_KIND_KEYS if k in row]
        if polish:
            problems.append(f"kind {kid}: renamed keys — " + ", ".join(f"`{k}` is now `{RENAMED_KIND_KEYS[k]}`" for k in polish))
            continue
        fate = row.get("fate")
        if fate not in ("kept", "deleted"):
            problems.append(f"kind {kid}: fate {fate!r} is not kept or deleted")
            continue
        kind = Kind(kid, str(row.get("name") or kid), str(row.get("recognition") or ""),
                    [str(e).lower() for e in row.get("extensions") or []], fate,
                    bool(row.get("large_file")), bool(row.get("duplicate")), str(row.get("place") or ""))
        if kind.fate == "deleted" and not kind.duplicate and kid != technical:
            problems.append(f"kind {kid}: deleted with no duplicate behind it, but the events contract's "
                            f"technical_copy_kind is {technical!r} — the original is kept")
        if kind.duplicate and kind.fate != "deleted":
            problems.append(f"kind {kid}: `duplicate` is only for a deleted kind")
        if kind.large_file and kind.fate != "kept":
            problems.append(f"kind {kid}: `large_file` is only for a kept kind")
        kinds[kid] = kind
    if technical and technical not in kinds:
        problems.append(f"the events contract's technical_copy_kind {technical!r} is not in the kind list")
    if not kinds:
        problems.append("no kinds")
    skip = data.get("skip") or {}
    try:
        threshold = int(float(data.get("size_threshold_mb", 10)) * MIB)
        quiet = int(data.get("quiet_seconds", 10))
    except (TypeError, ValueError):
        problems.append("size_threshold_mb and quiet_seconds must be numbers")
        threshold, quiet = 10 * MIB, 10
    if problems:
        raise ConfigError(f"{path}: " + "; ".join(problems))
    return Config(threshold_bytes=threshold, quiet_seconds=quiet,
                  root_files={str(x).casefold() for x in skip.get("root_files") or []},
                  suffixes=tuple(str(x).lower() for x in skip.get("suffixes") or []),
                  prefixes=tuple(str(x).lower() for x in skip.get("prefixes") or []),
                  names={str(x).casefold() for x in skip.get("names") or []},
                  kinds=kinds, technical_copy=technical)


# ─────────────────────────────── the disk ───────────────────────────────

@dataclass
class Waiting:
    """A file lying in the inbox."""
    path: Path
    rel: str                 # relative to inbox/, forward slashes — the intake's `plik`
    size: int
    mtime: datetime          # aware, local
    _sum: str | None = None

    @property
    def suma(self) -> str:
        if self._sum is None:
            self._sum = checksum(self.path)
        return self._sum

    def days(self, now: datetime) -> int:
        return max(0, (now - self.mtime).days)


def checksum(path: Path) -> str:
    """SHA-256 of the content, read in chunks — a video never sits in memory whole."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _hidden(path: Path, name: str) -> bool:
    if name.startswith("."):
        return True
    if os.name == "nt":
        try:
            return bool(path.stat(follow_symlinks=False).st_file_attributes & HIDDEN_ATTRS)
        except (OSError, AttributeError):
            return False
    return False


def skipped(path: Path, name: str, at_root: bool, cfg: Config) -> bool:
    """README at the inbox's root, hidden files, and placeholders of a file still being written."""
    low = name.casefold()
    if at_root and low in cfg.root_files:
        return True
    if _hidden(path, name) or low in cfg.names:
        return True
    return low.endswith(cfg.suffixes) or low.startswith(cfg.prefixes)


def mtime_of(st: os.stat_result) -> datetime:
    return datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).astimezone()


def waiting_files(inbox: Path, cfg: Config) -> list[Waiting]:
    """Every file an intake looks at, folders included, in a stable order. Hidden folders are not entered."""
    out: list[Waiting] = []
    if not inbox.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(inbox):
        here = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not _hidden(here / d, d))
        for name in sorted(filenames):
            p = here / name
            if skipped(p, name, here == inbox, cfg):
                continue
            try:
                st = p.stat()
            except OSError:          # gone between listing and looking — a settle or a person moved it
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            out.append(Waiting(p, p.relative_to(inbox).as_posix(), st.st_size, mtime_of(st)))
    return out


# ─────────────────────────────── the ledger ───────────────────────────────

@dataclass
class Book:
    """The register of intakes as the ledger holds it."""
    entries: list[L.Entry]
    station: str | None
    intakes: dict[str, L.Entry] = field(default_factory=dict)
    settled_by: dict[str, L.Entry] = field(default_factory=dict)
    unsettled: list[L.Entry] = field(default_factory=list)

    def __post_init__(self):
        for e in self.entries:
            if e.typ == INTAKE and e.id:
                self.intakes[e.id] = e
            elif e.typ == SETTLEMENT:
                self.settled_by.setdefault(str(e.data.get("przyjecie_ref")), e)
        self.unsettled = L.unsettled_intakes(self.entries)

    def here(self, e: L.Entry) -> bool:
        """Whether an intake was made on this station. A station with no name sees intakes with no station as its own."""
        return e.data.get("stacja") == self.station

    def unsettled_here(self) -> list[L.Entry]:
        return [e for e in self.unsettled if self.here(e)]

    def unsettled_elsewhere(self) -> list[L.Entry]:
        return [e for e in self.unsettled if not self.here(e)]

    def quick_match(self, w: Waiting) -> L.Entry | None:
        """This station's unsettled intake of the same path, size and modification time — the file has not changed
        since it was taken in, so its checksum need not be counted again."""
        for e in self.unsettled_here():
            d = e.data
            if d.get("plik") == w.rel and d.get("bajty") == w.size and _same_second(d.get("wrzucony"), w.mtime):
                return e
        return None

    def pair(self, rel: str, suma: str) -> L.Entry | None:
        """This station's unsettled intake of the same path and checksum."""
        for e in self.unsettled_here():
            if e.data.get("plik") == rel and e.data.get("suma") == suma:
                return e
        return None

    def loose_match(self, w: Waiting) -> L.Entry | None:
        """For the signal, which counts no checksum: this station's unsettled intake of the same path and size."""
        for e in self.unsettled_here():
            if e.data.get("plik") == w.rel and e.data.get("bajty") == w.size:
                return e
        return None

    def original(self, suma: str) -> L.Entry | None:
        """The first intake of a checksum, on any station, settled or not — preferring one that is not itself a duplicate."""
        same = sorted((e for e in self.intakes.values() if e.data.get("suma") == suma), key=lambda e: e.id)
        firsts = [e for e in same if not e.data.get("duplikat_ref")]
        return (firsts or same or [None])[0]

    def meeting_original(self, key: str) -> L.Entry | None:
        """The first intake of a meeting's transcript, on any station, settled or not — the same preference."""
        same = sorted((e for e in self.intakes.values() if entry_meeting(e) == key), key=lambda e: e.id)
        firsts = [e for e in same if not e.data.get("duplikat_ref")]
        return (firsts or same or [None])[0]


# ─────────────────────────────── meetings ───────────────────────────────

def entry_meeting(e: L.Entry) -> str | None:
    """The meeting an intake is a transcript of: its `spotkanie`, else — for an intake written before the field —
    the fixed shape of the description the transcript script gave it. The file itself is never read for this."""
    key = e.data.get("spotkanie")
    if isinstance(key, str) and MEETING_RE.match(key):
        return key
    opis = e.data.get("opis")
    found = LEGACY_MEETING_OPIS.match(opis) if isinstance(opis, str) else None
    return f"{found['tool']}:{found['id']}" if found else None


def front_matter(text: str) -> dict:
    """The YAML front matter of a Markdown file, {} when it has none or it does not parse."""
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    for end in range(1, min(len(lines), 400)):
        if lines[end].strip() == "---":
            try:
                data = yaml.safe_load("\n".join(lines[1:end]))
            except yaml.YAMLError:
                return {}
            return data if isinstance(data, dict) else {}
    return {}


def header_meetings(text: str) -> set[str]:
    """The meetings a transcript's header names, as `<tool>:<id>`: the front matter's `meeting_source` with
    `meeting_id` (written when the transcript is kept in the repository), or the line `Źródło: <tool>, spotkanie <id>`
    the transcript script writes. Only the header counts — the first HEADER_LINES lines."""
    found: set[str] = set()
    meta = front_matter(text)
    source, mid = meta.get("meeting_source"), meta.get("meeting_id")
    if isinstance(source, str) and isinstance(mid, (str, int)) and not isinstance(mid, bool):
        key = f"{source.strip()}:{str(mid).strip()}"
        if MEETING_RE.match(key):
            found.add(key)
    for line in text.lstrip("﻿").splitlines()[:HEADER_LINES]:
        hit = SOURCE_LINE.match(line.strip())
        if hit:
            found.add(f"{hit['tool']}:{hit['id']}")
    return found


def read_head(path: Path) -> str:
    with open(path, "rb") as fh:
        return fh.read(HEADER_BYTES).decode("utf-8", errors="replace")


def _same_second(value, moment: datetime) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return abs((L.when(value) - moment).total_seconds()) < 1
    except ValueError:
        return False


def read_book(root: Path, contract: dict | None = None) -> Book:
    contract = contract or L.load_contract()
    return Book(L.read_all(root, contract).entries, L.resolve_station(root, contract))


def entry_days(e: L.Entry, now: datetime) -> int:
    """How long an intake's file has waited: from its modification time, else from the intake."""
    try:
        start = L.when(str(e.data["wrzucony"])) if e.data.get("wrzucony") else L.id_time(e.id)
    except (ValueError, KeyError):
        start = L.id_time(e.id)
    return max(0, (now - start).days)


def append_entries(root: Path, entries: list[dict], *, session: str | None = None,
                   writer: str | None = None) -> tuple[list[str], str]:
    """Through append.py — the ledger's one writer. Returns (ids, "") or ([], the reason)."""
    if not entries:
        return [], ""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    cmd = [console_interpreter(), str(EVENTS / "append.py"), "--root", str(root), "--ids-only"]
    if session:
        env["CLAUDE_CODE_SESSION_ID"] = session
        cmd += ["--stream", session]
    if writer:
        cmd += ["--writer", writer]
    try:
        done = subprocess.run(cmd, input=json.dumps(entries, ensure_ascii=False), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env, timeout=APPEND_TIMEOUT_S, **NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], f"append.py did not run to its end ({exc.__class__.__name__})"
    if done.returncode != 0:
        return [], " ".join((done.stderr or done.stdout).split()) or f"append.py exit {done.returncode}"
    return done.stdout.split(), ""


def precheck(root: Path, contract: dict, book: Book, entry: dict, *, writer: str | None = None,
             will_exist: tuple[str, ...] = ()) -> list[str]:
    """What append.py would refuse in `entry`, asked before anything moves. `will_exist` names paths the
    caller is about to create (the place a settlement keeps the original in), whose absence is not yet a fault."""
    problems: list[str] = []
    try:
        L.resolve_writer(writer, root)
    except SystemExit as exc:
        problems.append(str(exc))
    people, prefix = L.registry_contract(root)
    data = {"id": PROBE_ID, "kiedy": L.now_local(), **entry}
    expected = {f"dokad: {p!r} does not exist in the repository" for p in will_exist}
    for level, msg in L.check_entry(data, contract, people, prefix, root, strict_paths=True):
        if level == "ERROR" and msg not in expected:
            problems.append(msg)
    for f in L.check_references(book.entries, contract, new=[L.Entry(0, data)], root=root):
        if f.level == "ERROR":
            problems.append(f.message)
    return problems


# ─────────────────────────────── the lock ───────────────────────────────

class Lock:
    """One intake at a time per checkout: an exclusive-create file in the station's state directory, outside
    anything git tracks; stale after LOCK_STALE (a run killed half-way does not block for ever)."""

    def __init__(self, root: Path):
        self.path = state_dir(root) / STATE_SUB / "intake.lock"
        self.held = False

    def acquire(self, wait_s: float = 0) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    continue
                if age > LOCK_STALE.total_seconds():
                    self.path.unlink(missing_ok=True)
                    continue
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.5)
                continue
            with os.fdopen(fd, "w") as fh:
                fh.write(f"{os.getpid()} {L.now_local()}\n")
            self.held = True
            return True

    def release(self) -> None:
        if self.held:
            self.path.unlink(missing_ok=True)
            self.held = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def log(root: Path, lines: list[str]) -> None:
    """The background run's summary, the last LOG_KEEP lines, in the station's state directory."""
    path = state_dir(root) / STATE_SUB / "intake.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        old = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        path.write_text("\n".join((old + lines)[-LOG_KEEP:]) + "\n", encoding="utf-8")
    except OSError:
        pass


# ─────────────────────────────── intake ───────────────────────────────

@dataclass
class Provenance:
    zrodlo: str = "plik"
    kanal: str | None = None
    nadawca: str | None = None
    opis: str | None = None
    spotkanie: str | None = None    # `<tool>:<id>` — the meeting a pulled transcript records


def intake_entry(w: Waiting, prov: Provenance) -> dict:
    entry = {"typ": INTAKE, "encja": ".", "plik": w.rel, "suma": w.suma, "bajty": w.size,
             "zrodlo": prov.zrodlo, "wrzucony": w.mtime.isoformat(timespec="seconds")}
    for key, value in (("nadawca", prov.nadawca), ("kanal", prov.kanal), ("opis", prov.opis),
                       ("spotkanie", prov.spotkanie)):
        if value:
            entry[key] = value
    return entry


def take_in(root: Path, files: list[Waiting], *, session: str | None, writer: str | None = None,
            prov: Provenance | None = None, book: Book | None = None) -> tuple[list[tuple[str, Waiting]], str]:
    """Write an intake for every file whose pair of path and checksum has no unsettled intake on this station.
    A checksum already taken in, here or anywhere, makes the entry a duplicate (`duplikat_ref` to the first
    intake); so does a meeting already taken in, when the provenance names one (`spotkanie` — a second pull of the
    same meeting, whose export differs byte for byte). Returns ([(id, file)], problem)."""
    if not files:
        return [], ""
    prov = prov or Provenance()
    book = book or read_book(root)
    fresh: list[Waiting] = []
    for w in files:
        if book.quick_match(w) is not None:
            continue
        try:
            if book.pair(w.rel, w.suma) is not None:
                continue
        except OSError:              # moved away or locked while being read — the next intake sees it
            continue
        fresh.append(w)
    first: list[tuple[dict, Waiting]] = []
    later: list[tuple[dict, Waiting, int]] = []
    in_batch: dict[str, int] = {}
    for w in fresh:
        entry = intake_entry(w, prov)
        known = book.original(w.suma)
        if known is None and prov.spotkanie:
            known = book.meeting_original(prov.spotkanie)
        if known is not None:
            entry["duplikat_ref"] = known.id
            first.append((entry, w))
        elif w.suma in in_batch:
            later.append((entry, w, in_batch[w.suma]))
        else:
            in_batch[w.suma] = len(first)
            first.append((entry, w))
    ids, problem = append_entries(root, [e for e, _ in first], session=session, writer=writer)
    if problem:
        return [], problem
    written = list(zip(ids, (w for _, w in first)))
    if later:
        for entry, _, index in later:
            entry["duplikat_ref"] = ids[index]
        more, problem = append_entries(root, [e for e, _, _ in later], session=session, writer=writer)
        written += list(zip(more, (w for _, w, _ in later)))
        if problem:
            return written, problem
    return written, ""


def resolve_session(explicit: str | None) -> str | None:
    """The session whose stream the intake writes to: --session (the hook's payload), else the session this runs
    in; None — append.py then gives the run a stream of its own, like any automaton."""
    sid = explicit or os.environ.get("CLAUDE_CODE_SESSION_ID")
    return sid if sid and L.STREAM_RE.match(sid) else None


def spawn_background(root: Path, session: str | None) -> None:
    """The intake in a process nobody waits for — the session-start hook returns at once."""
    command = [background_interpreter(), str(Path(__file__).resolve()), "intake", "--root", str(root), "--log"]
    if session:
        command += ["--session", session]
    flags = {"creationflags": DETACHED} if os.name == "nt" else {"start_new_session": True}
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["PYTHONUTF8"] = "1"
    subprocess.Popen(command, cwd=str(root), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, **flags)


def hook_session(raw: str) -> str | None:
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return None
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    return str(sid) if sid else None


def cmd_intake(args) -> int:
    root = Path(args.root).resolve()
    if args.hook:
        # The SessionStart hook: never a failure, never a wait, never a word.
        try:
            session = resolve_session(args.session or hook_session(sys.stdin.read()))
            if inbox_dir(root).is_dir():
                spawn_background(root, session)
        except Exception:  # noqa: BLE001 — a hook must not fail a session start
            pass
        return 0
    session = resolve_session(args.session)
    if args.background:
        if inbox_dir(root).is_dir():
            spawn_background(root, session)
            print("inbox: intake started in the background")
        else:
            print("inbox: no inbox/ — nothing to take in")
        return 0
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"inbox: {exc}", file=sys.stderr)
        return 1
    inbox = inbox_dir(root)
    if args.file:
        return intake_one(root, cfg, Path(args.file), session,
                          Provenance(args.source or "plik", args.channel, args.sender, None))
    if not inbox.is_dir():
        print("inbox: no inbox/ — nothing to take in")
        return 0
    with Lock(root) as lock:
        if not lock.acquire():
            print("inbox: another intake is running for this checkout — nothing done")
            return 0
        now = datetime.now().astimezone()
        files = [w for w in waiting_files(inbox, cfg) if (now - w.mtime).total_seconds() >= cfg.quiet_seconds]
        written, problem = take_in(root, files, session=session)
    lines = [f"{i}  {w.rel}" for i, w in written]
    summary = (f"inbox: taken in {len(written)}" if written else "inbox: nothing new") + \
        (f"; NOT written: {problem}" if problem else "")
    for line in lines + [summary]:
        print(line)
    if args.log:
        log(root, [f"{L.now_local()} {summary}"] + [f"  {line}" for line in lines])
    return 1 if problem else 0


def resolve_in_inbox(root: Path, given: str) -> tuple[Path, str]:
    """A file named relative to inbox/ (with or without the `inbox/` prefix) or by a path inside it."""
    inbox = inbox_dir(root).resolve()
    raw = Path(given.replace("\\", "/"))
    candidates = [raw] if raw.is_absolute() else [inbox / raw, root / raw, Path.cwd() / raw]
    for c in candidates:
        c = c.resolve()
        try:
            rel = c.relative_to(inbox).as_posix()
        except ValueError:
            continue
        if c.is_file():
            return c, rel
    raise Refused(f"{given}: no such file in {INBOX}/")


def intake_one(root: Path, cfg: Config, given: Path, session: str | None, prov: Provenance,
               writer: str | None = None) -> int:
    """`intake --file`: one file a transport adapter (or paste) has just written into the inbox, with its provenance."""
    try:
        path, rel = resolve_in_inbox(root, str(given))
    except Refused as exc:
        print(f"inbox: {exc}", file=sys.stderr)
        return 1
    with Lock(root) as lock:
        if not lock.acquire(LOCK_WAIT_S):
            print(f"inbox: another intake has held the lock for over {LOCK_WAIT_S} s — try again", file=sys.stderr)
            return 1
        st = path.stat()
        w = Waiting(path, rel, st.st_size, mtime_of(st))
        book = read_book(root)
        existing = book.pair(rel, w.suma)
        if existing is not None:
            print(f"{existing.id}  {rel}  (already taken in)")
            return 0
        written, problem = take_in(root, [w], session=session, writer=writer, prov=prov, book=book)
    if problem:
        print(f"inbox: nothing written — {problem}", file=sys.stderr)
        return 1
    for i, ww in written:
        print(f"{i}  {ww.rel}")
    return 0


# ─────────────────────────────── signal and list ───────────────────────────────

def other_stations(entries: list[L.Entry]) -> str:
    counts: dict[str, int] = {}
    for e in entries:
        name = str(e.data.get("stacja") or "bez nazwy")
        counts[name] = counts.get(name, 0) + 1
    return ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "—"


def signal(root: Path, cfg: Config) -> dict:
    """The heartbeat's number: files lying in this station's inbox. Reads the disk and the ledger; writes nothing."""
    now = datetime.now().astimezone()
    files = waiting_files(inbox_dir(root), cfg)
    book = read_book(root)
    elsewhere = book.unsettled_elsewhere()
    not_taken = [w for w in files if book.loose_match(w) is None]
    return {
        "value": len(files),
        "details": {
            "station": book.station or "bez nazwy",
            "not_taken": len(not_taken),
            "oldest_days": max((w.days(now) for w in files), default=0),
            "megabytes": round(sum(w.size for w in files) / MIB, 1),
            "other_stations_unsettled": len(elsewhere),
            "other_stations": other_stations(elsewhere),
            "inbox": "present" if inbox_dir(root).is_dir() else "absent",
        },
        "items": [{"name": w.rel, "days": w.days(now), "taken": book.loose_match(w) is not None,
                   "megabytes": round(w.size / MIB, 1)}
                  for w in sorted(files, key=lambda w: (w.mtime, w.rel))],
    }


def cmd_signal(args) -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"inbox: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(signal(Path(args.root).resolve(), cfg), ensure_ascii=False))
    return 0


def intake_json(e: L.Entry, now: datetime) -> dict:
    d = e.data
    return {"id": e.id, "plik": d.get("plik"), "suma": d.get("suma"), "bajty": d.get("bajty"),
            "duplikat_ref": d.get("duplikat_ref"), "pochodzi_z": d.get("pochodzi_z"), "zrodlo": d.get("zrodlo"),
            "wrzucony": d.get("wrzucony"), "nadawca": d.get("nadawca"), "kanal": d.get("kanal"),
            "opis": d.get("opis"), "spotkanie": entry_meeting(e), "stacja": d.get("stacja"),
            "days": entry_days(e, now)}


def listing(root: Path, cfg: Config) -> dict:
    """The files waiting here, each with its intake (matched by path and checksum), the intakes of this station
    whose file is gone, those waiting on other stations, and the kind list."""
    now = datetime.now().astimezone()
    book = read_book(root)
    files = waiting_files(inbox_dir(root), cfg)
    seen: set[str] = set()
    rows = []
    for w in files:
        match = book.quick_match(w)
        if match is None:
            try:
                match = book.pair(w.rel, w.suma)
            except OSError:
                match = None
        if match is not None:
            seen.add(match.id)
        rows.append({"file": w.rel, "bytes": w.size, "days": w.days(now), "over_threshold": w.size > cfg.threshold_bytes,
                     "intake": intake_json(match, now) if match else None})
    return {
        "station": book.station,
        "inbox": str(inbox_dir(root)),
        "present": inbox_dir(root).is_dir(),
        "threshold_mb": round(cfg.threshold_bytes / MIB, 1),
        "files": rows,
        "gone": [intake_json(e, now) for e in book.unsettled_here() if e.id not in seen],
        "elsewhere": [intake_json(e, now) for e in book.unsettled_elsewhere()],
        "kinds": [k.as_json() for k in cfg.kinds.values()],
    }


def cmd_list(args) -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"inbox: {exc}", file=sys.stderr)
        return 1
    data = listing(Path(args.root).resolve(), cfg)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return 0
    for row in data["files"]:
        tag = row["intake"]["id"] if row["intake"] else "no intake yet"
        print(f"{row['file']}  {row['bytes']} B  {row['days']} d  {tag}")
    for e in data["gone"]:
        print(f"{e['plik']}  intake {e['id']} — the file is no longer in {INBOX}/")
    for e in data["elsewhere"]:
        print(f"{e['plik']}  waits on station {e['stacja'] or 'bez nazwy'}, {e['days']} d  ({e['id']})")
    if not (data["files"] or data["gone"] or data["elsewhere"]):
        print("inbox: nothing waiting")
    return 0


# ─────────────────────────────── Git LFS ───────────────────────────────
#
# The row on large files of the placement rule set (placement.yaml in the root) keeps a large file in the
# repository with its content in Git LFS, and lets a company or a department name another place. The row is prose for a
# person; what it says is executed by git's own files, so this script asks git rather than read the prose: the Git LFS
# rules of the root .gitattributes (a department that keeps large files elsewhere takes its folder out with a `!filter`
# line and ignores the files in its folder's .gitignore).

GITATTRIBUTES = ".gitattributes"
LFS_ATTRS = "filter=lfs diff=lfs merge=lfs -text"
# git-lfs reads a blob as a pointer only when it is this small and starts with the spec line; a pointer is about 130
# bytes. An empty file is never converted, so an empty blob is no plain blob to stop.
POINTER_MAX = 1024
POINTER_HEAD = b"version https://git-lfs.github.com/spec/v1\n"
PROBE = "inbox-probe"     # the filter a lowest-precedence attributes file sets on every path, to see which no rule touches
INSTALL_LFS = ("install git-lfs (macOS: brew install git-lfs; Windows: it comes with Git for Windows) and run "
               "`git lfs install --skip-repo`")


def git(root: Path, *args: str, data: bytes | None = None) -> subprocess.CompletedProcess:
    """git in the repository at `root`, bytes in and out."""
    try:
        return subprocess.run(["git", "-C", str(root), *args], input=data, capture_output=True, **NO_WINDOW)
    except OSError as exc:
        raise GitError(f"git could not be started ({exc.__class__.__name__}: {exc})") from exc


def git_out(root: Path, *args: str, data: bytes | None = None) -> bytes:
    done = git(root, *args, data=data)
    if done.returncode != 0:
        raise GitError(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip() or done.returncode}")
    return done.stdout


def lfs_rule(line: str) -> bool:
    """A line of .gitattributes that puts paths into Git LFS: a pattern with `filter=lfs` among its attributes."""
    words = line.strip().split()
    return bool(words) and not words[0].startswith("#") and "filter=lfs" in words[1:]


def lfs_switched_on(attributes: str | None) -> bool:
    """Git LFS is switched on in a repository whose root .gitattributes holds a Git LFS rule."""
    return bool(attributes) and any(lfs_rule(line) for line in attributes.splitlines())


def worktree_attributes(root: Path) -> str | None:
    """The root .gitattributes as the working tree has it; None when there is none."""
    try:
        return (root / GITATTRIBUTES).read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as exc:
        raise Refused(f"{GITATTRIBUTES} is not UTF-8 ({exc}) — it cannot be read for its Git LFS rules") from exc
    except OSError as exc:
        raise Refused(f"{GITATTRIBUTES} cannot be read ({exc.__class__.__name__}: {exc})") from exc


def staged_attributes(root: Path) -> str | None:
    """The root .gitattributes as the commit holds it — the index; None when the index has none."""
    done = git(root, "cat-file", "blob", f":{GITATTRIBUTES}")
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def station_lfs_problem(root: Path) -> str | None:
    """Why git on this station would store a file under a Git LFS rule as a plain blob — None when it would not."""
    if not any(git(root, "config", "--get", f"filter.lfs.{key}").stdout.strip() for key in ("process", "clean")):
        return f"this station has no Git LFS filter, so git would store the file as a plain blob — {INSTALL_LFS}"
    if git(root, "lfs", "version").returncode != 0:
        return f"this station's git has a Git LFS filter but no git-lfs to run it — {INSTALL_LFS}"
    return None


def attr_filter(root: Path, rels: list[str], cached: bool = False) -> list[str]:
    """How the repository's rules set the `filter` attribute of each path, in order: `lfs`; `out` — a rule takes the
    path out of every filter (`!filter`, as a department that keeps large files elsewhere writes it, or `-filter`);
    `none` — no rule names a filter for it; or another filter's name. git answers `unspecified` both for a path no
    rule names and for one a `!filter` line takes out, so the question goes with a global attributes file that sets a
    probe filter on every path at the lowest precedence: the probe comes back only where no rule of the repository
    touches the path. `cached` reads .gitattributes from the index — what the commit holds — not the working tree."""
    if not rels:
        return []
    with tempfile.TemporaryDirectory(prefix="inbox-attr-") as tmp:
        probe = Path(tmp) / "attributes"
        probe.write_text(f"* filter={PROBE}\n", encoding="utf-8")
        out = git_out(root, "-c", f"core.attributesFile={probe}", "check-attr", *(["--cached"] if cached else []),
                      "-z", "--stdin", "filter", data=b"".join(r.encode("utf-8") + b"\0" for r in rels))
    parts = out.decode("utf-8", "replace").split("\0")
    values = [parts[i + 2] for i in range(0, len(parts) - 2, 3)]
    if len(values) != len(rels):
        raise GitError(f"git check-attr answered for {len(values)} paths out of {len(rels)}")
    named = {PROBE: "none", "unspecified": "out", "unset": "out"}
    return [named.get(value, value) for value in values]


def ignored(root: Path, rel: str) -> bool:
    return git(root, "check-ignore", "-q", "--", rel).returncode == 0


def lfs_pattern(rel: str) -> str:
    """The pattern `git lfs track --filename` writes for one path — glob characters, a backslash and `#` escaped,
    whitespace as `[[:space:]]` — anchored at the root when the path has no folder, so it matches that path alone."""
    pattern = re.sub(r"([\\*?\[\]])", r"\\\1", rel)
    pattern = pattern.replace("#", "\\#")
    pattern = re.sub(r"\s", "[[:space:]]", pattern)
    if pattern.startswith(("!", '"')):
        pattern = "\\" + pattern
    return pattern if "/" in rel else "/" + pattern


def with_lfs_line(text: str, line: str) -> str:
    """.gitattributes with `line` right after its last Git LFS rule: inside the Git LFS block, ahead of the lines that
    take a folder out of Git LFS (`!filter`), which stay last so that they win. The file's line ends are kept."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = re.split(r"\r?\n", text)
    if lines and lines[-1] == "":
        lines.pop()
    last = max((i for i, existing in enumerate(lines) if lfs_rule(existing)), default=None)
    if last is None:
        raise Refused(f"{GITATTRIBUTES} holds no Git LFS rule — Git LFS is not switched on in this repository")
    lines.insert(last + 1, line)
    return nl.join(lines) + nl


def add_lfs_line(root: Path, rel: str) -> tuple[str, bytes]:
    """Writes the Git LFS line for `rel` into the root .gitattributes and checks that git now puts `rel` through Git LFS;
    puts the file back and refuses when it does not. Returns the line and the file's content before, for an undo."""
    path = root / GITATTRIBUTES
    try:
        before = path.read_bytes()
        text = before.decode("utf-8")
    except FileNotFoundError as exc:
        raise Refused(f"there is no {GITATTRIBUTES} — Git LFS is not switched on in this repository") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f"{GITATTRIBUTES} cannot be read ({exc.__class__.__name__}: {exc})") from exc
    line = f"{lfs_pattern(rel)} {LFS_ATTRS}"
    after = with_lfs_line(text, line).encode("utf-8")     # the whole new content, counted before the file is opened
    try:
        path.write_bytes(after)
    except OSError as exc:
        restore_attributes(root, before)
        raise Refused(f"{GITATTRIBUTES} could not be written ({exc.__class__.__name__}: {exc})") from exc
    try:
        got = attr_filter(root, [rel])[0]
    except GitError as exc:
        got = f"unknown — {exc}"
    if got != "lfs":
        restore_attributes(root, before)
        raise Refused(f"the line written for {rel} does not put it into Git LFS in git's eyes (filter: {got}) — "
                      f"{GITATTRIBUTES} is back as it was; add the rule by hand")
    return line, before


def restore_attributes(root: Path, before: bytes) -> str:
    """Puts the root .gitattributes back as it was; says what happened, for the message of an undo."""
    try:
        (root / GITATTRIBUTES).write_bytes(before)
        return f"{GITATTRIBUTES} is back as it was"
    except OSError as exc:
        return f"AND {GITATTRIBUTES} could not be put back ({exc.__class__.__name__}) — remove the line by hand"


def sh(rel: str) -> str:
    return shlex.quote(rel)


# ─────────────────────────────── settle ───────────────────────────────

@dataclass
class Plan:
    los: str
    target: Path | None      # where the file goes; None for a deletion
    dokad: str | None        # the repo path recorded, for `w-repozytorium`
    zrodla: str | None       # what a note's `zrodla` points at
    note: str = ""
    git_lfs: bool = False    # a large file kept in the repository, its content in Git LFS
    lfs_line: str | None = None   # the Git LFS line its path needs in the root .gitattributes, written on settling
    duplikat_pliku: str | None = None   # a deleted duplicate's original: a file kept in the repository


def repo_target(root: Path, given: str) -> tuple[Path, str]:
    """A free path in the repository, outside the inbox, git's folder and the ledger."""
    rel = given.replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or ".." in rel.split("/"):
        raise Refused(f"--to {given!r}: a path relative to the repository root, without `..`")
    first = rel.split("/")[0].casefold()
    if first in (INBOX, ".git", "events"):
        raise Refused(f"--to {given!r}: not inside {first}/")
    path = root / rel
    if path.exists():
        raise Refused(f"--to {rel}: already taken — name a free path")
    return path, rel


def kept_original(root: Path, given: str, intake: L.Entry, w: Waiting) -> str:
    """`settle --kind duplicate --original PATH`: the file kept in the repository that this one duplicates, though
    it came by another way than this inbox. Checked here, not asserted by the caller (only a duplicate of a kept
    file goes): the path is a file git tracks, and it holds the same content, or its header names the meeting the
    intake records (`spotkanie`, or the transcript script's description of an older intake)."""
    rel = given.replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or ".." in rel.split("/"):
        raise Refused(f"--original {given!r}: a path relative to the repository root, without `..`")
    if rel.split("/")[0].casefold() in (INBOX, ".git", "events"):
        raise Refused(f"--original {given!r}: not inside {rel.split('/')[0]}/ — the original is a file kept in the "
                      "repository")
    path = root / rel
    if not path.is_file():
        raise Refused(f"--original {rel}: no such file in the repository")
    if git(root, "ls-files", "--error-unmatch", "--", rel).returncode != 0:
        raise Refused(f"--original {rel}: git does not track it — only a file kept in the repository is an original")
    if checksum(path) == w.suma:
        return rel
    key = entry_meeting(intake)
    if key is None:
        raise Refused(f"--original {rel}: its content differs from {w.rel}, and the intake {intake.id} names no meeting "
                      "— nothing shows it is the same material")
    if key not in header_meetings(read_head(path)):
        raise Refused(f"--original {rel}: its header does not name the meeting {key} — a kept transcript names it in "
                      "its front matter (`meeting_source`, `meeting_id`) or in the line `Źródło: <tool>, spotkanie <id>`")
    return rel


def plan_settlement(root: Path, cfg: Config, kind: Kind, intake: L.Entry, w: Waiting, to: str | None,
                    original: str | None = None) -> Plan:
    if kind.fate == "deleted":
        note = " (--to ignored: the file is deleted)" if to else ""
        ref = intake.data.get("duplikat_ref")
        if kind.duplicate and not ref:
            if not original:
                raise Refused(f"{w.rel} is not a duplicate: its intake {intake.id} carries no duplikat_ref — a file kept "
                              "in the repository that came by another way is named with --original <path>")
            rel = kept_original(root, original, intake, w)
            return Plan("usuniety", None, None, rel, note, duplikat_pliku=rel)
        if original:
            note += " (--original ignored: " + ("the intake points at its original)" if ref else "not a duplicate)")
        return Plan("usuniety", None, None, f"{SOURCE_PREFIX}{ref}" if ref else None, note)
    ext = Path(w.rel).suffix.lower()
    recording = kind.large_file or ext in cfg.large_extensions
    if recording or w.size > cfg.threshold_bytes:
        why = "recording or video" if recording else f"above {cfg.threshold_bytes // MIB} MB"
        if lfs_switched_on(worktree_attributes(root)):
            return plan_git_lfs(root, w, to, why)
        # Git LFS not switched on in this repository: the station's store, as before.
        hexsum = w.suma.split(":", 1)[1]
        name = hexsum + (ext if EXT_RE.match(ext) else "")
        note = f" ({why}; --to ignored)" if to else f" ({why})"
        return Plan("w-magazynie-stacji", store_dir(root) / name, None, f"{SOURCE_PREFIX}{intake.id}", note)
    if not to:
        raise Refused(f"{w.rel}: kept in the repository (kind {kind.id}) — name the free path with --to")
    path, rel = repo_target(root, to)
    return Plan("w-repozytorium", path, rel, rel)


def plan_git_lfs(root: Path, w: Waiting, to: str | None, why: str) -> Plan:
    """A large file kept in the repository with its content in Git LFS — the row on large files of the placement rule
    set, as the root .gitattributes and the ignore rules execute it for the path `--to` names."""
    if not to:
        raise Refused(f"{w.rel}: {why} — kept in the repository with its content in Git LFS (the row on large files, "
                      "placement.yaml) — name the free path with --to")
    path, rel = repo_target(root, to)
    problem = station_lfs_problem(root)
    if problem:
        raise Refused(f"{w.rel}: {problem}; the file stays")
    if ignored(root, rel):
        raise Refused(f"--to {rel}: git ignores this path — its folder keeps such files outside the repository (the "
                      "row on large files in the placement rule set of its department or company); the file stays")
    attr = attr_filter(root, [rel])[0]
    if attr == "lfs":
        return Plan("w-repozytorium", path, rel, rel, f" ({why}; into Git LFS by {GITATTRIBUTES})", git_lfs=True)
    if attr == "out":
        raise Refused(f"--to {rel}: {GITATTRIBUTES} takes this folder out of Git LFS (`!filter`) — its department "
                      "keeps large files elsewhere (the row on large files in its placement.yaml); the file stays")
    if attr != "none":
        raise Refused(f"--to {rel}: another filter ({attr}) handles this path in {GITATTRIBUTES}; the file stays")
    return Plan("w-repozytorium", path, rel, rel, f" ({why}; into Git LFS by a line for this path in {GITATTRIBUTES})",
                git_lfs=True, lfs_line=f"{lfs_pattern(rel)} {LFS_ATTRS}")


def remove_empty_parents(path: Path, stop: Path) -> None:
    """Folders a dropped folder leaves behind once its files are settled — up to, never including, the inbox."""
    parent = path.parent
    while parent != stop and stop in parent.parents:
        try:
            parent.rmdir()
        except OSError:
            return
        parent = parent.parent


def cmd_settle(args) -> int:
    root = Path(args.root).resolve()
    contract = L.load_contract()
    try:
        cfg = load_config(contract=contract)
        kind = cfg.kinds.get(args.kind)
        if kind is None:
            raise Refused(f"kind {args.kind!r} is not on the list ({', '.join(cfg.kinds)}) — the file stays in {INBOX}/; "
                          "material no kind fits goes to the person as a question")
        path, rel = resolve_in_inbox(root, args.file)
        entities = list(dict.fromkeys(e.replace("\\", "/").strip().rstrip("/") for e in args.entities))
        for entity in entities:
            if not entity or not (root / entity).is_dir():
                raise Refused(f"--entities {entity!r}: no such folder in the repository")
        st = path.stat()
        w = Waiting(path, rel, st.st_size, mtime_of(st))
        book = read_book(root, contract)
        intake = book.pair(rel, w.suma)
        if intake is None:
            raise Refused(f"{rel}: no intake of this file on this station — run `intake` first (the file stays)")
        if args.original and kind.fate != "deleted":
            raise Refused(f"--original names the kept file a deleted duplicate repeats — not for kind {kind.id}")
        plan = plan_settlement(root, cfg, kind, intake, w, args.to, args.original)
        entry = {"typ": SETTLEMENT, "encja": entities[0], "przyjecie_ref": intake.id, "rodzaj": kind.id,
                 "los": plan.los, "encje": entities, "przez": args.by}
        if plan.dokad:
            entry["dokad"] = plan.dokad
        if plan.duplikat_pliku:
            entry["duplikat_pliku"] = plan.duplikat_pliku
        problems = precheck(root, contract, book, entry, will_exist=(plan.dokad,) if plan.dokad else ())
        if problems:
            raise Refused("the ledger would refuse the settlement: " + "; ".join(problems))
    except (Refused, ConfigError) as exc:
        print(f"inbox: refused — {exc}", file=sys.stderr)
        return 1
    where = plan.dokad or (str(plan.target) if plan.target else
                           f"deleted (duplicate of {plan.duplikat_pliku})" if plan.duplikat_pliku else "deleted")
    result = {"plik": rel, "przyjecie": intake.id, "rodzaj": kind.id, "los": plan.los, "dokad": plan.dokad,
              "magazyn": str(plan.target) if plan.los == "w-magazynie-stacji" else None, "zrodla": plan.zrodla,
              "duplikat_pliku": plan.duplikat_pliku, "git_lfs": plan.git_lfs, "gitattributes": plan.lfs_line}
    attributes_line = f"\n  {GITATTRIBUTES} + {plan.lfs_line}" if plan.lfs_line else ""
    if args.dry_run:
        print(json.dumps({**result, "dry_run": True}, ensure_ascii=False) if args.json
              else f"would settle {rel}: {plan.los} → {where}{plan.note}{attributes_line}")
        return 0

    inbox = inbox_dir(root)
    # The Git LFS line first — checked against git, and nothing has moved when it fails — then the move, then the entry;
    # each step is undone when a later one fails: the entry never claims what did not happen, and a file never
    # disappears without its entry.
    attributes_before: bytes | None = None
    if plan.lfs_line:
        try:
            plan.lfs_line, attributes_before = add_lfs_line(root, plan.dokad)
        except Refused as exc:
            print(f"inbox: refused — {exc}; the file stays", file=sys.stderr)
            return 1

    def undo_attributes() -> str:
        return f"; {restore_attributes(root, attributes_before)}" if attributes_before is not None else ""

    staged: Path | None = None
    moved_to: Path | None = None
    try:
        if plan.los == "usuniety" or (plan.los == "w-magazynie-stacji" and plan.target.exists()):
            # Deleted, or the store already holds this very content: put the file aside until the entry is written.
            staged = inbox / STAGING / f"{secrets.token_hex(4)}-{path.name}"
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(staged))
        else:
            plan.target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(plan.target))
            moved_to = plan.target
    except OSError as exc:
        print(f"inbox: refused — {rel} could not be moved ({exc.__class__.__name__}: {exc}); the file stays"
              f"{undo_attributes()}", file=sys.stderr)
        return 1
    ids, problem = append_entries(root, [entry], session=resolve_session(None))
    if problem:
        back = staged or moved_to
        try:
            shutil.move(str(back), str(path))
            undone = f"the file is back in {INBOX}/{rel}"
        except OSError as exc:
            undone = f"AND the file could not be put back — it lies at {back} ({exc.__class__.__name__})"
        print(f"inbox: nothing written — {problem}; {undone}{undo_attributes()}", file=sys.stderr)
        return 1
    if staged is not None:
        staged.unlink(missing_ok=True)
        try:
            staged.parent.rmdir()
        except OSError:
            pass
    remove_empty_parents(path, inbox)
    result["id"] = ids[0] if ids else None
    result["gitattributes"] = plan.lfs_line
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return 0
    print(f"{result['id']}  {SETTLEMENT}  {plan.los}  {where}{plan.note}" +
          (f"  zrodla: {plan.zrodla}" if plan.zrodla else "") + attributes_line)
    if plan.lfs_line:
        # A station that checks out a commit holding the file without the line gets the pointer's text, not the file.
        print(f"  next: commit {GITATTRIBUTES} (scope repo) first, then the file — git puts it into Git LFS only "
              "while the line is in place")
    return 0


# ─────────────────────────────── paste ───────────────────────────────

def slugify(text: str, limit: int = 40) -> str:
    text = unicodedata.normalize("NFKD", text.translate(POLISH))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:limit].strip("-")
    return slug or "tekst"


def cmd_paste(args) -> int:
    root = Path(args.root).resolve()
    contract = L.load_contract()
    try:
        text = sys.stdin.buffer.read().decode("utf-8") if hasattr(sys.stdin, "buffer") else sys.stdin.read()
    except UnicodeDecodeError:
        print("inbox: refused — the text on stdin is not UTF-8", file=sys.stderr)
        return 1
    if not text.strip():
        print("inbox: refused — nothing on stdin", file=sys.stderr)
        return 1
    people, _prefix = L.registry_contract(root)
    if args.by not in people:
        # The ledger checks a writer's shape only; the person who pasted has to be one of ours.
        print(f"inbox: refused — --by {args.by!r} is not a person in the people registry {sorted(people)}", file=sys.stderr)
        return 1
    if args.meeting and not MEETING_RE.match(args.meeting):
        print(f"inbox: refused — --meeting {args.meeting!r}: `<tool>:<meeting id>` — the tool in lower case, the id of "
              "letters, digits, `.`, `_` and `-`", file=sys.stderr)
        return 1
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    slug = slugify(args.slug or first_line)
    prov = Provenance("wklejka", None, args.sender, args.source.strip(), args.meeting or None)
    inbox = inbox_dir(root)
    day = datetime.now().astimezone().date().isoformat()
    with Lock(root) as lock:
        if not lock.acquire(LOCK_WAIT_S):
            print(f"inbox: refused — another intake has held the lock for over {LOCK_WAIT_S} s; try again", file=sys.stderr)
            return 1
        name, n = f"{day}-wklejka-{slug}.md", 2
        while (inbox / name).exists():
            name, n = f"{day}-wklejka-{slug}-{n}.md", n + 1
        rel = name
        # Check the entry before the file exists, so a refusal leaves nothing behind.
        probe = {"typ": INTAKE, "encja": ".", "plik": rel, "suma": "sha256:" + "0" * 64, "bajty": 0,
                 "zrodlo": "wklejka", "opis": prov.opis}
        if prov.nadawca:
            probe["nadawca"] = prov.nadawca
        if prov.spotkanie:
            probe["spotkanie"] = prov.spotkanie
        problems = precheck(root, contract, Book([], None), probe, writer=args.by)
        if problems:
            print("inbox: refused — " + "; ".join(problems), file=sys.stderr)
            return 1
        inbox.mkdir(parents=True, exist_ok=True)
        path = inbox / name
        path.write_bytes(text.encode("utf-8"))
        st = path.stat()
        w = Waiting(path, rel, st.st_size, mtime_of(st))
        written, problem = take_in(root, [w], session=resolve_session(None), writer=args.by, prov=prov)
        if problem or not written:
            path.unlink(missing_ok=True)
            print(f"inbox: nothing written — {problem or 'no intake'}; the pasted file was removed", file=sys.stderr)
            return 1
    print(f"{written[0][0]}  {INBOX}/{rel}")
    return 0


# ─────────────────────────────── source ───────────────────────────────

def resolve_source(root: Path, ref: str) -> tuple[int, dict]:
    """Where an original lies, from a note's `zrodla`: (exit code, what was found)."""
    if not ref.startswith(SOURCE_PREFIX):
        rel = ref.replace("\\", "/")
        path = root / rel
        if path.exists():
            return 0, {"ref": ref, "where": "repository", "path": rel}
        return 1, {"ref": ref, "where": "missing", "reason": f"{rel} does not exist in the repository"}
    event_id = ref[len(SOURCE_PREFIX):].strip()
    book = read_book(root)
    intake = book.intakes.get(event_id)
    if intake is None:
        return 1, {"ref": ref, "where": "missing", "reason": f"{event_id} is not an intake in the ledger"}
    d = intake.data
    station = d.get("stacja") or "bez nazwy"
    settlement = book.settled_by.get(event_id)
    if settlement is None:
        if book.here(intake):
            path = inbox_dir(root) / str(d.get("plik"))
            if path.is_file():
                return 0, {"ref": ref, "where": "inbox", "path": str(path), "settled": False}
            return 1, {"ref": ref, "where": "missing", "reason": f"not settled, and {INBOX}/{d.get('plik')} is gone"}
        return 3, {"ref": ref, "where": "other-station", "station": station, "settled": False,
                   "reason": f"waits in {INBOX}/{d.get('plik')} on station {station}"}
    s = settlement.data
    if s.get("los") == "w-repozytorium":
        dokad = str(s.get("dokad"))
        if (root / dokad).exists():
            return 0, {"ref": ref, "where": "repository", "path": dokad}
        return 1, {"ref": ref, "where": "missing", "reason": f"settled into {dokad}, which no longer exists"}
    if s.get("los") == "w-magazynie-stacji":
        if not book.here(intake):
            return 3, {"ref": ref, "where": "other-station", "station": station, "settled": True,
                       "reason": f"in the store of raw material of station {station}"}
        hexsum = str(d.get("suma", "")).split(":", 1)[-1]
        hits = sorted(store_dir(root).glob(f"{hexsum}*")) if hexsum else []
        if hits:
            return 0, {"ref": ref, "where": "store", "path": str(hits[0])}
        return 1, {"ref": ref, "where": "missing", "reason": f"not in this station's store ({store_dir(root)})"}
    original = d.get("duplikat_ref")
    if original and original != event_id:
        code, found = resolve_source(root, f"{SOURCE_PREFIX}{original}")
        return code, {**found, "ref": ref, "via": f"{SOURCE_PREFIX}{original}"}
    kept = s.get("duplikat_pliku")
    if isinstance(kept, str) and kept:
        code, found = resolve_source(root, kept)
        return code, {**found, "ref": ref, "via": kept}
    return 1, {"ref": ref, "where": "deleted", "reason": f"deleted as {s.get('rodzaj')} — no original kept"}


def cmd_source(args) -> int:
    code, found = resolve_source(Path(args.root).resolve(), args.ref)
    if args.json:
        print(json.dumps(found, ensure_ascii=False))
    elif code == 0:
        print(found["path"])
    else:
        print(f"inbox: {found['ref']}: {found['reason']}", file=sys.stderr if code == 1 else sys.stdout)
    return code


# ─────────────────────────────── migrate ───────────────────────────────

def entity_inboxes(root: Path) -> list[Path]:
    """`<ENTITY>/inbox/` directly under every folder entity the task contract's layout knows (tools/tasks/layout.py)."""
    sys.path.insert(0, str(CODE_ROOT / "tools" / "tasks"))
    import layout  # noqa: PLC0415

    schema = root / "tools" / "tasks" / "schema.yaml"
    lay = layout.load(root, layout.load_schema(schema) if schema.exists() else {})
    return [e / INBOX for e in lay.folder_entities() if (e / INBOX).is_dir()]


def tracked(root: Path, paths: list[Path]) -> set[str]:
    if not paths:
        return set()
    try:
        done = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", *[str(p) for p in paths]],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", **NO_WINDOW)
    except OSError:
        return set()
    return {x for x in done.stdout.split("\0") if x} if done.returncode == 0 else set()


def free_name(target_dir: Path, name: str, entity: str, planned: set[Path]) -> Path:
    """`name` in the root inbox, else prefixed with the entity's name, else numbered too — never over another
    file, nor over a name this run has already given (which a dry run has not created)."""
    candidate, n = target_dir / name, 1
    while candidate.exists() or candidate in planned:
        candidate = target_dir / (f"{entity}-{name}" if n == 1 else f"{entity}-{n}-{name}")
        n += 1
    planned.add(candidate)
    return candidate


def has_material(path: Path) -> bool:
    """A file that is not hidden, or a folder holding one."""
    if path.is_file():
        return not _hidden(path, path.name)
    return any(p.is_file() and not any(_hidden(p, part) for part in p.relative_to(path).parts)
               for p in path.rglob("*"))


def cmd_migrate(args) -> int:
    root = Path(args.root).resolve()
    target = inbox_dir(root)
    verb = "would " if args.dry_run else ""
    failures = 0
    boxes = entity_inboxes(root)
    in_git = tracked(root, boxes)
    if not boxes:
        print("inbox: no entity has an inbox/ — nothing to migrate")
        return 0
    planned: set[Path] = set()

    def git_note(rel: str) -> str:
        return " (tracked in git)" if any(t == rel or t.startswith(rel + "/") for t in in_git) else ""

    for box in boxes:
        rel_box = box.relative_to(root).as_posix()
        children = sorted(box.iterdir(), key=lambda p: p.name)
        material = [c for c in children if not _hidden(c, c.name) and has_material(c)]
        leftovers = [c.name for c in children if c not in material]
        if not material:
            what = f"holds only {', '.join(leftovers)}" if leftovers else "empty"
            print(f"{verb}remove {rel_box} ({what}){git_note(rel_box)}")
            if not args.dry_run:
                try:
                    shutil.rmtree(box)
                except OSError as exc:
                    print(f"  failed: {exc}")
                    failures += 1
            continue
        moved_all = True
        for child in material:
            dest = free_name(target, child.name, box.parent.name, planned)
            files = sum(1 for _ in child.rglob("*") if _.is_file()) if child.is_dir() else 1
            rel_child = child.relative_to(root).as_posix()
            print(f"{verb}move {rel_child} → {dest.relative_to(root).as_posix()} "
                  f"({files} file{'s' if files != 1 else ''}){git_note(rel_child)}")
            if not args.dry_run:
                try:
                    target.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(child), str(dest))
                except OSError as exc:
                    print(f"  failed: {exc}")
                    failures += 1
                    moved_all = False
        if not moved_all:
            # Never remove a folder still holding material that did not move.
            print(f"  {rel_box} left in place — a move failed")
            continue
        print(f"{verb}remove {rel_box}" + (f" (with {', '.join(leftovers)})" if leftovers else ""))
        if not args.dry_run:
            try:
                shutil.rmtree(box)
            except OSError as exc:
                print(f"  failed: {exc}")
                failures += 1
    return 1 if failures else 0


# ─────────────────────────────── track, check-staged ───────────────────────────────

def repo_path(given: str) -> str:
    """A path relative to the repository root, forward slashes — refused when it climbs out or is absolute."""
    rel = given.replace("\\", "/").strip()
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or ".." in rel.split("/"):
        raise Refused(f"{given!r}: a path relative to the repository root, without `..`")
    return rel


def cmd_track(args) -> int:
    root = Path(args.root).resolve()
    try:
        rel = repo_path(args.path)
        if not lfs_switched_on(worktree_attributes(root)):
            raise Refused(f"{GITATTRIBUTES} holds no Git LFS rule — Git LFS is not switched on in this repository")
        attr = attr_filter(root, [rel])[0]
        if attr == "lfs":
            print(f"{rel} already goes through Git LFS — nothing written")
            return 0
        if attr == "out":
            raise Refused(f"{rel}: {GITATTRIBUTES} takes its folder out of Git LFS (`!filter`) — its department keeps "
                          "large files elsewhere (the row on large files in its placement.yaml); nothing written")
        if attr != "none":
            raise Refused(f"{rel}: another filter ({attr}) handles this path in {GITATTRIBUTES}; nothing written")
        line, _ = add_lfs_line(root, rel)
    except Refused as exc:
        print(f"inbox: refused — {exc}", file=sys.stderr)
        return 1
    print(f"{GITATTRIBUTES} + {line}")
    print(f"next: git add {GITATTRIBUTES} && git add --renormalize -- {sh(rel)}")
    return 0


@dataclass
class Unfit:
    """A staged file whose content should go through Git LFS and does not — or a pointer no rule of the commit covers."""
    path: str
    size: int
    attr: str                # how the commit's .gitattributes set its filter — `lfs`, `out`, `none` (attr_filter)
    over: bool               # a plain blob above the threshold
    pointer: bool            # the staged content is a Git LFS pointer


def staged_blobs(root: Path) -> list[tuple[str, str]]:
    """(path, blob) for every regular file the commit adds or changes. A path renamed or copied with its content
    unchanged is left out — its blob is in the history already."""
    head = git(root, "rev-parse", "-q", "--verify", "HEAD^{tree}")
    base = (head.stdout.decode().strip() if head.returncode == 0
            else git_out(root, "hash-object", "-t", "tree", "--stdin", data=b"").decode().strip())
    raw = git_out(root, "diff-index", "--cached", "-z", "-M", "--no-abbrev", "--diff-filter=ACMRT", base)
    fields = raw.decode("utf-8", "replace").split("\0")
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(fields) and fields[i].startswith(":"):
        _old_mode, new_mode, old_blob, new_blob, status = fields[i][1:].split()[:5]
        moved = status[0] in "RC"
        path = fields[i + 2] if moved else fields[i + 1]
        i += 3 if moved else 2
        if new_mode not in ("100644", "100755") or (moved and old_blob == new_blob):
            continue
        out.append((path, new_blob))
    return out


def blob_sizes(root: Path, blobs: list[str]) -> dict[str, int]:
    out = git_out(root, "cat-file", "--batch-check=%(objectname) %(objectsize)",
                  data="".join(b + "\n" for b in blobs).encode())
    sizes: dict[str, int] = {}
    for line in out.decode().splitlines():
        name, _, size = line.partition(" ")
        if size.isdigit():
            sizes[name] = int(size)
    return sizes


def pointer_blobs(root: Path, blobs: list[str]) -> set[str]:
    """Which of these (small) blobs are Git LFS pointers — read in one `git cat-file --batch`."""
    if not blobs:
        return set()
    out = git_out(root, "cat-file", "--batch", data="".join(b + "\n" for b in blobs).encode())
    found: set[str] = set()
    pos = 0
    while pos < len(out):
        end = out.index(b"\n", pos)
        head = out[pos:end].decode().split()
        if len(head) != 3:                     # `<blob> missing` — nothing follows it
            pos = end + 1
            continue
        name, _kind, size = head
        body = out[end + 1:end + 1 + int(size)]
        if body.startswith(POINTER_HEAD):
            found.add(name)
        pos = end + 1 + int(size) + 1
    return found


def unfit_staged(root: Path, cfg: Config) -> list[Unfit]:
    """The staged files that should go through Git LFS and do not. Nothing while the commit holds no Git LFS rule:
    before Git LFS is switched on, large files go into git as they always did (the row on large files)."""
    if not lfs_switched_on(staged_attributes(root)):
        return []
    staged = staged_blobs(root)
    if not staged:
        return []
    sizes = blob_sizes(root, list(dict.fromkeys(blob for _, blob in staged)))
    attrs = attr_filter(root, [path for path, _ in staged], cached=True)
    pointers = pointer_blobs(root, sorted({blob for _, blob in staged if 0 < sizes.get(blob, 0) < POINTER_MAX}))
    found: list[Unfit] = []
    for (path, blob), attr in zip(staged, attrs):
        size, pointer = sizes.get(blob, 0), blob in pointers
        over = size > cfg.threshold_bytes
        if over or (attr == "lfs" and size > 0 and not pointer) or (pointer and attr != "lfs"):
            found.append(Unfit(path, size, attr, over, pointer))
    return found


def unfit_report(found: list[Unfit], cfg: Config) -> list[str]:
    threshold = f"{cfg.threshold_bytes // MIB} MB"
    lines = [f"pre-commit: {len(found)} staged file(s) should go through Git LFS and do not — a plain blob stays in the "
             "history of every clone, and the history is not rewritten (the row on large files in "
             "placement.yaml):"]
    for u in found:
        size = f"{u.size / MIB:.1f} MB"
        if u.pointer:
            lines += [f"  {u.path} — a Git LFS pointer, but no Git LFS rule of this commit covers it: a station that "
                      "checks the commit out gets the pointer's text, not the file",
                      f"      git add {GITATTRIBUTES}   (the line for this path goes into the same commit, or an earlier one)"]
        elif u.attr == "lfs":
            lines += [f"  {u.path} — {size}; a Git LFS rule covers it, but git on this station stored it as a plain "
                      "blob (no Git LFS filter here)",
                      f"      {INSTALL_LFS}, then: git add --renormalize -- {sh(u.path)}"]
        elif u.attr == "out":
            lines += [f"  {u.path} — {size}, above the threshold of {threshold}; {GITATTRIBUTES} takes its folder out of "
                      "Git LFS (`!filter`): its department keeps such files outside the repository",
                      f"      git rm --cached -- {sh(u.path)}   and put the file where the row on large files in its "
                      "placement.yaml says"]
        else:
            lines += [f"  {u.path} — {size}, above the threshold of {threshold}; no Git LFS rule covers it",
                      f"      tools/py tools/inbox/inbox.py track {sh(u.path)}",
                      f"      git add {GITATTRIBUTES} && git add --renormalize -- {sh(u.path)}"]
    return lines


def cmd_check_staged(args) -> int:
    root = Path(args.root).resolve()
    try:
        cfg = load_config()
        found = unfit_staged(root, cfg)
    except (ConfigError, Refused) as exc:
        print(f"inbox: check-staged could not judge — {exc}", file=sys.stderr)
        return 2
    if not found:
        return 0
    print("\n".join(unfit_report(found, cfg)), file=sys.stderr)
    return 1


# ─────────────────────────────── command line ───────────────────────────────

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=str(CODE_ROOT), help="repository root (default: the one this file lies in)")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("intake", help="take in every file in inbox/ that has no intake on this station yet")
    p.add_argument("--background", action="store_true", help="start the intake in a detached process and return")
    p.add_argument("--hook", action="store_true",
                   help="the SessionStart hook: read its payload from stdin for the session id, start in the background, never fail")
    p.add_argument("--session", help="the session whose stream to write to (default: the session this runs in)")
    p.add_argument("--file", help="take in this one file, already in inbox/ (a transport adapter)")
    p.add_argument("--source", choices=["plik", "wklejka", "komunikator", "wskazany"], help="with --file: how it came")
    p.add_argument("--channel", help="with --file: the channel it came by")
    p.add_argument("--sender", help="with --file: who sent it — a person of the people registry")
    p.add_argument("--log", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_intake)

    p = sub.add_parser("signal", help="JSON for the heartbeat: files waiting in this station's inbox")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_signal)

    p = sub.add_parser("list", help="the files waiting here with their intakes, and those waiting elsewhere")
    p.add_argument("--json", action="store_true")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("settle", help="the original leaves the inbox after a person's accept")
    p.add_argument("file", help="the file, relative to inbox/")
    p.add_argument("--kind", required=True, help="the kind of material, an id of the kind list")
    p.add_argument("--to", help="a free path in the repository — required when the original is kept there")
    p.add_argument("--original", help="kind duplicate: the file kept in the repository this one repeats, when it came "
                   "by another way than this inbox — checked by content or by the meeting its header names")
    p.add_argument("--entities", nargs="+", required=True, help="the entities that took the material; the first took most")
    p.add_argument("--by", required=True, help="the person who accepted the plan")
    p.add_argument("--dry-run", action="store_true", help="say what would happen; move and write nothing")
    p.add_argument("--json", action="store_true")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_settle)

    p = sub.add_parser("paste", help="pasted text from stdin into inbox/, taken in at once")
    p.add_argument("--by", required=True, help="the person who pasted it — the entry's writer")
    p.add_argument("--source", required=True, help="one line on where the text came from, as the person said it")
    p.add_argument("--sender", help="who sent it, when a person of the people registry did")
    p.add_argument("--slug", help="the file name's slug (default: from the first line)")
    p.add_argument("--meeting", help="`<tool>:<meeting id>` — the meeting a pulled transcript records; a second pull of "
                   "the same meeting is taken in as a duplicate")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_paste)

    p = sub.add_parser("source", help="where an original lies: a repository path or przyjecie:<id>")
    p.add_argument("ref")
    p.add_argument("--json", action="store_true")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_source)

    p = sub.add_parser("track", help="the Git LFS line for one repository path, into the Git LFS block of .gitattributes")
    p.add_argument("path", help="the file, relative to the repository root")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_track)

    p = sub.add_parser("check-staged", help="the pre-commit hook's check: staged files that should go through Git LFS")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_check_staged)

    p = sub.add_parser("migrate", help="the entities' own inbox/ folders into the root inbox")
    p.add_argument("--dry-run", action="store_true", help="print what would happen; change nothing")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_migrate)

    args = ap.parse_args(argv)
    if getattr(args, "root_sub", None):
        args.root = args.root_sub
    if args.command == "intake":
        given = [x for x in ("source", "channel", "sender") if getattr(args, x)]
        if given and not args.file:
            ap.error(f"--{given[0]} goes with --file")
        if args.file and (args.background or args.hook):
            ap.error("--file runs in the foreground")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
