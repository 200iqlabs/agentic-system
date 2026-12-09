#!/usr/bin/env python3
"""Who uses this station — the per-station half of the people registry.

    tools/py tools/people/identity.py                  # read the station identity, join it with the registry
    tools/py tools/people/identity.py --json
    tools/py tools/people/identity.py --init bob   # write the station identity file
    tools/py tools/people/identity.py --init           # ask; suggests the person behind git user.email
    tools/py tools/people/identity.py --station macbook-bob   # name this machine, once

The registry is shared through git, so it cannot say who is sitting at *this* machine:
a line written there would overwrite the other stations or change the agent's behaviour
for them. The answer lives in a local file ignored by git and loaded into the agent's
context by the harness itself — `CLAUDE.local.md` at the root of the main working tree.
It carries one line of data, `person: <id>`, plus a comment naming where the id resolves.
Everything else about the person stays in the registry; a copy here would drift.

A second line, `station: <name>`, names the machine itself — a fixed name given once, not
the host name, which on macOS changes with the network. What holds on one machine and not
on another reads it: a skill's lesson for one station reaches a run only where the station
carries that name. A station with no name is not a gap — it sees every lesson for everyone
and for its person, and the bank says how to name it when a lesson for a station exists.

The file may hold the user's own notes too. The script manages only its `person:` and
`station:` lines and the comment above them, and never rewrites anything else. Worktrees: nested ones
(`.claude/worktrees/...`) see the main tree's file through the harness's upward walk; the
script looks in the current working tree first and in the main one second, so sibling
worktrees resolve as well.

The environment can name the person instead: `STATION_PERSON`, read before the file, for a
place that has no station file and cannot keep one — a session in the cloud on a fresh clone.
The output says where the person came from; a person named by the variable is not a gap.

Reading the file — its name, the `person:` line, the worktree order, the variable before it —
lives in the template's `tools/tasks/station_identity.py`, because the template's own daily report and
confirmation command ask the same question and the template cannot import from here. This
script writes the file and joins it with the registry; it does not hold a second reader.

Gaps are reported, not guessed: no identity file, an id with no entry, and this station's
git author address being unset or belonging to somebody else. The address is the one git
would sign the next commit with: `GIT_AUTHOR_EMAIL` when the environment sets it — git reads
it before any config file, and a session in the cloud sets it because its global config names
the agent — otherwise `git config user.email`. Onboarding runs the script with no arguments
and fills what it reports.

Exit codes: 0 — identity set and consistent, or `--init` / `--station` written on a station whose git
address is not set yet (that gap is listed all the same, with the command that sets it — so the address
may come before or after); 1 — any other gap, or `--init` / `--station` refused; 2 — the registry or git
cannot be read.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "tasks"))

import re  # noqa: E402

import people_registry as reg  # noqa: E402
from station_identity import (  # noqa: E402  — the one reader of the station file
    IDENTITY_FILE,
    PERSON_ENV,
    PERSON_LINE,
    STATION_LINE,
    StationError as IdentityError,
    find_identity,
    find_station,
    read_person,
    roots,
    source_of,
)

STATION_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

COMMENT = (
    "<!-- Station identity for the people registry — the id of this station's user in "
    f"{reg.REGISTRY_REL.as_posix()}. Written by tools/people/identity.py; join it with "
    "the registry entry: tools/py tools/people/identity.py -->"
)

GAP_NO_FILE = "no-identity-file"
GAP_UNKNOWN_PERSON = "unknown-person"
GAP_GIT_UNSET = "git-email-not-set"
GAP_GIT_UNREGISTERED = "git-email-unregistered"
GAP_GIT_OTHER = "git-email-other-person"

AUTHOR_EMAIL_ENV = "GIT_AUTHOR_EMAIL"
FROM_ENV = f"${AUTHOR_EMAIL_ENV}"
FROM_CONFIG = "git user.email"


def _git(cwd: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        # The session register calls this from Claude Code hooks, which on Windows may run
        # with no console — without the flag every git call there opens a window.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc.returncode, proc.stdout.strip()


def author_email(cwd: Path) -> tuple[str | None, str]:
    """The address git signs the next commit with, and where it comes from.

    `GIT_AUTHOR_EMAIL` wins over every config file, as it does for git itself; an empty
    variable counts as unset. Reading `git config` alone would report a station whose
    commits carry the right address as one that signs as somebody else.
    """
    from_env = os.environ.get(AUTHOR_EMAIL_ENV, "").strip()
    if from_env:
        return from_env, FROM_ENV
    code, email = _git(cwd, "config", "user.email")
    return (email if code == 0 and email else None), FROM_CONFIG


@dataclass
class Station:
    identity_file: Path | None
    person_id: str | None
    person: reg.Person | None
    git_email: str | None
    git_person: str | None
    gaps: list[tuple[str, str]] = field(default_factory=list)  # (code, what to do)
    name: str | None = None                                    # the `station:` line — not a gap when absent
    git_email_from: str = FROM_CONFIG                          # FROM_ENV when the environment names the address


def inspect(registry: reg.Registry, start: Path) -> Station:
    path, person_id = find_identity(start)
    email, email_from = author_email(start)
    git_email = reg.normalise_email(email) if email else None
    git_owner = registry.person_for_email(git_email)
    station = Station(
        identity_file=path,
        person_id=person_id,
        person=registry.get(person_id),
        git_email=git_email,
        git_person=git_owner.id if git_owner else None,
        name=find_station(start)[1],
        git_email_from=email_from,
    )
    if person_id is None:
        hint = f" (git suggests `{station.git_person}`)" if station.git_person else ""
        station.gaps.append((GAP_NO_FILE, f"no station identity — run identity.py --init <id>{hint}"))
    elif station.person is None:
        station.gaps.append((
            GAP_UNKNOWN_PERSON,
            f"the station names `{person_id}`, which has no entry — add it to "
            f"{reg.shown(registry.path)} or run --init --force with a known id",
        ))
    if git_email is None:
        known = station.person.emails if station.person is not None else ()
        how = (f"`git config user.email {known[0]}` — the address `{person_id}`'s entry names" if known else
               "ask the person for the address they commit with, `git config user.email <address>`, "
               "then add it to their entry")
        station.gaps.append((GAP_GIT_UNSET, f"git user.email is not set on this station — {how}"))
    elif station.git_person is None:
        who = f"`{person_id}`" if person_id else "the right person"
        station.gaps.append((
            GAP_GIT_UNREGISTERED,
            f"{email_from} {git_email} has no entry — add it to `{reg.KEY_GIT}` of {who}",
        ))
    elif person_id and station.git_person != person_id:
        station.gaps.append((
            GAP_GIT_OTHER,
            f"{email_from} {git_email} belongs to `{station.git_person}`, not `{person_id}` — "
            f"commits from this station would be attributed to somebody else",
        ))
    return station


def render(station: Station) -> str:
    lines: list[str] = []
    if station.person_id:
        lines.append(f"Station identity: {station.person_id} (from {source_of(station.identity_file)})")
    else:
        lines.append("Station identity: not set")
    person = station.person
    if person is not None:
        channels = ", ".join(
            c.name if c.address else f"{c.name} (no address)" for c in person.channels
        ) or reg.NOT_ESTABLISHED
        lines += [
            f"Role: {reg.describe(person.role)}",
            f"Git identities: {', '.join(person.emails) or reg.NOT_ESTABLISHED}",
            f"Channels: {channels}",
            f"Preferences: {reg.describe(person.preferences)}",
        ]
    if station.git_email:
        owner = f"`{station.git_person}`" if station.git_person else "no entry"
        lines.append(f"This station's {station.git_email_from}: {station.git_email} -> {owner}")
    lines.append(f"Station name: {station.name}" if station.name else
                 "Station name: not set — a skill's lessons for one station do not reach this one; "
                 "name it once with identity.py --station <name>")
    if station.gaps:
        lines.append("Gaps:")
        lines += [f"  {code}: {text}" for code, text in station.gaps]
    else:
        lines.append("Gaps: none")
    return "\n".join(lines)


def as_json(station: Station) -> str:
    person = station.person
    return json.dumps(
        {
            "identity_file": str(station.identity_file) if station.identity_file else None,
            "person": station.person_id,
            # Where the person came from: the file, or the variable that names it before the file.
            "person_from": (None if station.person_id is None
                            else source_of(station.identity_file)),
            "entry": None if person is None else {
                "role": person.role,
                "emails": list(person.emails),
                "channels": [{"name": c.name, "address": c.address} for c in person.channels],
                "preferences": person.preferences,
                "unset": list(person.unset),
            },
            "git_email": station.git_email,
            # Where the address came from: the variable git reads before any config, or the config.
            "git_email_from": station.git_email_from,
            "git_person": station.git_person,
            "station": station.name,
            "gaps": [{"code": c, "fix": t} for c, t in station.gaps],
        },
        ensure_ascii=False,
        indent=2,
    )


def write_identity(path: Path, person_id: str, force: bool) -> str:
    """Create, append to or update the identity file. Returns what happened."""
    if not path.exists():
        path.write_text(f"{COMMENT}\nperson: {person_id}\n", encoding="utf-8")
        return "created"
    text = path.read_text(encoding="utf-8")
    match = PERSON_LINE.search(text)
    if match is None:
        separator = "" if text.endswith("\n") or not text else "\n"
        path.write_text(f"{text}{separator}\n{COMMENT}\nperson: {person_id}\n", encoding="utf-8")
        return "appended"
    if match.group(1) == person_id:
        return "unchanged"
    if not force:
        raise IdentityError(
            f"{path} already names `{match.group(1)}` — pass --force to replace it with "
            f"`{person_id}`"
        )
    path.write_text(text[: match.start()] + f"person: {person_id}" + text[match.end():],
                    encoding="utf-8")
    return "replaced"


def write_station(path: Path, name: str, force: bool) -> str:
    """Add or update the `station:` line, next to the person's. Returns what happened."""
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    match = STATION_LINE.search(text)
    if match is None:
        person = PERSON_LINE.search(text)
        if person is not None:                    # beside the person's line, not under the user's notes
            end = person.end()
            path.write_text(text[:end] + f"\nstation: {name}" + text[end:], encoding="utf-8")
            return "added"
        separator = "" if text.endswith("\n") or not text else "\n"
        path.write_text(f"{text}{separator}station: {name}\n", encoding="utf-8")
        return "appended" if text else "created"
    if match.group(1) == name:
        return "unchanged"
    if not force:
        raise IdentityError(
            f"{path} already names this station `{match.group(1)}` — a station's name is given once, "
            f"because lessons for this station carry it; pass --force to replace it with `{name}`"
        )
    path.write_text(text[: match.start()] + f"station: {name}" + text[match.end():], encoding="utf-8")
    return "replaced"


def _ignored_target(start: Path) -> Path | None:
    """The main tree's identity file, or None (and a message) when git would not ignore it."""
    _, main_root = roots(start)
    code, _ = _git(main_root, "check-ignore", "-q", IDENTITY_FILE)
    if code != 0:
        # A station identity that git would pick up is one `git add` away from telling
        # every other station who they are. Refuse rather than write it.
        print(f"identity: {IDENTITY_FILE} is not ignored by git in {main_root} — add a line "
              f"`{IDENTITY_FILE}` to .gitignore first", file=sys.stderr)
        return None
    return main_root / IDENTITY_FILE


def name_station(start: Path, name: str, force: bool) -> int:
    if not STATION_NAME.match(name):
        print(f"identity: `{name}` is not a station name — lower-case letters, digits, `-` and `_`, "
              "starting with a letter or a digit", file=sys.stderr)
        return 1
    target = _ignored_target(start)
    if target is None:
        return 1
    try:
        outcome = write_station(target, name, force)
    except IdentityError as exc:
        print(f"identity: {exc}", file=sys.stderr)
        return 1
    print(f"identity: {outcome} {target} -> station: {name}")
    return 0


def init(registry: reg.Registry, start: Path, person_id: str | None, force: bool) -> int:
    target = _ignored_target(start)
    if target is None:
        return 1

    if person_id is None:
        code, email = _git(start, "config", "user.email")
        suggested = registry.person_for_email(email if code == 0 else None)
        suggestion = suggested.id if suggested else None
        known = ", ".join(registry.ids()) or "none"
        if not sys.stdin.isatty():
            hint = f"; git suggests `{suggestion}`" if suggestion else ""
            print(f"identity: pass the id — identity.py --init <id> (known: {known}{hint})",
                  file=sys.stderr)
            return 1
        prompt = f"Person id for this station ({known})"
        answer = input(f"{prompt} [{suggestion}]: " if suggestion else f"{prompt}: ").strip()
        person_id = answer or suggestion

    if not person_id or registry.get(person_id) is None:
        print(f"identity: `{person_id}` has no entry in {reg.shown(registry.path)} "
              f"(known: {', '.join(registry.ids()) or 'none'}) — add the person first",
              file=sys.stderr)
        return 1

    try:
        outcome = write_identity(target, person_id, force)
    except IdentityError as exc:
        print(f"identity: {exc}", file=sys.stderr)
        return 1
    print(f"identity: {outcome} {target} -> person: {person_id}")
    return 0


def main(argv: list[str]) -> int:
    reg.readable_output()
    parser = argparse.ArgumentParser(description="Read or set who uses this station")
    parser.add_argument("--init", nargs="?", const="", metavar="ID",
                        help="write the station identity file (asks when ID is omitted)")
    parser.add_argument("--station", metavar="NAME",
                        help="name this machine in the station file — a fixed name given once, not the host name")
    parser.add_argument("--force", action="store_true",
                        help="with --init or --station: replace a different id or name")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--registry", type=Path, default=reg.DEFAULT_REGISTRY)
    parser.add_argument("--repo", type=Path, default=reg.REPO_ROOT,
                        help="a path inside the working tree (default: the one holding this script)")
    args = parser.parse_args(argv)

    try:
        registry = reg.load(args.registry)
        if args.init is not None:
            code = init(registry, args.repo, args.init or None, args.force)
            if code != 0:
                return code
        if args.station is not None:
            code = name_station(args.repo, args.station, args.force)
            if code != 0:
                return code
        station = inspect(registry, args.repo)
    except (reg.RegistryError, IdentityError) as exc:
        print(f"identity: {exc}", file=sys.stderr)
        return 2

    print(as_json(station) if args.json else render(station))
    # A write that went through is not failed by the git address not being set yet: on a clean station
    # `--init` may come before it, and the gap says how to set it (the trial on a clean station, 23.10.2026).
    # An address set to somebody else's, or to nobody's, still fails it — the identity just written disagrees.
    wrote = args.init is not None or args.station is not None
    left = [code for code, _ in station.gaps if not (wrote and code == GAP_GIT_UNSET)]
    if wrote and len(left) < len(station.gaps) and not args.json:
        print(f"identity: written — `{GAP_GIT_UNSET}` above is the next step, not a failure of the write")
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
