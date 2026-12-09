"""Who works at this station — read from a file each station keeps for itself.

    from station_identity import find_identity, resolve_owner

The task contract is shared through git, so it cannot say who is sitting at THIS machine:
its `default_owner` is one person for every station, and a report or a confirmation built
from it on somebody else's station names the wrong person while looking like their own.
The answer lives in `CLAUDE.local.md` at the root of the main working tree — a file git
ignores and Claude Code loads into the agent's context — which carries one line of data,
`person: <id>`, with an id from the contract's `owners`. A second line, `station: <name>`,
names the machine itself — a fixed name given once, never the host name, which on some
systems changes with the network — for what holds on one machine and not on another (the
lessons of a skill's bank that are for one station). The file may hold the person's own
notes as well; only those two lines are read.

This module is the one home of that format. Every tool that asks who is at the station —
the daily report, the confirmation command, and whatever a consuming repository builds on
top — reads it through here, so a change to the file's name or its line cannot leave one
reader behind.

The station's person comes from the environment first: `STATION_PERSON`, when it is set and
not empty, wins over the file. It is the way for a place that has no station file and cannot
keep one — a session in the cloud works on a fresh clone, and without the variable every
report, confirmation and record made there would quietly go to the contract's default owner.
Set on a station, it overrides the file too: somebody set it on purpose.

The order is the same everywhere: an id passed explicitly, then the station's person (the
variable, then the file), then the contract's `default_owner`. A station naming an id the
contract does not know, or its shared owner, is an error that names where the id came from —
the variable or the file — never a quiet fall back to the default, which would hand somebody
another person's report and say nothing.

Worktrees: the current working tree is read first and the main one second, so a linked
worktree resolves the file written in the main tree.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

IDENTITY_FILE = "CLAUDE.local.md"
# The environment variable that names the station's person before the file does.
PERSON_ENV = "STATION_PERSON"
PERSON_LINE = re.compile(r"^person:[ \t]*(\S+)[ \t]*$", re.MULTILINE)
STATION_LINE = re.compile(r"^station:[ \t]*(\S+)[ \t]*$", re.MULTILINE)

SOURCE_EXPLICIT = "explicit"
SOURCE_STATION = "station"
SOURCE_DEFAULT = "default_owner"


class StationError(RuntimeError):
    """The station cannot be read, or names somebody the contract does not know."""


def _git(cwd: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        # Called from Claude Code hooks, which on Windows may run with no console —
        # without the flag every git call there opens a window.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc.returncode, proc.stdout.strip()


def roots(start: Path) -> tuple[Path, Path]:
    """(this working tree's root, the main working tree's root) — one git call, because hooks ask this on every
    prompt."""
    code, out = _git(start, "rev-parse", "--show-toplevel", "--git-common-dir")
    lines = out.splitlines()
    if code != 0 or not lines or not lines[0]:
        raise StationError(f"{start} is not inside a git working tree")
    here = Path(lines[0]).resolve()
    common = lines[1] if len(lines) > 1 else ""
    if not common:
        return here, here
    common_dir = Path(common)
    if not common_dir.is_absolute():
        common_dir = (Path(start) / common_dir).resolve()
    main = common_dir.parent if common_dir.name == ".git" else here
    return here, main


def _read_line(path: Path, pattern: re.Pattern) -> str | None:
    if not path.exists():
        return None
    match = pattern.search(path.read_text(encoding="utf-8"))
    return match.group(1) if match else None


def read_person(path: Path) -> str | None:
    return _read_line(path, PERSON_LINE)


def read_station(path: Path) -> str | None:
    return _read_line(path, STATION_LINE)


def person_from_env() -> str | None:
    """The person `STATION_PERSON` names, or None when it is unset or blank."""
    value = (os.environ.get(PERSON_ENV) or "").strip()
    return value or None


def source_of(path: Path | None) -> str:
    """Where a station's person came from, for a message: the file, or the variable when no file
    named it (`find_identity` returns no path then)."""
    return str(path) if path else f"${PERSON_ENV}"


def _find(start: Path, reader) -> tuple[Path | None, str | None]:
    here, main = roots(Path(start))
    for root in dict.fromkeys([here, main]):
        path = root / IDENTITY_FILE
        value = reader(path)
        if value:
            return path, value
    return None, None


def find_identity(start: Path) -> tuple[Path | None, str | None]:
    """(the identity file that names a person, the person): `STATION_PERSON` first — then no file,
    `(None, person)` — else the file searched in this tree and then the main one."""
    person = person_from_env()
    if person:
        return None, person
    return _find(start, read_person)


def find_station(start: Path) -> tuple[Path | None, str | None]:
    """The identity file that names this station, searched in the same order as the person."""
    return _find(start, read_station)


def person_and_station(start: Path) -> tuple[str | None, str | None]:
    """(the station's person, the station's name) in one pass — the same answers as `find_identity` and
    `find_station`, for a caller that needs both on every prompt."""
    here, main = roots(Path(start))
    person = person_from_env()
    station = None
    for root in dict.fromkeys([here, main]):
        path = root / IDENTITY_FILE
        person = person or read_person(path)
        station = station or read_station(path)
    return person, station


def resolve_owner(explicit: str | None, schema: dict, start: Path) -> tuple[str | None, str]:
    """Whose report, whose confirmation: (owner id or None, where it came from).

    An explicit id is returned as given — its caller validates it, with its own words for
    what went wrong. The station's person is validated here, because only here is it
    known that the id came from a file — or the variable — the caller never named: the
    refusal has to point at it, or the person reads "not one of the owners" about an
    argument they never typed. A directory outside any git working tree has no station to read and falls
    through to the default, like a station with no file.
    """
    if explicit:
        return explicit, SOURCE_EXPLICIT
    try:
        path, person = find_identity(start)
    except StationError:
        path, person = None, None
    if person:
        owners = list(schema.get("owners") or [])
        if owners and person not in owners:
            fix = f"correct {PERSON_ENV}" if path is None else "correct the `person:` line"
            raise StationError(
                f"{source_of(path)} names `{person}`, which is not one of the task contract's owners "
                f"{owners} — {fix}, or add the person to the contract")
        shared = schema.get("shared_owner")
        if shared and person == shared:
            where = f"in {PERSON_ENV}" if path is None else "on the `person:` line"
            raise StationError(
                f"{source_of(path)} names `{person}`, the task contract's shared owner — the id tasks "
                "belonging to everybody carry, not a person; put this station's own id "
                f"{where}")
        return person, SOURCE_STATION
    return schema.get("default_owner") or None, SOURCE_DEFAULT
