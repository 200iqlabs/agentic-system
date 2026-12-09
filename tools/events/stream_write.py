"""The write of one stream of the events ledger — ids, the stream's file, its lines, the lock.

Everything here uses the standard library alone: no YAML, no contract, no people registry. What
an entry may say is not this module's to judge — append.py checks every entry against the contract
and the whole ledger (ledger.py) and then writes it through here.

What lives here, once:
- the id — `EV-<UTC to the millisecond>Z-<writer>-<4 chars>`, allocated by `new_ids`;
- which stream writes — `--stream`, `$EVENTS_STREAM`, the Claude Code session, or a run of its
  own — and where its file lies (`resolve_stream`, `stream_path`, `stream_header`);
- one entry as one JSON line (`dump_json`) and the locked append (`append_stream`);
- a stream file read back line by line (`read_text`, `parse_stream`).

ledger.py re-exports every public name, so a script that calls `L.new_ids` or `L.append_stream`
keeps working.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

# Time + writer, and a short random suffix: subagents share their parent's
# session and writer, so time and writer alone no longer keep two entries apart. Ids
# written before the suffix stay valid — they are referenced and never rewritten.
ID_RE = re.compile(r"^EV-\d{8}T\d{6}\.\d{3}Z-[a-z][a-z0-9-]{0,35}$")
STREAM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
# The Claude Code session writing — its id names the stream and fills `sesja`.
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"
_SUFFIX_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"


# ─────────────────────────────── time and ids ───────────────────────────────

def now_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _suffix() -> str:
    return "".join(secrets.choice(_SUFFIX_ALPHABET) for _ in range(4))


def new_ids(writer: str, count: int, taken: set[str], now: datetime | None = None,
            rand: Callable[[], str] | None = None) -> list[str]:
    """`count` fresh ids from the current time, one millisecond apart (a batch keeps its
    order when sorted), each with a random suffix, none in `taken`."""
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    rand = rand or _suffix
    out: list[str] = []
    while len(out) < count:
        candidate = ("EV-" + moment.strftime("%Y%m%dT%H%M%S.") + f"{moment.microsecond // 1000:03d}Z-"
                     + writer + "-" + rand())
        if candidate not in taken and candidate not in out:
            out.append(candidate)
            moment += timedelta(milliseconds=1)
    return out


# ─────────────────────────────── streams ───────────────────────────────

def session() -> str | None:
    """The Claude Code session writing, as the harness names it — None when no session writes."""
    return os.environ.get(SESSION_ENV)


def resolve_stream(explicit: str | None = None, script: str = "append") -> str:
    """Which stream is writing: --stream, then $EVENTS_STREAM, then the Claude Code session,
    else a run of its own (script name + time + random), as an automaton with no session."""
    stream = explicit or os.environ.get("EVENTS_STREAM") or session()
    if not stream:
        stream = f"{script}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{_suffix()}"
    if not STREAM_RE.match(stream):
        raise SystemExit(f"events: stream id {stream!r} is not a valid file name (letters, digits, . _ -)")
    return stream


def stream_path(directory: Path, stream: str, now: datetime | None = None) -> Path:
    """The stream's file: where it already lives, else the folder of the month it starts in
    (UTC) — so a session running past midnight on the last day keeps one file."""
    existing = sorted(directory.glob(f"*/*/{stream}.jsonl"))
    if existing:
        return existing[0]
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return directory / moment.strftime("%Y") / moment.strftime("%m") / f"{stream}.jsonl"


def stream_header(stream: str, now: datetime | None = None) -> dict:
    """The first line of a stream file. The runtime fields tell a cloud session — which
    leaves no transcript on any disk — from a local one."""
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    header = {"strumien": stream, "schema_version": 1,
              "start": moment.isoformat(timespec="seconds").replace("+00:00", "Z")}
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        header["entrypoint"] = os.environ["CLAUDE_CODE_ENTRYPOINT"]
    if os.environ.get("CLAUDE_CODE_REMOTE"):
        header["remote"] = os.environ["CLAUDE_CODE_REMOTE"].lower() == "true"
    if os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID"):
        header["remote_session"] = os.environ["CLAUDE_CODE_REMOTE_SESSION_ID"]
    return header


# ─────────────────────────────── reading one stream ───────────────────────────────

def read_text(path: Path) -> str:
    """Read a stream another session may be appending to. On Windows the writer's lock on
    byte 0 refuses readers for the moment of the write, so wait it out briefly."""
    for attempt in range(20):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)
    return ""


def parse_stream(text: str, stem: str) -> tuple[list[tuple[int, dict]], list[tuple[int | None, str]]]:
    """(entries, problems) of one stream file's text: a header naming the stream, then one JSON
    entry per line. Parsed line by line, so one broken line — say, a write cut short — never
    hides the others. Entries are (line number, data); problems (line number or None, message)."""
    entries: list[tuple[int, dict]] = []
    problems: list[tuple[int | None, str]] = []
    lines = text.splitlines()
    header_ok = False
    for no, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append((no, f"not one JSON object on one line: {exc.msg}"))
            continue
        if not isinstance(data, dict):
            problems.append((no, "a line must be a JSON object"))
            continue
        if "strumien" in data and "id" not in data:
            if header_ok or entries:
                problems.append((no, "a stream header anywhere but the first line"))
            elif data.get("strumien") != stem:
                problems.append((no, f"header names stream {data.get('strumien')!r}, the file is {stem!r}"))
            else:
                header_ok = True
            continue
        if not header_ok and not entries:
            problems.append((no, "the first line of a stream file must be its header ({\"strumien\": ...})"))
        entries.append((no, data))
    if not lines:
        problems.append((None, "empty stream file — no header"))
    return entries, problems


# ─────────────────────────────── writing ───────────────────────────────

# The line breaks str.splitlines() knows that json.dumps(ensure_ascii=False) writes raw — it escapes the
# rest itself. Every reader of a stream splits it with splitlines(), so a value holding one of these, written
# raw, cut its line in two and the next append refused the stream.
_RAW_LINE_BREAKS = {"\x85": "\\u0085", "\u2028": "\\u2028", "\u2029": "\\u2029"}


def dump_json(data: dict) -> str:
    """One JSON object on one line; a line break inside a value — a newline or any other character
    str.splitlines() breaks on — is escaped, never written."""
    line = json.dumps(data, ensure_ascii=False, separators=(", ", ": "))
    for char, escape in _RAW_LINE_BREAKS.items():
        line = line.replace(char, escape)  # only ever inside a JSON string, where the escape reads back as the char
    return line


class _Lock:
    """An exclusive advisory lock on a stream file for the duration of an append."""

    def __init__(self, handle):
        self.handle = handle

    def __enter__(self):
        try:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        except ImportError:  # Windows
            import errno
            import msvcrt
            while True:
                self.handle.seek(0)
                try:
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError as error:
                    # LK_LOCK tries ten times a second apart and then gives up (EDEADLOCK, the same number as
                    # EDEADLK here); flock above waits as long as the holder needs, so a busy station waits too
                    # instead of losing the entry.
                    if error.errno != errno.EDEADLK:
                        raise
        return self

    def __exit__(self, *exc):
        try:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        except ImportError:
            import msvcrt
            self.handle.seek(0)
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
        return False


def append_stream(path: Path, header: dict, lines: list[str], ids: list[str]) -> None:
    """Append to one stream file under a lock — the only write path. Subagents share
    their parent's stream, so the lock is what keeps parallel writers from interleaving
    (plain appends from 8 processes lost 23 % of lines on 2026-09-24, a locked write none).
    A new file gets its header first; the ids are re-checked against the file at that
    moment."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8", newline="\n") as fh:
        with _Lock(fh):
            fh.seek(0)
            existing = fh.read()
            clash = [i for i in ids if f'"id": "{i}"' in existing]
            if clash:
                raise RuntimeError(f"id collision with an entry written meanwhile: {clash}")
            chunk = ""
            if not existing:
                chunk += dump_json(header) + "\n"
            elif not existing.endswith("\n"):
                chunk += "\n"
            chunk += "".join(line + "\n" for line in lines)
            fh.write(chunk)
            fh.flush()
            os.fsync(fh.fileno())
