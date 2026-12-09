#!/usr/bin/env python3
"""
Raise the counter of one rule and note where its signal came back — the same rule came back, so it gets no second
record.

README.md next to this file, "Adding a rule", step 2: the same rule already in a store → raise its `counter` and
replace the latest occurrence in its source, do not add a second record. This is that step as a script, for two
callers: the scheduled review of session transcripts, whose candidate a rule of a
store already covers, and the agent in a chat that finds a candidate — of that review or its own — already written
as a rule (the operator's decision of 14.10).

    tools/py tools/rules/counter.py --home <home> --id <rule id> --source "<where, with a date>" [--root ROOT] [--dry-run]

The store is edited as text, never dumped from a parsed tree: a store is written by hand, with comments, folded
scalars and an order its authors chose, and a dump would rewrite all of it. Exactly three things change:

- the record's `counter` goes up by one;
- `source_signal.last` becomes the source, as a one-line double-quoted string — the line (and the lines of its value)
  replaced when the record has one, a new line right after `source` when it has none. `source_signal.source`, the
  first occurrence, stays as it is (the source keeps the first and the last
  occurrence; every other one is in the store's git history). A record written before 18.11.2026 still holds every
  occurrence in `source` until its store is migrated; it gets its `last` the same way;
- the header's `last_updated` becomes today's date, when today is later.

The result is parsed again and compared with the store before it: every header field but `last_updated` and every
other record must be equal, and the record itself must differ only in `counter` (by one) and in `last` (now the
source). Anything else — a record this script cannot find, a counter that is not a whole number, a `source_signal`
written as a flow mapping, a withdrawn rule — is refused with the reason, and nothing is written. A withdrawn rule no
longer binds: the refusal names its successors, whose counter the signal raises instead (README.md, "Changing a
rule"), or says that nothing replaced it.

A rule the store does not hold is looked up in the archive beside it (`rules.archive.yaml`, README.md, "The archive"):
a refused rule there gets its counter raised in the archive, the same three changes in that file — the trace that
keeps a refused idea from coming back as new; a withdrawn one is refused as above, with its successors.

What it does not do: validate the rest of the store (validate.py), choose the rule (the caller does — by `id`),
change the rule's state, or commit. A store is a protected path for roles nobody watches; this script is for a
shell, and its caller commits the store like any other change.

Exit code: 0 raised (or, with --dry-run, would be raised), 1 refused — nothing written, 2 no such store or home.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import sys
from datetime import date
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent

ID_LINE = r"^(?P<indent>[ ]*)- id:[ ]*(?P<q>[\"']?){rid}(?P=q)[ ]*(?:#.*)?$"
COUNTER_LINE = re.compile(r"^(?P<indent>[ ]*)counter:[ ]*(?P<n>\d+)[ ]*(?P<rest>(?:#.*)?)$")
SOURCE_LINE = re.compile(r"^(?P<indent>[ ]*)source:(?P<value>.*)$")
LAST_LINE = re.compile(r"^(?P<indent>[ ]*)last:(?P<value>.*)$")
SIGNAL_LINE = re.compile(r"^(?P<indent>[ ]*)source_signal:[ ]*(?P<value>.*)$")
UPDATED_LINE = re.compile(r"^last_updated:[ ]*(?P<q>[\"']?)(?P<day>\d{4}-\d{2}-\d{2})(?P=q)[ ]*(?:#.*)?$")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class CounterError(Exception):
    """The counter cannot be raised as asked — nothing was written."""


def _store_module():
    """tools/rules/store.py, imported by its path under a name of its own, so a caller that loads this file by
    path needs no `tools/rules` on sys.path."""
    path = HERE / "store.py"
    name = "_rules_counter_store_" + hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:10]
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _record_span(lines: list[str], rule_id: str) -> tuple[int, int, int]:
    """(first line, line after the last, indentation of the record's keys) of the record `- id: <rule_id>`."""
    rx = re.compile(ID_LINE.format(rid=re.escape(rule_id)))
    found = [i for i, line in enumerate(lines) if rx.match(line)]
    if not found:
        raise CounterError(f"no record `- id: {rule_id}` in the store")
    if len(found) > 1:
        raise CounterError(f"the record `{rule_id}` appears {len(found)} times in the store")
    start = found[0]
    dash = len(rx.match(lines[start]).group("indent"))
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if line.strip() and _indent(line) <= dash:
            break
        end += 1
    return start, end, dash + 2


def _one(lines: list[str], start: int, end: int, rx: re.Pattern, keep, what: str, rule_id: str) -> int:
    hits = [i for i in range(start, end) if (m := rx.match(lines[i])) and keep(m)]
    if len(hits) != 1:
        raise CounterError(f"the record `{rule_id}` has {len(hits)} `{what}` lines where this script expects one")
    return hits[0]


def _escape_quoted(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _value_end(lines: list[str], at: int, end: int) -> int:
    """The line after the last line of the value of the key on line `at` — its own line and every following line
    indented deeper than the key, blank lines inside included, blank lines at its end not."""
    key_indent = _indent(lines[at])
    last, i = at, at + 1
    while i < end and (not lines[i].strip() or _indent(lines[i]) > key_indent):
        if lines[i].strip():
            last = i
        i += 1
    return last + 1


def _set_last(lines: list[str], start: int, end: int, keys: int, source: str, rule_id: str) -> list[str]:
    """The lines with `source_signal.last` of the record on lines start..end set to `source`: its value replaced
    when it is there, a new key right after the value of `source_signal.source` when it is not."""
    sig = [i for i in range(start, end) if (m := SIGNAL_LINE.match(lines[i])) and len(m.group("indent")) == keys]
    if len(sig) != 1:
        raise CounterError(f"the record `{rule_id}` has {len(sig)} `source_signal` lines where this script expects one")
    value = SIGNAL_LINE.match(lines[sig[0]]).group("value").strip()
    if value and not value.startswith("#"):
        raise CounterError(f"the `source_signal` of `{rule_id}` is written on one line (a flow mapping) — write it as a "
                           f"block mapping, `kind` and `source` on lines of their own, then run this again")
    inner = _value_end(lines, sig[0], end)
    child = [i for i in range(sig[0] + 1, inner) if lines[i].strip()]
    if not child:
        raise CounterError(f"the `source_signal` of `{rule_id}` is empty")
    child_indent = _indent(lines[child[0]])
    src = [i for i in range(sig[0] + 1, inner)
           if (m := SOURCE_LINE.match(lines[i])) and len(m.group("indent")) == child_indent]
    if len(src) != 1:
        raise CounterError(f"the `source_signal` of `{rule_id}` has {len(src)} `source` lines where this script "
                           f"expects one")
    line = " " * child_indent + f'last: "{_escape_quoted(source)}"'
    old = [i for i in range(sig[0] + 1, inner)
           if (m := LAST_LINE.match(lines[i])) and len(m.group("indent")) == child_indent]
    if len(old) > 1:
        raise CounterError(f"the `source_signal` of `{rule_id}` has {len(old)} `last` lines")
    if old:
        return lines[:old[0]] + [line] + lines[_value_end(lines, old[0], inner):]
    after = _value_end(lines, src[0], inner)
    return lines[:after] + [line] + lines[after:]


def _rules_by_id(data) -> tuple[dict, list]:
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise CounterError("the store is not a mapping with a list `rules`")
    return {k: v for k, v in data.items() if k != "rules"}, data["rules"]


def _flat(text) -> str:
    return " ".join(str(text).split())


def _check(old_text: str, new_text: str, rule_id: str, source: str, today: date) -> None:
    """The edit changed `counter` by one, `last` to the source and `last_updated` — and nothing else."""
    try:
        old_head, old_rules = _rules_by_id(yaml.safe_load(old_text))
        new_head, new_rules = _rules_by_id(yaml.safe_load(new_text))
    except yaml.YAMLError as exc:
        raise CounterError(f"the store would not parse after the edit: {' '.join(str(exc).split())}") from exc
    for key in set(old_head) | set(new_head):
        if key == "last_updated":
            if new_head.get(key) != old_head.get(key) and str(new_head.get(key)) != today.isoformat():
                raise CounterError("the edit would set `last_updated` to another date than today")
        elif old_head.get(key) != new_head.get(key):
            raise CounterError(f"the edit would change the header's `{key}`")
    if len(old_rules) != len(new_rules):
        raise CounterError("the edit would change the number of records")
    for old, new in zip(old_rules, new_rules):
        if not isinstance(old, dict) or old.get("id") != rule_id:
            if old != new:
                raise CounterError(f"the edit would change the record `{old.get('id') if isinstance(old, dict) else '?'}`")
            continue
        if not isinstance(new, dict):
            raise CounterError(f"the record `{rule_id}` would stop being a mapping")
        if new.get("counter") != old["counter"] + 1:
            raise CounterError(f"the counter of `{rule_id}` would not go up by exactly one")
        old_src, new_src = old.get("source_signal") or {}, new.get("source_signal") or {}
        if new_src.get("last") != source:
            raise CounterError(f"the `last` of `{rule_id}` would not read as the source")
        rest = lambda r: {k: v for k, v in r.items() if k not in ("counter", "source_signal")}  # noqa: E731
        if rest(old) != rest(new) or {k: v for k, v in old_src.items() if k != "last"} != \
                {k: v for k, v in new_src.items() if k != "last"}:
            raise CounterError(f"the edit would change another field of `{rule_id}`")


def raised_text(text: str, rule_id: str, source: str, today: date | None = None) -> tuple[str, int, int]:
    """The store's text with the rule's counter raised and the source as its latest occurrence: (text, counter
    before, after). Pure — reads and writes nothing. CounterError when it cannot be done exactly."""
    today = today or date.today()
    source = " ".join(str(source or "").split())
    if not source:
        raise CounterError("the source is empty — name where the signal came back, with a date")
    if CONTROL.search(source):
        raise CounterError("the source holds a control character")
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CounterError(f"the store does not parse: {' '.join(str(exc).split())}") from exc
    _, records = _rules_by_id(data)
    record = next((r for r in records if isinstance(r, dict) and r.get("id") == rule_id), None)
    if record is None:
        raise CounterError(f"the store has no rule `{rule_id}`")
    if record.get("state") == "withdrawn":
        successors = record.get("replaced_by") if isinstance(record.get("replaced_by"), list) else []
        where = (f"raise its successor instead: {', '.join(f'`{s}`' for s in successors)}" if successors
                 else "nothing replaced it — the signal is a new candidate, not a repeat")
        raise CounterError(f"the rule `{rule_id}` is withdrawn (since {record.get('withdrawn_on')}) and binds no "
                           f"more — {where}")
    count = record.get("counter")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise CounterError(f"the counter of `{rule_id}` is not a whole number of at least 1 — fix the record first")
    if not isinstance(record.get("source_signal"), dict) or "source" not in record["source_signal"]:
        raise CounterError(f"the rule `{rule_id}` has no `source_signal.source` beside which to note the occurrence")

    newline = "\r\n" if "\r\n" in text else "\n"
    ends = text.endswith(("\n", "\r\n"))
    lines = text.splitlines()
    start, end, keys = _record_span(lines, rule_id)
    at = _one(lines, start, end, COUNTER_LINE, lambda m: len(m.group("indent")) == keys, "counter", rule_id)
    m = COUNTER_LINE.match(lines[at])
    rest = f" {m.group('rest')}" if m.group("rest") else ""
    lines[at] = f"{m.group('indent')}counter: {count + 1}{rest}"
    lines = _set_last(lines, start, end, keys, source, rule_id)
    for i, line in enumerate(lines):
        u = UPDATED_LINE.match(line)
        if u and u.group("day") < today.isoformat():
            lines[i] = line.replace(u.group("day"), today.isoformat(), 1)
            break
    new_text = newline.join(lines) + (newline if ends else "")
    _check(text, new_text, rule_id, source, today)
    return new_text, count, count + 1


def _holds(text: str, rule_id: str) -> bool:
    """Whether the store or archive text has a record with this id; a text that does not parse says yes, so the
    edit of it reports why."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return True
    rules = data.get("rules") if isinstance(data, dict) else None
    return not isinstance(rules, list) or any(isinstance(r, dict) and r.get("id") == rule_id for r in rules)


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except OSError as exc:
        raise CounterError(f"cannot read {path}: {exc}") from exc


def raise_counter(path: Path, rule_id: str, source: str, *, today: date | None = None, dry_run: bool = False) -> dict:
    """Raise the counter of `rule_id` in the store at `path` — or, when the store does not hold it, in the archive
    beside it (a refused rule; a withdrawn one is refused with its successors). See the module docstring. Returns
    what changed: `path` (the file edited), `id`, `home`, `before`, `after`, `archived` (True when that file is the
    archive). CounterError when it cannot; the files are then untouched."""
    path = Path(path)
    text = _read(path)
    archived = False
    if not _holds(text, rule_id):
        beside = _store_module().archive_path(path)
        if beside.is_file() and _holds(archive_text := _read(beside), rule_id):
            path, text, archived = beside, archive_text, True
    new_text, before, after = raised_text(text, rule_id, source, today)
    home = (yaml.safe_load(text) or {}).get("home")
    if not dry_run:
        tmp = path.with_name(f".{path.name}.counter.tmp")
        tmp.write_bytes(new_text.encode("utf-8"))
        os.replace(tmp, path)
    return {"path": path, "id": rule_id, "home": home, "before": before, "after": after, "archived": archived}


def store_of(root: Path, home: str) -> Path:
    """The one store whose header names `home`. CounterError when there is none or it does not validate."""
    store = _store_module()
    stores = store.load_all(root)[0]
    found = [s for s in stores if s.home == home]
    if not found:
        store.refuse_old_home(stores)                   # the root store still named `fundament`: say so, with the command
        store.refuse_old_home_name([home], stores)      # `--home fundament` on a migrated store: it is `foundation` now
        raise LookupError(f"no rule store with the home `{home}` — `tools/py tools/rules/validate.py` lists them")
    if len(found) > 1:
        raise LookupError(f"two stores name the home `{home}`: {', '.join(s.rel for s in found)}")
    if found[0].errors:
        raise CounterError(f"the store {found[0].rel} does not validate — fix it first: {found[0].errors[0]}")
    return found[0].path


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Raise a rule's counter and note the latest occurrence of its signal.")
    parser.add_argument("--home", required=True, help="the home of the rule's store (`foundation`, `company`, …)")
    parser.add_argument("--id", required=True, dest="rule_id", help="the rule's id")
    parser.add_argument("--source", required=True, help="where the signal came back, with a date — one line")
    parser.add_argument("--root", type=Path, default=None, help="repository root")
    parser.add_argument("--dry-run", action="store_true", help="say what would change, write nothing")
    args = parser.parse_args(argv)
    root = (args.root or _store_module().default_root()).resolve()
    try:
        path = store_of(root, args.home)
        done = raise_counter(path, args.rule_id, args.source, dry_run=args.dry_run)
    except (LookupError, _store_module().StoreShapeError) as exc:
        print(f"counter: {exc}", file=sys.stderr)
        return 2
    except CounterError as exc:
        print(f"counter: {exc} — nothing written", file=sys.stderr)
        return 1
    path = Path(done["path"])
    rel = path.resolve().relative_to(root).as_posix() if path.resolve().is_relative_to(root) else str(path)
    note = " (dry run, nothing written)" if args.dry_run else ""
    print(f"{args.home}/{args.rule_id}: counter {done['before']} → {done['after']} · {rel}{note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
