"""Reader of the people registry — the one place a person's identity is resolved.

The registry (`company/people.yaml`) holds one entry per person: the id the task
contract uses, the role, the git identities, the channels and the communication
preferences. Every consumer resolves people through this module, so no channel and no
script keeps its own copy of who people are: a copy drifts the first time a person
changes an address, and nothing says which copy is stale.

`unsettled` ("not established") is a legitimate value for every field except `id`. It
states that a fact is not known yet, which is different from a field somebody forgot:
the reader rejects a missing field and accepts the explicit unknown. `Person.unset`
names the fields that hold it, so a check can list the gaps without guessing them.

Field names are English, like every key of a system file (rule
`nazwy-i-struktura-po-angielsku-tresc-w-dowolnym-jezyku`); the values are whatever language
the people write them in. The names live only in the constants below, so renaming them is a
change to this module and to the YAML file.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import yaml

# The registry is parsed with PyYAML's C loader (libyaml) when the interpreter's PyYAML carries
# it — the same values as `yaml.safe_load`, which always takes the pure-Python parser, at 11-16
# times the speed (measured 15.10.2026) — else with SafeLoader, as on the copy bundled in
# tools/_vendor/, which ships without libyaml. Every tool that resolves a person reads it.
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parent.parent
REGISTRY_REL = Path("company") / "people.yaml"
DEFAULT_REGISTRY = REPO_ROOT / REGISTRY_REL

UNSET = "unsettled"

# The marker before 23.10.2026, when the fourth round of English names renamed it. A registry that still
# holds it is in the old shape: `load` says where and which command moves it, and refuses — read as if it were new, the
# word would pass for a role, an address or a preference (a person "reachable" at `nieustalone`).
LEGACY_UNSET = "nieustalone"
MIGRATION = ("the licensor's migration of the fourth round of names: "
             "migruj_unsettled.py . --write --paths {path}")

KEY_PEOPLE = "people"
KEY_ID = "id"
KEY_ROLE = "role"
KEY_GIT = "git_identities"
KEY_CHANNELS = "channels"
KEY_PREFERENCES = "preferences"
ENTRY_KEYS = (KEY_ID, KEY_ROLE, KEY_GIT, KEY_CHANNELS, KEY_PREFERENCES)
# The name a message shows for the person ("Łukasz" — the id `lukasz` cannot carry it).
# Optional, unlike the fields above: only the notification channel needs it, and it checks
# its own people for it, so an entry that is no person (a vendor's support) need not say.
KEY_NAME = "first_name"
# The departments the person works in — folder names of departments (a folder with the marker file
# under a department root of the task contract). Optional: absent and `unsettled` both mean the
# registry does not establish it, which is not the same as `[]`, a person in no department. Read as
# `Person.departments` by whatever asks which departments' tools a station loads (the template's
# MCP servers tool, `station`); `check.py` refuses a name no department carries.
KEY_DEPARTMENTS = "departments"
# The first day the person no longer works with the company (RRRR-MM-DD). Optional, and absent
# means active — unlike the other fields, there is no `unsettled` here: a departure is either
# written with its day or it has not happened. The entry stays after it, because past commits and
# tasks still have to resolve to somebody. Read as `Person.left`; `holding()` skips the person from
# that day, and `check.py` reports commits authored on or after it (access not revoked).
KEY_LEFT = "left_on"
# The tools the person records and transcribes meetings with — ids of the tools the skill that
# fetches transcripts knows (`wispr-flow`, `clickup-notetaker`, ...), kebab-case. Optional: absent
# and `unsettled` both mean the registry does not establish it, `[]` that the person uses none.
# Read as `Person.meeting_tools` by that skill, which maps an id to a connector; this module does
# not know the ids, so a new tool needs no change here. Onboarding asks the person and writes it.
KEY_MEETING_TOOLS = "meeting_tools"
OPTIONAL_KEYS = (KEY_NAME, KEY_DEPARTMENTS, KEY_LEFT, KEY_MEETING_TOOLS)

KEY_CHANNEL = "channel"
KEY_ADDRESS = "address"
CHANNEL_KEYS = (KEY_CHANNEL, KEY_ADDRESS)

# The id is the same token the task contract uses as an owner, so it has to survive being
# a YAML scalar, a path segment and a command-line argument unchanged.
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class RegistryError(RuntimeError):
    """Raised when the registry cannot be read. Carries the fix in its message."""


@dataclass(frozen=True)
class Channel:
    name: str
    address: str | None  # None when the entry names no address or says `unsettled`


@dataclass(frozen=True)
class Person:
    id: str
    role: str | None
    emails: tuple[str, ...]  # lowercased; empty when `unsettled`
    # In the order written, and the order is the priority: the first channel is the one to
    # write to first and the one the answer comes back by. Empty when `unsettled`.
    channels: tuple[Channel, ...]
    preferences: object | None  # a mapping or a sentence; None when `unsettled`
    unset: tuple[str, ...]  # field names holding `unsettled`, in schema order
    name: str | None = None  # `first_name`; None when absent or `unsettled`
    # `departments`, in the order written; None when absent or `unsettled`, () for no department.
    departments: tuple[str, ...] | None = None
    left: date | None = None  # `left_on` — the first day without the company; None while active
    # `meeting_tools`, in the order written (the first is the one to try first); None when
    # absent or `unsettled`, () for no tool.
    meeting_tools: tuple[str, ...] | None = None

    def active_on(self, day: date | None = None) -> bool:
        """Whether the person still works with the company on `day` (today by default)."""
        return self.left is None or (day or date.today()) < self.left

    def channel(self, name: str) -> Channel | None:
        for channel in self.channels:
            if channel.name == name:
                return channel
        return None


@dataclass(frozen=True)
class Registry:
    path: Path
    people: tuple[Person, ...]

    def ids(self) -> tuple[str, ...]:
        return tuple(p.id for p in self.people)

    def get(self, person_id: str | None) -> Person | None:
        for person in self.people:
            if person.id == person_id:
                return person
        return None

    def person_for_email(self, email: str | None) -> Person | None:
        """The person a git identity belongs to, or None when nobody claims it."""
        needle = normalise_email(email)
        if not needle:
            return None
        for person in self.people:
            if needle in person.emails:
                return person
        return None

    def roles(self) -> tuple[str, ...]:
        """Every role somebody active holds, as written, in registry order."""
        seen: list[str] = []
        for person in self.people:
            if person.role and person.active_on() and person.role not in seen:
                seen.append(person.role)
        return tuple(seen)

    def holding(self, role: str | None) -> tuple[Person, ...]:
        """The people who perform a function — addressing by role.

        The whole role as written wins. Only when nobody holds it whole is the name tried
        against the functions one role joins with `/` ("CTO / Product" answers to "CTO"),
        so a role that exists is never widened by a part of somebody else's. Case and
        spacing do not count; nothing is matched by substring. A person who has left holds
        no role any more, so a message addressed by role never goes to them.
        """
        needle = normalise_role(role)
        if not needle:
            return ()
        active = [p for p in self.people if p.active_on()]
        whole = tuple(p for p in active if normalise_role(p.role) == needle)
        if whole:
            return whole
        return tuple(p for p in active
                     if needle in {normalise_role(part) for part in (p.role or "").split("/")})


def normalise_role(role: str | None) -> str:
    """A role for comparison: case, spacing and the spacing around `/` do not count."""
    return " / ".join(" ".join(part.split()).casefold() for part in (role or "").split("/"))


def shown(path: Path) -> str:
    """A path as a person should read it: relative to the repository when it is inside."""
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def normalise_email(email: str | None) -> str:
    return (email or "").strip().lower()


def _legacy_places(value: object, where: str) -> list[str]:
    """Where in `value` the marker of before 23.10.2026 stands as a whole scalar (a list item and a `channels` address too)."""
    if isinstance(value, str):
        return [where] if value.strip() == LEGACY_UNSET else []
    if isinstance(value, list):
        return [p for i, item in enumerate(value) for p in _legacy_places(item, f"{where}[{i}]")]
    if isinstance(value, dict):
        return [p for key, item in value.items() for p in _legacy_places(item, f"{where}.{key}")]
    return []


def old_shape_problem(raw: object, path: Path) -> str:
    """What says the registry is still in the shape of before 23.10.2026 — the Polish marker in any field of an entry —
    and the command that moves it; "" for a registry in the new shape. Never read as if it were new, never passed over."""
    entries = raw.get(KEY_PEOPLE) if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return ""
    places = [p for i, entry in enumerate(entries)
              for p in _legacy_places(entry, f"{KEY_PEOPLE}[{i}]" + (f" ({entry[KEY_ID]})" if isinstance(entry, dict)
                                                                      and isinstance(entry.get(KEY_ID), str) else ""))]
    if not places:
        return ""
    more = f", and {len(places) - 3} more" if len(places) > 3 else ""
    return (f"old shape — `{LEGACY_UNSET}` (now `{UNSET}`) in {len(places)} place(s): {'; '.join(places[:3])}{more}; "
            f"migrate it: {MIGRATION.format(path=shown(path))}")


def _is_unset(value: object) -> bool:
    return isinstance(value, str) and value.strip() == UNSET


def _text(value: object, where: str) -> str | None:
    if _is_unset(value):
        return None
    if not isinstance(value, str) or not value.strip():
        raise RegistryError(f"{where}: expected text or `{UNSET}`, got {value!r}")
    return value.strip()


def _emails(value: object, where: str) -> tuple[str, ...]:
    if _is_unset(value):
        return ()
    if not isinstance(value, list) or not value:
        raise RegistryError(
            f"{where}: expected a non-empty list of e-mail addresses or `{UNSET}`"
        )
    out: list[str] = []
    for item in value:
        email = normalise_email(item if isinstance(item, str) else "")
        if "@" not in email:
            raise RegistryError(f"{where}: {item!r} is not an e-mail address")
        if email in out:
            raise RegistryError(f"{where}: {email} is listed twice")
        out.append(email)
    return tuple(out)


def _channels(value: object, where: str) -> tuple[Channel, ...]:
    if _is_unset(value):
        return ()
    if not isinstance(value, list) or not value:
        raise RegistryError(f"{where}: expected a non-empty list of channels or `{UNSET}`")
    out: list[Channel] = []
    for i, item in enumerate(value):
        spot = f"{where}[{i}]"
        if not isinstance(item, dict):
            raise RegistryError(f"{spot}: expected a mapping with `{KEY_CHANNEL}`")
        unknown = sorted(set(item) - set(CHANNEL_KEYS))
        if unknown:
            # A token pasted here would pass any looser check. Unknown keys are refused
            # rather than ignored, so a secret cannot ride in under a new field name.
            raise RegistryError(
                f"{spot}: unknown field(s) {', '.join(unknown)} "
                f"(allowed: {', '.join(CHANNEL_KEYS)}; secrets never go here)"
            )
        name = _text(item.get(KEY_CHANNEL), f"{spot}.{KEY_CHANNEL}")
        if name is None:
            raise RegistryError(f"{spot}: a channel needs a name in `{KEY_CHANNEL}`")
        if any(c.name == name for c in out):
            raise RegistryError(f"{spot}: channel `{name}` is listed twice")
        address = item.get(KEY_ADDRESS)
        if address is not None:
            address = _text(str(address) if isinstance(address, int) else address,
                            f"{spot}.{KEY_ADDRESS}")
        out.append(Channel(name=name, address=address))
    return tuple(out)


def _departments(value: object, where: str) -> tuple[str, ...] | None:
    if _is_unset(value):
        return None
    if not isinstance(value, list):
        raise RegistryError(
            f"{where}: expected a list of department folder names (`[]` for none) or `{UNSET}`"
        )
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip() or "/" in item or "\\" in item:
            raise RegistryError(f"{where}: {item!r} is not a department folder name")
        name = item.strip()
        if name in out:
            raise RegistryError(f"{where}: department `{name}` is listed twice")
        out.append(name)
    return tuple(out)


def _meeting_tools(value: object, where: str) -> tuple[str, ...] | None:
    if _is_unset(value):
        return None
    if not isinstance(value, list):
        raise RegistryError(
            f"{where}: expected a list of tool ids (`[]` for none) or `{UNSET}`"
        )
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not ID_PATTERN.match(item.strip()):
            raise RegistryError(
                f"{where}: {item!r} is not a tool id — lowercase letters, digits, `_` and `-`"
            )
        tool = item.strip()
        if tool in out:
            raise RegistryError(f"{where}: tool `{tool}` is listed twice")
        out.append(tool)
    return tuple(out)


def _left(value: object, where: str) -> date:
    # YAML reads an unquoted 2026-10-11 as a date and a quoted one as text; both are a day.
    # A timestamp is refused: a departure is a day, and the check compares days.
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise RegistryError(
        f"{where}: expected the first day without the company as RRRR-MM-DD, got {value!r} — "
        f"leave the field out while the person is active; `{UNSET}` is not allowed here"
    )


def _preferences(value: object, where: str) -> object | None:
    if _is_unset(value):
        return None
    if isinstance(value, dict) and value:
        return value
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise RegistryError(f"{where}: expected a mapping, a sentence or `{UNSET}`")


def _person(entry: object, where: str) -> Person:
    if not isinstance(entry, dict):
        raise RegistryError(f"{where}: expected a mapping with the fields {', '.join(ENTRY_KEYS)}")
    missing = [k for k in ENTRY_KEYS if k not in entry]
    if missing:
        raise RegistryError(
            f"{where}: missing field(s) {', '.join(missing)} — write `{UNSET}` "
            f"for what is not known instead of leaving the field out"
        )
    unknown = sorted(set(entry) - set(ENTRY_KEYS) - set(OPTIONAL_KEYS))
    if unknown:
        raise RegistryError(
            f"{where}: unknown field(s) {', '.join(unknown)} "
            f"(allowed: {', '.join(ENTRY_KEYS + OPTIONAL_KEYS)})"
        )
    raw_id = entry[KEY_ID]
    if not isinstance(raw_id, str) or not ID_PATTERN.match(raw_id) or _is_unset(raw_id):
        raise RegistryError(
            f"{where}.{KEY_ID}: {raw_id!r} is not an id — lowercase letters, digits, "
            f"`_` and `-`, as in the task contract; `{UNSET}` is not allowed here"
        )
    spot = f"{where} ({raw_id})"
    return Person(
        id=raw_id,
        role=_text(entry[KEY_ROLE], f"{spot}.{KEY_ROLE}"),
        emails=_emails(entry[KEY_GIT], f"{spot}.{KEY_GIT}"),
        channels=_channels(entry[KEY_CHANNELS], f"{spot}.{KEY_CHANNELS}"),
        preferences=_preferences(entry[KEY_PREFERENCES], f"{spot}.{KEY_PREFERENCES}"),
        unset=tuple(k for k in ENTRY_KEYS + OPTIONAL_KEYS if k in entry and _is_unset(entry[k])),
        name=_text(entry[KEY_NAME], f"{spot}.{KEY_NAME}") if KEY_NAME in entry else None,
        departments=(_departments(entry[KEY_DEPARTMENTS], f"{spot}.{KEY_DEPARTMENTS}")
                     if KEY_DEPARTMENTS in entry else None),
        left=_left(entry[KEY_LEFT], f"{spot}.{KEY_LEFT}") if KEY_LEFT in entry else None,
        meeting_tools=(_meeting_tools(entry[KEY_MEETING_TOOLS], f"{spot}.{KEY_MEETING_TOOLS}")
                       if KEY_MEETING_TOOLS in entry else None),
    )


def load(path: Path = DEFAULT_REGISTRY) -> Registry:
    """Read and validate the registry. Every failure names the entry and the fix."""
    if not path.exists():
        raise RegistryError(f"people registry does not exist: {path}")
    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=LOADER) or {}
    except yaml.YAMLError as exc:
        raise RegistryError(f"{path}: not valid YAML — {exc}") from exc
    if not isinstance(raw, dict) or KEY_PEOPLE not in raw:
        raise RegistryError(f"{path}: expected a top-level `{KEY_PEOPLE}:` list")
    entries = raw[KEY_PEOPLE] or []
    if not isinstance(entries, list):
        raise RegistryError(f"{path}: `{KEY_PEOPLE}` must be a list of entries")
    old = old_shape_problem(raw, path)
    if old:
        raise RegistryError(f"{shown(path)}: {old}")

    people: list[Person] = []
    owner_of: dict[str, str] = {}
    for i, entry in enumerate(entries):
        person = _person(entry, f"{path.name}: {KEY_PEOPLE}[{i}]")
        if any(p.id == person.id for p in people):
            raise RegistryError(f"{path.name}: id `{person.id}` has two entries — one person, one entry")
        for email in person.emails:
            # One identity resolving to two people would make every attribution a coin
            # toss, and the loser would never hear about changes made in their name.
            if email in owner_of:
                raise RegistryError(
                    f"{path.name}: {email} belongs to both `{owner_of[email]}` and `{person.id}`"
                )
            owner_of[email] = person.id
        people.append(person)
    return Registry(path=path, people=tuple(people))


def readable_output() -> None:
    """Make what a script prints survive a console that is not UTF-8.

    Names in the registry carry Polish letters, and a Windows console or a redirected
    stream with a legacy code page raises on them instead of printing. A lost character
    is strictly better than a lost run.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


NOT_ESTABLISHED = "not established"


def describe(value: object | None) -> str:
    """One-line rendering of an optional value for people to read."""
    if value is None:
        return NOT_ESTABLISHED
    if isinstance(value, dict):
        return "; ".join(f"{k}: {v}" for k, v in value.items())
    return str(value)
