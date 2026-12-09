#!/usr/bin/env python3
"""
Change a rule: edit its four regulating fields, or withdraw it with its successors — the only two ways a rule changes —
or refuse a proposal the person did not accept.

A rule is never deleted and no new rule is appended
beside an old one it changes. A change that does not change what the agent does is an **edit**; one that does — or
splits the rule, merges two, or ends it — is a **withdrawal** (README.md next to this file, "Changing a rule").

    tools/py tools/rules/change.py edit --home <home> --id <rule id> --set <field>=<text> [--set …]
                                        [--root ROOT] [--dry-run]
    tools/py tools/rules/change.py withdraw --home <home> --id <rule id> [--id <rule id> …]
                                        (--successors <file> | --reason "<one sentence>")
                                        [--state proposed|accepted] [--on YYYY-MM-DD] [--root ROOT] [--dry-run]
    tools/py tools/rules/change.py refuse --home <home> --id <rule id> [--root ROOT] [--dry-run]

`edit` changes only `content`, `scope`, `anti_scope` and `exception_path` of a rule that is `proposed` or `accepted`;
its id, counter, state and home stay. Any other field is refused with the tool that owns it: the counter and the
source are counter.py's, the state moves by `withdraw` (or by the person's acceptance or refusal), `on_top` is
raised by hand, and an id or a home never changes — a rule under another id is a successor.

`withdraw` moves one or more `accepted` rules to `withdrawn`, with `withdrawn_on` (today, or `--on`) and
`replaced_by`, and writes the successors as new records with `replaces` right after the last of them. The successors
come from a YAML (or JSON) file — a list of mappings with `id`, `content`, `scope`, `anti_scope`, `exception_path`
and, optionally, `source_signal` and `on_top`. Each successor inherits the counter: the sum of the counters of the
rules it replaces — one rule split in two gives each the whole counter, two rules merged into one give it their sum.
It inherits `source_signal` from a single predecessor unless the file gives one (a merge needs one in the file), and
`on_top: true` when a predecessor was raised by hand, unless the file says `on_top: false`. A successor enters as
`proposed` unless `--state accepted` says the person accepted its text in the chat. With `--reason` instead of a
file the rule ends with nothing in its place: `replaced_by: []` and that sentence in `withdrawn_reason`. There is no
move that deletes a record.

`refuse` moves a `proposed` rule to `refused` — the person did not accept it. A refused or withdrawn record binds no
more, so both moves take it out of the store into the archive beside it (`rules.archive.yaml`, or
`<name>.archive.yaml` beside a store named otherwise — README.md next to this file, "The archive") in the same
write: its own lines, with the new state and, for a withdrawal, its fields, appended at the end of the archive's
`rules`; the successors stand in the store where the last withdrawn rule stood. An archive the home does not have yet
is created with its header. A record already in the archive is never changed — `edit`, `withdraw` and `refuse` refuse
it — and a successor's id is checked against both files. The archive is written first, then the store, so a record
is never in neither; a store that cannot be written puts the archive back.

The store and its archive are edited as text, as counter.py does: comments, folded scalars and the order of the file
stay; a value written here is one line of a folded scalar (`>-`), its white space collapsed to single spaces. Each
header's `last_updated` becomes today's date when today is later. The result is parsed again and compared with the
files before it — every other record and header field equal, the changed records changed only as asked, the moved
ones at the archive's end — and checked as one home (tools/rules/store.py: fields, states, the links between
`replaced_by` and `replaces` across the store and its archive, an id in one of them only); anything else is refused
with the reason and nothing is written.

What it does not do: judge whether a change is an edit or a withdrawal (README.md gives the test; the caller decides),
judge whether the successors cover the whole former scope (the person does), show the change to the person, or
commit. A change of an accepted rule is a doctrine change: show it with the covering role named (README.md,
"Approving a doctrine change").

Exit code: 0 changed (or, with --dry-run, would be), 1 refused — nothing written, 2 no such store or home.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent

STATE_LINE = re.compile(r"^(?P<indent>[ ]*)state:[ ]*(?P<q>[\"']?)(?P<state>[a-z]+)(?P=q)[ ]*(?P<rest>(?:#.*)?)$")
KEY_LINE = r"^(?P<indent>[ ]*){key}:(?P<value>.*)$"

# What `edit` refuses, and where that change belongs instead.
NOT_EDITED = {
    "id": "an id never changes — a rule under another id is a successor (`withdraw`)",
    "home": "a home never changes — a rule for another home is a successor there",
    "counter": "the counter is raised by tools/rules/counter.py, one repeat at a time",
    "state": "the state moves by `withdraw` (accepted → withdrawn) or by the person's acceptance or refusal",
    "source_signal": "the source is kept by tools/rules/counter.py — the first occurrence and the latest",
    "on_top": "a rule is raised to the top by hand, as a doctrine change shown to the person",
    "replaces": "`replaces` is written by `withdraw`",
    "withdrawn_on": "the fields of a withdrawn rule are written by `withdraw`",
    "replaced_by": "the fields of a withdrawn rule are written by `withdraw`",
    "withdrawn_reason": "the fields of a withdrawn rule are written by `withdraw`",
}
SUCCESSOR_KEYS = ("id", "content", "scope", "anti_scope", "exception_path", "source_signal", "on_top")


class ChangeError(Exception):
    """The rule cannot be changed as asked — nothing was written."""


def _load(name: str, path: Path):
    """A module of this directory imported by its path under a name of its own, so a caller that loads this file by
    path needs no `tools/rules` on sys.path."""
    key = f"_rules_change_{name}_" + hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:10]
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


def _counter():
    return _load("counter", HERE / "counter.py")


def _store():
    return _counter()._store_module()


# --------------------------------------------------------------------------- text of a store

def _text(value, what: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise ChangeError(f"{what} is empty")
    if _counter().CONTROL.search(text):
        raise ChangeError(f"{what} holds a control character")
    return text


def _folded(key: str, indent: int, text: str) -> list[str]:
    """A key with a one-line folded scalar: what this script writes for every text value."""
    return [" " * indent + f"{key}: >-", " " * (indent + 2) + text]


def _id(rule_id: str) -> str:
    """A rule id as YAML reads it back as the same string: plain (`stara-regula`), or quoted when a plain scalar
    would read as something else — a boolean (`on`), a number (`123`, `0x1f`), a date (`2026-11-18`), null."""
    return rule_id if yaml.safe_load(rule_id) == rule_id else f'"{rule_id}"'


def _ids(rule_ids: list[str]) -> str:
    return f"[{', '.join(_id(r) for r in rule_ids)}]"


def _last_line(lines: list[str], start: int, end: int) -> int:
    """The last non-blank line of a record."""
    return max(i for i in range(start, end) if lines[i].strip())


def _key_at(lines: list[str], start: int, end: int, indent: int, key: str, rule_id: str) -> int:
    rx = re.compile(KEY_LINE.format(key=re.escape(key)))
    hits = [i for i in range(start, end) if (m := rx.match(lines[i])) and len(m.group("indent")) == indent]
    if len(hits) != 1:
        raise ChangeError(f"the record `{rule_id}` has {len(hits)} `{key}` lines where this script expects one")
    return hits[0]


def _split(text: str) -> tuple[list[str], str, bool]:
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.splitlines(), newline, text.endswith(("\n", "\r\n"))


def _join(lines: list[str], newline: str, ends: bool) -> str:
    return newline.join(lines) + (newline if ends else "")


def _touch_updated(lines: list[str], today: date) -> None:
    rx = _counter().UPDATED_LINE
    for i, line in enumerate(lines):
        u = rx.match(line)
        if u:
            if u.group("day") < today.isoformat():
                lines[i] = line.replace(u.group("day"), today.isoformat(), 1)
            return


def _parse(text: str, what: str = "the store") -> tuple[dict, list]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ChangeError(f"{what} does not parse: {' '.join(str(exc).split())}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise ChangeError(f"{what} is not a mapping with a list `rules`")
    return {k: v for k, v in data.items() if k != "rules"}, data["rules"]


def _record(records: list, rule_id: str) -> dict:
    found = [r for r in records if isinstance(r, dict) and r.get("id") == rule_id]
    if not found:
        raise ChangeError(f"the store has no rule `{rule_id}`")
    if len(found) > 1:
        raise ChangeError(f"the rule `{rule_id}` stands {len(found)} times in the store")
    return found[0]


def _same_header(old: dict, new: dict, today: date) -> None:
    for key in set(old) | set(new):
        if key == "last_updated":
            if new.get(key) != old.get(key) and str(new.get(key)) != today.isoformat():
                raise ChangeError("the change would set `last_updated` to another date than today")
        elif old.get(key) != new.get(key):
            raise ChangeError(f"the change would alter the header's `{key}`")


def _valid(old_text: str, new_text: str, path: Path | None, root: Path | None) -> None:
    """Both texts checked as a store lying at `path` (tools/rules/store.py): the change is refused when it adds an
    error the store did not have — a broken link between `replaced_by` and `replaces`, a field of the wrong kind.
    Without a path the file is taken to lie at a root of its own, and a finding about where it lies stands in both."""
    path = Path(path) if path is not None else Path(_store().STORE_NAME)
    root = Path(root) if root is not None else path.parent
    before = set(_store().load_text(path, root, old_text).errors)
    added = [e for e in _store().load_text(path, root, new_text).errors if e not in before]
    if added:
        raise ChangeError(f"the store would not validate after the change: {added[0]}")


# --------------------------------------------------------------------------- edit

def edited_text(text: str, rule_id: str, changes: dict[str, str], *, today: date | None = None,
                path: Path | None = None, root: Path | None = None) -> tuple[str, list[str]]:
    """The store's text with the rule's regulating fields set to `changes`: (text, the fields that changed). Pure —
    reads and writes nothing; the result is checked as a store lying at `path` under `root`. ChangeError when it
    cannot be done exactly."""
    today = today or date.today()
    if not changes:
        raise ChangeError("nothing to edit — give at least one `--set <field>=<text>`")
    regulating = _store().REGULATING_FIELDS
    for field in changes:
        if field in NOT_EDITED:
            raise ChangeError(f"`{field}` is not edited: {NOT_EDITED[field]}")
        if field not in regulating:
            raise ChangeError(f"`{field}` is not a field of a rule an edit changes ({', '.join(regulating)})")
    values = {field: _text(value, f"the new `{field}`") for field, value in changes.items()}
    head, records = _parse(text)
    record = _record(records, rule_id)
    if record.get("state") not in _store().BINDING_STATES:
        raise ChangeError(f"the rule `{rule_id}` is {record.get('state')} — only a proposed or accepted rule is edited")
    changed = [f for f in regulating if f in values and " ".join(str(record.get(f) or "").split()) != values[f]]
    if not changed:
        raise ChangeError(f"the rule `{rule_id}` already reads so — nothing to write")

    lines, newline, ends = _split(text)
    start, end, keys = _counter()._record_span(lines, rule_id)
    spots = sorted(((_key_at(lines, start, end, keys, f, rule_id), f) for f in changed), reverse=True)
    for at, field in spots:
        stop = _counter()._value_end(lines, at, end)
        lines[at:stop] = _folded(field, keys, values[field])
    _touch_updated(lines, today)
    new_text = _join(lines, newline, ends)

    new_head, new_records = _parse(new_text)
    _same_header(head, new_head, today)
    if len(records) != len(new_records):
        raise ChangeError("the edit would change the number of records")
    for old, new in zip(records, new_records):
        if isinstance(old, dict) and old.get("id") == rule_id:
            want = {**old, **{f: values[f] for f in changed}}
            if new != want:
                raise ChangeError(f"the edit would change another field of `{rule_id}`")
        elif old != new:
            raise ChangeError(f"the edit would change the record `{old.get('id') if isinstance(old, dict) else '?'}`")
    _valid(text, new_text, path, root)
    return new_text, changed


# --------------------------------------------------------------------------- withdraw

def _successor_specs(raw) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ChangeError("the successors file must hold a non-empty list of rules")
    specs = []
    for n, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ChangeError(f"successor #{n} is not a mapping")
        unknown = [k for k in item if k not in SUCCESSOR_KEYS]
        if unknown:
            computed = [k for k in unknown if k in ("home", "state", "counter", "replaces")]
            why = (" — the home, state, counter and `replaces` of a successor are set by this script" if computed
                   else "")
            raise ChangeError(f"successor #{n} has keys a successor does not take: {', '.join(map(str, unknown))}{why}")
        for key in ("id", "content", "scope", "anti_scope", "exception_path"):
            if key not in item:
                raise ChangeError(f"successor #{n} has no `{key}`")
        if "on_top" in item and not isinstance(item["on_top"], bool):
            raise ChangeError(f"successor #{n}: `on_top` must be true or false")
        specs.append(item)
    return specs


def _signal_lines(signal: dict, indent: int) -> list[str]:
    out = [" " * indent + "source_signal:", " " * (indent + 2) + f"kind: {signal['kind']}"]
    out += _folded("source", indent + 2, signal["source"])
    if signal.get("last"):
        out += _folded("last", indent + 2, signal["last"])
    return out


def _record_lines(rule: dict, dash: int) -> list[str]:
    keys = dash + 2
    out = [" " * dash + f"- id: {_id(rule['id'])}"]
    for field in _store().TEXT_FIELDS:
        out += _folded(field, keys, rule[field])
    out += _signal_lines(rule["source_signal"], keys)
    out += [" " * keys + f"home: {rule['home']}", " " * keys + f"state: {rule['state']}",
            " " * keys + f"counter: {rule['counter']}"]
    if "on_top" in rule:
        out.append(" " * keys + f"on_top: {'true' if rule['on_top'] else 'false'}")
    out.append(" " * keys + f"replaces: {_ids(rule['replaces'])}")
    return out


def _signal(spec: dict, predecessors: list[dict], n: int) -> dict:
    """The successor's source signal: the file's, or the single predecessor's; white space collapsed."""
    known = _store().SIGNAL_KINDS
    if "source_signal" in spec:
        signal = spec["source_signal"]
        if not isinstance(signal, dict) or set(signal) - {"kind", "source", "last"} or not {"kind", "source"} <= set(signal):
            raise ChangeError(f"successor #{n}: `source_signal` must be a mapping with `kind`, `source` and, "
                              "optionally, `last`")
    elif len(predecessors) == 1 and isinstance(predecessors[0].get("source_signal"), dict):
        signal = predecessors[0]["source_signal"]
    else:
        raise ChangeError(f"successor #{n} replaces {len(predecessors)} rules — give its `source_signal` in the file")
    if signal.get("kind") not in known:
        raise ChangeError(f"successor #{n}: `source_signal.kind` is `{signal.get('kind')}`, allowed: {', '.join(known)}")
    out = {"kind": signal["kind"], "source": _text(signal.get("source"), f"successor #{n}'s source")}
    if signal.get("last"):
        out["last"] = _text(signal["last"], f"successor #{n}'s latest occurrence")
    return out


def withdrawn_text(text: str, rule_ids: list[str], *, successors: list[dict] | None = None, reason: str | None = None,
                   state: str = "proposed", on: date | None = None, today: date | None = None,
                   archive: str | None = None, path: Path | None = None,
                   root: Path | None = None) -> tuple[str, str, list[dict]]:
    """The home's texts with `rule_ids` withdrawn: (the store's text, the archive's text, the successors as written).
    The ended records leave the store for the archive beside it (`archive` — its text, None when the home has none
    yet: it is created), each as it stood plus `state: withdrawn`, `withdrawn_on`, `replaced_by` and the reason; the
    successors stand in the store where the last of them stood. Pure — reads and writes nothing; the result is
    checked as a home whose store lies at `path` under `root`. ChangeError when it cannot be done exactly."""
    today = today or date.today()
    on = on or today
    store = _store()
    if not rule_ids:
        raise ChangeError("name the rule to withdraw (`--id`)")
    if len(set(rule_ids)) != len(rule_ids):
        raise ChangeError("a rule is named twice")
    if (successors is None) == (reason is None):
        raise ChangeError("give either the successors (`--successors`) or the reason nothing replaces the rule "
                          "(`--reason`), not both and not neither")
    if state not in store.BINDING_STATES:
        raise ChangeError(f"a successor enters as proposed or accepted, not {state}")
    if reason is not None:
        reason = _text(reason, "the reason")
        if len(rule_ids) > 1:
            raise ChangeError("a reason without successors ends one rule — withdraw each with its own reason")
    head, records = _parse(text)
    archived = _parse(archive, "the archive")[1] if archive is not None else []
    _not_archived(records, archived, rule_ids)
    predecessors = [_record(records, rid) for rid in rule_ids]
    for rid, rec in zip(rule_ids, predecessors):
        if rec.get("state") != "accepted":
            hint = {"proposed": "a proposal is edited, or refused by the person (`refuse`)",
                    "refused": "it is refused already and never bound",
                    store.WITHDRAWN: "it is withdrawn already"}.get(rec.get("state"), "")
            raise ChangeError(f"the rule `{rid}` is {rec.get('state')}, only an accepted rule is withdrawn"
                              + (f" — {hint}" if hint else ""))
        count = rec.get("counter")
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ChangeError(f"the counter of `{rid}` is not a whole number of at least 1 — fix the record first")
    home = head.get("home")
    taken = {r.get("id") for r in records + archived if isinstance(r, dict)}
    inherited = sum(rec["counter"] for rec in predecessors)
    raised = any(rec.get("on_top") is True for rec in predecessors)
    written: list[dict] = []
    for n, spec in enumerate(_successor_specs(successors) if successors is not None else [], 1):
        sid = spec["id"]
        if not (isinstance(sid, str) and store.ID_RX.match(sid)):
            raise ChangeError(f"successor #{n}: `id` must be kebab-case (a-z, 0-9, single hyphens)")
        if sid in taken:
            raise ChangeError(f"successor #{n}: the id `{sid}` is taken in this home, its store or its archive — an id "
                              "is never reused, a refused or withdrawn rule keeps its own")
        if sid in {w["id"] for w in written}:
            raise ChangeError(f"successor #{n}: the id `{sid}` is given twice")
        rule = {"id": sid, **{f: _text(spec[f], f"successor #{n}'s `{f}`") for f in store.TEXT_FIELDS},
                "source_signal": _signal(spec, predecessors, n), "home": home, "state": state, "counter": inherited}
        on_top = spec.get("on_top", True if raised else None)
        if on_top is not None:
            rule["on_top"] = on_top
        rule["replaces"] = list(rule_ids)
        written.append(rule)
    successor_ids = [w["id"] for w in written]

    def tail(keys: int) -> list[str]:
        out = [" " * keys + f"withdrawn_on: {on.isoformat()}", " " * keys + f"replaced_by: {_ids(successor_ids)}"]
        return out + (_folded("withdrawn_reason", keys, reason) if reason is not None else [])

    def ended(old: dict) -> dict:
        return {**old, "state": store.WITHDRAWN, "withdrawn_on": on, "replaced_by": successor_ids,
                **({"withdrawn_reason": reason} if reason is not None else {})}

    new_text, new_archive = _moved(text, archive, rule_ids, store.WITHDRAWN, tail, ended, written, today=today,
                                   path=path, root=root)
    return new_text, new_archive, written


def refused_text(text: str, rule_id: str, *, today: date | None = None, archive: str | None = None,
                 path: Path | None = None, root: Path | None = None) -> tuple[str, str]:
    """The home's texts with the proposal `rule_id` refused: (the store's text, the archive's text). The record
    leaves the store for the archive beside it (`archive` — its text, None when the home has none yet: it is
    created) as it stood, with `state: refused` — the trace that keeps the same proposal from coming back unopposed.
    Pure — reads and writes nothing; checked as `withdrawn_text` is. ChangeError when it cannot be done exactly."""
    today = today or date.today()
    store = _store()
    _, records = _parse(text)
    archived = _parse(archive, "the archive")[1] if archive is not None else []
    _not_archived(records, archived, [rule_id])
    rec = _record(records, rule_id)
    if rec.get("state") != "proposed":
        hint = {"accepted": "an accepted rule stops binding by `withdraw`",
                "refused": "it is refused already",
                store.WITHDRAWN: "it is withdrawn already"}.get(rec.get("state"), "")
        raise ChangeError(f"the rule `{rule_id}` is {rec.get('state')}, only a proposal is refused"
                          + (f" — {hint}" if hint else ""))
    return _moved(text, archive, [rule_id], store.REFUSED, lambda keys: [], lambda old: {**old, "state": store.REFUSED},
                  [], today=today, path=path, root=root)


def _not_archived(records: list, archived: list, rule_ids: list[str]) -> None:
    """A rule the store does not hold and its archive does is ended already — never changed again."""
    held = {r.get("id") for r in records if isinstance(r, dict)}
    for rid in rule_ids:
        old = next((r for r in archived if isinstance(r, dict) and r.get("id") == rid), None)
        if rid not in held and old is not None:
            raise ChangeError(f"the rule `{rid}` lies in the archive, {old.get('state')} — it binds no more, and an "
                              "archived rule is never changed (tools/rules/README.md, \"The archive\")")


RULES_LINE = re.compile(r"^rules:[ ]*(?P<value>[^#]*?)[ ]*(?P<rest>#.*)?$")
TOP_KEY = re.compile(r"^[^\s#-]")
ITEM = re.compile(r"^(?P<indent>[ ]*)- ")

ARCHIVE_HEAD = """schema: {signature}
home: {home}
last_updated: {today}
description: >-
  Reguły domu `{bare}`, które przestały wiązać — wycofane i odrzucone, każda w kształcie z chwili, gdy przestała wiązać. Czyta się je po identyfikatorze (`tools/py tools/rules/view.py --id <id>`), nigdy hakami startu sesji ani widokiem domu (tools/rules/README.md, „The archive”).
rules: []
"""


def _rules_line(lines: list[str], what: str) -> int:
    hits = [i for i, line in enumerate(lines) if RULES_LINE.match(line)]
    if len(hits) != 1:
        raise ChangeError(f"{what} has {len(hits)} top-level `rules:` lines where this script expects one")
    return hits[0]


def _cut(lines: list[str], start: int, last: int, replacement: list[str]) -> None:
    """Lines start..last replaced — by a record's successors, or by nothing, leaving one blank line between the
    neighbours, none right after `rules:` and none at the end of the file."""
    lines[start:last + 1] = replacement
    if replacement:
        return
    if start < len(lines) and not lines[start].strip() and (
            start == 0 or not lines[start - 1].strip() or RULES_LINE.match(lines[start - 1])):
        del lines[start]
    elif start == len(lines) and start > 0 and not lines[start - 1].strip():
        del lines[start - 1]


def _shift(record: list[str], by: int) -> list[str]:
    """A record's lines moved `by` columns right (left when negative) — it keeps its own shape."""
    if by >= 0:
        return [(" " * by + line) if line.strip() else line for line in record]
    out = []
    for line in record:
        if line.strip() and len(line) - len(line.lstrip(" ")) < -by:
            raise ChangeError("a record would not fit the archive's indentation")
        out.append(line[-by:] if line.strip() else line)
    return out


def _appended(archive: str | None, home, records: list[list[str]], dash: int, today: date) -> str:
    """The archive's text with the moved records at the end of its `rules`; a new archive when there is none."""
    if archive is None:
        plain = isinstance(home, str) and yaml.safe_load(home) == home
        archive = ARCHIVE_HEAD.format(signature=_store().ARCHIVE_SIGNATURE, today=today.isoformat(), bare=home,
                                      home=home if plain else json.dumps(home, ensure_ascii=False))
    lines, newline, ends = _split(archive)
    at = _rules_line(lines, "the archive")
    m = RULES_LINE.match(lines[at])
    if m.group("value") == "[]":
        lines[at] = "rules:" + (f" {m.group('rest')}" if m.group("rest") else "")
    elif m.group("value"):
        raise ChangeError("the archive's `rules` is written on one line (a flow sequence) — write it as a block "
                          "sequence, one record under another, then run this again")
    end = next((i for i in range(at + 1, len(lines)) if TOP_KEY.match(lines[i])), len(lines))
    body = [i for i in range(at + 1, end) if lines[i].strip()]
    items = [len(mm.group("indent")) for i in body if (mm := ITEM.match(lines[i]))]
    into = items[0] if items else dash
    block: list[str] = []
    for record in records:
        block += ([""] if body or block else []) + _shift(record, into - dash)
    insert = body[-1] + 1 if body else at + 1
    lines[insert:insert] = block
    _touch_updated(lines, today)
    return _join(lines, newline, ends)


def _moved(text: str, archive: str | None, rule_ids: list[str], new_state: str, tail, ended, written: list[dict], *,
           today: date, path: Path | None, root: Path | None) -> tuple[str, str]:
    """Move the records `rule_ids` from the store to its archive: each record's own lines, its `state` set to
    `new_state` and `tail(keys)` appended, go to the end of the archive in the store's order; `written`
    (successors) stand in the store where the last of them stood. Both texts are parsed again and compared with
    what they were — the store without the moved records and with the successors, the archive with `ended(old)` of
    each at its end — and checked as one home."""
    head, records = _parse(text)
    archive_head, archived = _parse(archive, "the archive") if archive is not None else (None, [])
    lines, newline, ends = _split(text)
    spans = sorted(((_counter()._record_span(lines, rid), rid) for rid in rule_ids), reverse=True)
    moved: list[list[str]] = []
    dash = 0
    for index, ((start, end, keys), rid) in enumerate(spans):
        last = _last_line(lines, start, end)
        record = lines[start:last + 1]
        states = [i for i, line in enumerate(record)
                  if (m := STATE_LINE.match(line)) and len(m.group("indent")) == keys]
        if len(states) != 1:
            raise ChangeError(f"the record `{rid}` has {len(states)} `state` lines where this script expects one")
        m = STATE_LINE.match(record[states[0]])
        record[states[0]] = f"{m.group('indent')}state: {new_state}" + (f" {m.group('rest')}" if m.group("rest") else "")
        moved.insert(0, record + tail(keys))         # spans run from the end: the store's order is kept
        dash = keys - 2
        successors: list[str] = []
        if index == 0:   # the last of them in the file: the successors stand where it stood
            for n, rule in enumerate(written):
                successors += ([""] if n else []) + _record_lines(rule, keys - 2)
        _cut(lines, start, last, successors)
    try:
        emptied = yaml.safe_load(_join(lines, newline, ends))
    except yaml.YAMLError as exc:
        raise ChangeError(f"the store would not parse after the move: {' '.join(str(exc).split())}") from exc
    if isinstance(emptied, dict) and emptied.get("rules") is None:   # its last record left: an empty list
        at = _rules_line(lines, "the store")
        rest = RULES_LINE.match(lines[at]).group("rest")
        lines[at] = "rules: []" + (f" {rest}" if rest else "")
        while at + 1 < len(lines) and not lines[at + 1].strip():
            del lines[at + 1]
    _touch_updated(lines, today)
    new_text = _join(lines, newline, ends)
    new_archive = _appended(archive, head.get("home"), moved, dash, today)

    new_head, new_records = _parse(new_text)
    _same_header(head, new_head, today)
    after = max(i for i, r in enumerate(records) if isinstance(r, dict) and r.get("id") in rule_ids)
    expected = []
    for i, old in enumerate(records):
        if not (isinstance(old, dict) and old.get("id") in rule_ids):
            expected.append(old)
        if i == after:
            expected += written
    if new_records != expected:
        wrong = next((e.get("id") if isinstance(e, dict) else "?" for e, n in zip(expected, new_records) if e != n),
                     "?")
        raise ChangeError(f"the store would not read as asked at the record `{wrong}`")
    new_archive_head, new_archived = _parse(new_archive, "the archive")
    if archive_head is not None:
        _same_header(archive_head, new_archive_head, today)
    elif new_archive_head.get("home") != head.get("home"):
        raise ChangeError("the new archive would not name the home of its store")
    gone = [ended(old) for old in records if isinstance(old, dict) and old.get("id") in rule_ids]
    if new_archived != archived + gone:
        raise ChangeError("the archive would not read as the records it was given, at its end")
    _valid_home(text, archive, new_text, new_archive, path, root)
    return new_text, new_archive


def _valid_home(old_text: str, old_archive: str | None, new_text: str, new_archive: str, path: Path | None,
                root: Path | None) -> None:
    """The store and its archive checked as one home, before and after (tools/rules/store.py, `check_archive`): the
    change is refused when it adds an error the home did not have — a link between the two files that does not hold,
    an id in both, a binding rule in the archive."""
    st = _store()
    path = Path(path) if path is not None else Path(st.STORE_NAME)
    root = Path(root) if root is not None else path.parent

    def errors(text: str, archive: str) -> list[str]:
        home = st.load_text(path, root, text)
        beside = st.check_archive(home, archive)
        return home.errors + (beside.errors if beside is not None else [])

    before = set(errors(old_text, old_archive if old_archive is not None else ""))
    added = [e for e in errors(new_text, new_archive) if e not in before]
    if added:
        raise ChangeError(f"the store and its archive would not validate after the change: {added[0]}")


# --------------------------------------------------------------------------- the command

def _write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.change.tmp")
    tmp.write_bytes(text.encode("utf-8"))
    os.replace(tmp, path)


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except OSError as exc:
        raise ChangeError(f"cannot read {path}: {exc}") from exc


def _archive_of(path: Path) -> tuple[Path, str | None]:
    """The archive beside the store at `path` and its text — None when the home has none yet."""
    beside = _store().archive_path(path)
    return beside, (_read(beside) if beside.is_file() else None)


def _write_home(path: Path, text: str, beside: Path, archive: str, archive_before: str | None) -> None:
    """The archive first, then the store: a record is never in neither file. A store that cannot be written puts
    the archive back as it was."""
    try:
        _write(beside, archive)
    except OSError as exc:
        raise ChangeError(f"cannot write {beside}: {exc}") from exc
    try:
        _write(path, text)
    except OSError as exc:
        if archive_before is None:
            beside.unlink(missing_ok=True)
        else:
            _write(beside, archive_before)
        raise ChangeError(f"cannot write {path}: {exc} — the archive is as it was") from exc


def edit(path: Path, rule_id: str, changes: dict[str, str], *, root: Path | None = None, today: date | None = None,
         dry_run: bool = False) -> dict:
    """Edit the rule in the store at `path` — see the module docstring. Returns `path`, `id`, `home`, `state`,
    `fields`. ChangeError when it cannot; the file is then untouched."""
    path = Path(path)
    text = _read(path)
    archive = _archive_of(path)[1]
    if archive is not None:
        _not_archived(_parse(text)[1], _parse(archive, "the archive")[1], [rule_id])
    new_text, changed = edited_text(text, rule_id, changes, today=today, path=path, root=root)
    head, records = _parse(text)
    if not dry_run:
        _write(path, new_text)
    return {"path": path, "id": rule_id, "home": head.get("home"), "state": _record(records, rule_id).get("state"),
            "fields": changed}


def withdraw(path: Path, rule_ids: list[str], *, successors: list[dict] | None = None, reason: str | None = None,
             state: str = "proposed", on: date | None = None, root: Path | None = None, today: date | None = None,
             dry_run: bool = False) -> dict:
    """Withdraw the rules in the store at `path` into the archive beside it — see the module docstring. Returns
    `path`, `archive` (its path), `created` (True when the archive is new), `ids`, `home`, `successors` (as
    written). ChangeError when it cannot; the files are then untouched."""
    path = Path(path)
    text = _read(path)
    beside, archive = _archive_of(path)
    new_text, new_archive, written = withdrawn_text(text, rule_ids, successors=successors, reason=reason, state=state,
                                                    on=on, today=today, archive=archive, path=path, root=root)
    if not dry_run:
        _write_home(path, new_text, beside, new_archive, archive)
    return {"path": path, "archive": beside, "created": archive is None, "ids": list(rule_ids),
            "home": _parse(text)[0].get("home"), "successors": written}


def refuse(path: Path, rule_id: str, *, root: Path | None = None, today: date | None = None,
           dry_run: bool = False) -> dict:
    """Refuse the proposal in the store at `path` into the archive beside it — see the module docstring. Returns
    `path`, `archive`, `created`, `id`, `home`, `replaces` (the withdrawn rules it was to succeed). ChangeError when
    it cannot; the files are then untouched."""
    path = Path(path)
    text = _read(path)
    beside, archive = _archive_of(path)
    new_text, new_archive = refused_text(text, rule_id, today=today, archive=archive, path=path, root=root)
    head, records = _parse(text)
    if not dry_run:
        _write_home(path, new_text, beside, new_archive, archive)
    return {"path": path, "archive": beside, "created": archive is None, "id": rule_id, "home": head.get("home"),
            "replaces": list(_record(records, rule_id).get("replaces") or [])}


def _sets(values: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in values:
        field, sep, value = item.partition("=")
        field = field.strip()
        if not sep or not field:
            raise ChangeError(f"`--set {item}` is not `<field>=<text>`")
        if field in out:
            raise ChangeError(f"`{field}` is set twice")
        out[field] = value
    return out


def _successors_file(path: Path) -> list:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ChangeError(f"the successors file cannot be read: {' '.join(str(exc).split())}") from exc


def _rel(path: Path, root: Path) -> str:
    path = Path(path).resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Edit a rule's four regulating fields, withdraw it with its "
                                                 "successors, or refuse a proposal.")
    sub = parser.add_subparsers(dest="move", required=True)
    for name in ("edit", "withdraw", "refuse"):
        p = sub.add_parser(name)
        p.add_argument("--home", required=True, help="the home of the rule's store (`foundation`, `company`, …)")
        p.add_argument("--root", type=Path, default=None, help="repository root")
        p.add_argument("--dry-run", action="store_true", help="say what would change, write nothing")
    e = sub.choices["edit"]
    e.add_argument("--id", required=True, dest="rule_id", help="the rule's id")
    e.add_argument("--set", action="append", default=[], dest="sets", metavar="FIELD=TEXT",
                   help="content, scope, anti_scope or exception_path and its new text (repeatable)")
    w = sub.choices["withdraw"]
    w.add_argument("--id", required=True, action="append", dest="rule_ids",
                   help="the rule to withdraw (repeat it to merge several rules into the successors)")
    gone = w.add_mutually_exclusive_group(required=True)
    gone.add_argument("--successors", type=Path, help="a YAML or JSON file with the list of successor rules")
    gone.add_argument("--reason", help="one sentence why the rule ends with nothing in its place")
    w.add_argument("--state", choices=("proposed", "accepted"), default="proposed",
                   help="the successors' state: accepted only when the person accepted their text (default proposed)")
    w.add_argument("--on", type=date.fromisoformat, default=None, help="the day the rule stopped binding (default today)")
    r = sub.choices["refuse"]
    r.add_argument("--id", required=True, dest="rule_id", help="the proposal the person refused")
    args = parser.parse_args(argv)
    root = (args.root or _store().default_root()).resolve()
    try:
        path = _counter().store_of(root, args.home)
        rel = _rel(path, root)
        note = " (dry run, nothing written)" if args.dry_run else ""
        if args.move == "edit":
            done = edit(path, args.rule_id, _sets(args.sets), root=root, dry_run=args.dry_run)
            print(f"{args.home}/{args.rule_id}: edited {', '.join(done['fields'])} · {rel}{note}")
            if done["state"] == "accepted":
                print("An accepted rule's text changed — a doctrine change: show it to the person with the covering "
                      "role named (tools/rules/README.md, \"Approving a doctrine change\").")
        elif args.move == "withdraw":
            successors = _successors_file(args.successors) if args.successors else None
            done = withdraw(path, args.rule_ids, successors=successors, reason=args.reason, state=args.state,
                            on=args.on, root=root, dry_run=args.dry_run)
            names = ", ".join(f"`{r}`" for r in args.rule_ids)
            after = (", ".join(f"`{s['id']}` ({s['state']}, counter {s['counter']})" for s in done["successors"])
                     or "nothing — the reason is in `withdrawn_reason`")
            print(f"{args.home}: withdrawn {names} → {after} · {rel}{note}")
            print(f"The withdrawn records go to the archive {_rel(done['archive'], root)}"
                  + (", new beside the store" if done["created"] else "") + f"{note}.")
            print("A withdrawal is a doctrine change: show it to the person with the covering role named, and let them "
                  "judge whether the successors cover the whole former scope (tools/rules/README.md, \"Changing a "
                  "rule\").")
        else:
            done = refuse(path, args.rule_id, root=root, dry_run=args.dry_run)
            print(f"{args.home}/{args.rule_id}: refused → the archive {_rel(done['archive'], root)}"
                  + (", new beside the store" if done["created"] else "") + f" · {rel}{note}")
            if done["replaces"]:
                names = ", ".join(f"`{r}`" for r in done["replaces"])
                print(f"It was to succeed {names}, which stays withdrawn: nothing binds in its place now — the person "
                      "decides whether another successor is needed (tools/rules/README.md, \"Changing a rule\").")
    except (LookupError, _store().StoreShapeError) as exc:
        print(f"change: {exc}", file=sys.stderr)
        return 2
    except (ChangeError, _counter().CounterError) as exc:
        print(f"change: {exc} — nothing written", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
