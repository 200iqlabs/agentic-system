#!/usr/bin/env python3
"""
Migrate rule stores to the current record shape — once, by a script, one store at a time.

    tools/py tools/rules/migrate_shape.py [--root ROOT] [--home HOME …] [--decisions FILE] [--write]
                                          [--report FILE] [--proposal FILE]

What it does to each store it is given (README.md next to this file, "Migrating a store to the new shape"):

1. **The source keeps the first and the latest occurrence.** A record written before 18.11.2026 holds every
   occurrence of its signal in `source_signal.source`, one appended under another. The occurrences are told apart by
   git: the lines of the `source` block are blamed, the first occurrence is every line up to the last one the oldest
   commit wrote (an in-place fix of the first block stays in it), and each later commit that added lines is one more
   occurrence — a group that begins mid-sentence (a lowercase letter, a bracket, a quote) belongs to the one before.
   `source` keeps the lines of the first occurrence as they stand; `last` gets the latest occurrence, through
   counter.py's own writer. A rule with `counter: 1`, or whose block git sees as one occurrence, is not touched. A
   trailing note that a person accepted the rule ("Przyjęta przez operatora …") is not an occurrence: the one before it
   is the latest. A record that already has `last` keeps it.
2. **The exception path loses the fixed formula that ends it with a new rule.** Only endings from the closed list
   `WHOLE_SENTENCES`, `LAST_CLAUSES` and `JOINED` are removed, editing the tail lines of the value and nothing before them; any other ending that still
   speaks of a new rule is listed for a fix by hand (`change.py edit`).
3. **Dated asides in `scope` and `anti_scope` are listed**, never changed: an edit of a rule's text is the person's.
4. **Refused and withdrawn records move to the archive beside the store** (`rules.archive.yaml`), through change.py's
   own mover, so the store and its archive are checked as one home. Whether a refused record was in fact refused (a
   proposal nobody accepted) or withdrawn (a rule that bound and stopped) is the decisions file's to say — written
   from `--proposal` (git history: was the record ever `accepted`?) and confirmed by a person. Without a decision
   for each of them `--write` refuses the store; a dry run lists them.

Without `--write` nothing is written: the script prints, per store, what it would change. `--report` writes that
list as Markdown; `--proposal` writes the decisions file the history suggests, for a person to confirm. A store
already in the new shape gives no change — the second run of `--write` writes nothing.

Not here: the company part of the migration and the way the new shape reaches clients' repositories (the update of
the tools merges the foundation store and keeps the client's counters and sources — task example-department-1750,
item 5), switching the validator's warning about refused records in a store to an error (item 6). This script is
not a migration of the update's channel (`tools/template-update/migrations/`): it reads git history and a person's
decisions, which a client's update has neither of.

Exit code: 0 done (or nothing to do), 1 a store refused — nothing written for it, 2 usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent


def _load(name: str):
    key = f"_rules_migrate_{name}_" + hashlib.sha256(str(HERE).encode("utf-8")).hexdigest()[:10]
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, HERE / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    return sys.modules[key]


change = _load("change")
counter = change._counter()
store = change._store()


class MigrationError(Exception):
    """A store cannot be migrated safely — nothing is written for it."""


# --------------------------------------------------------------------------- the exception-path formula

# Endings removed whole: the last sentence of the exception path is nothing but the formula.
# The subject "a case this rule (its ladder, its question, its order …) does not know" — the formula's own subject,
# which names no case of its own.
UNKNOWN_CASE = (r"(?:Przypadek|przypadek), którego (?:[^\s,.;]+ ){0,3}nie (?:zna|rozstrzyga|rozstrzygają)"
                r"|(?:Nowy|nowy) przypadek|(?:Przypadek|przypadek) sporny")
WHOLE_SENTENCES = [
    rf"(?:{UNKNOWN_CASE}),? (?:zapisz jako nową regułę|kończy się nową regułą)\.",
]
# Endings where the formula is the last clause after `; ` or `, a ` — the clause goes, the sentence ends before it:
# a bare `zapisz jako nową regułę` (its subject is the clause before, which keeps its own action) or one whose subject
# is a conclusion of the steps before it.
LAST_CLAUSES = [
    r"(?:(?:wniosek|rozstrzygnięcie|ustalenie|spór|nowy przypadek|przypadek sporny) )?zapisz jako nową regułę",
]
# Endings where the formula is joined to an action that stays: `… zgłoś twórcom systemu i zapisz jako nową regułę.`
# keeps `… zgłoś twórcom systemu.` — the case keeps its action, only the order to write a new rule goes.
JOINED = re.compile(r"(?P<keep>(?:^|(?<=[.;] ))[^.;]*?\b(?:zgłoś|pokaż)\b[^.;]*?) i zapisz (?:rozstrzygnięcie )?"
                    r"jako nową regułę\.$")
NEW_RULE = re.compile(r"now\w* reguł", re.IGNORECASE)


def stripped_exception_path(text: str) -> tuple[str, str] | None:
    """(the exception path without the formula, which pattern) — or None when its ending is not one the list knows.
    The input is the parsed value: one line, white space collapsed."""
    flat = " ".join(text.split())
    for rx in WHOLE_SENTENCES:
        m = re.search(rf"(?:^|(?<=[.;!?]) ){rx}$", flat)
        if m:
            kept = flat[:m.start()].rstrip()
            if not kept:
                return None   # the formula is the whole exception path — a person writes another
            return kept, "sentence"
    for rx in LAST_CLAUSES:
        m = re.search(rf"(?P<sep>; |, a ){rx}\.$", flat)
        if m:
            return flat[:m.start()].rstrip() + ".", "clause"
    m = JOINED.search(flat)
    if m and (m.start() == 0 or flat[m.start() - 1] == " "):
        return flat[:m.start()] + m.group("keep") + ".", "joined"
    return None


# --------------------------------------------------------------------------- dated asides

DATE_ASIDE = re.compile(
    r"\(?[^.;()]*?(?:\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}\.\d{1,2}(?:\.\d{4})?\b|\bod \d{1,2} \w+ \d{4}\b|dopisek z \d)"
    r"[^.;()]*\)?")


def dated_asides(text: str) -> list[str]:
    flat = " ".join(str(text).split())
    return [" ".join(m.group(0).split()) for m in DATE_ASIDE.finditer(flat)]


# --------------------------------------------------------------------------- the source's occurrences

PERSON_ACCEPTED = re.compile(r"^(?:Przyjęta|Przyjęte|Accepted) (?:przez|by) ", re.IGNORECASE)
WRAPPED = 100   # a hand-wrapped line is shorter; a line a tool appended is one entry, usually longer
CONTINUES = re.compile(r"^[a-ząćęłńóśźż(\[`„\"'—–,;:)\]]")


@dataclass
class Blamed:
    """One line of a file with the commit that wrote it and the commit's time."""
    commit: str
    time: int


def blame(root: Path, rel: str, text: str) -> list[Blamed] | None:
    """Every line of `text` (the file `rel` as it is now) blamed, whitespace ignored — or None outside git."""
    proc = subprocess.run(["git", "-C", str(root), "blame", "-w", "--line-porcelain", "--contents", "-", "--", rel],
                          input=text.encode("utf-8"), capture_output=True)
    if proc.returncode != 0:
        return None
    out: list[Blamed] = []
    commit, when = "", 0
    for line in proc.stdout.decode("utf-8", "replace").split("\n"):
        if re.match(r"^[0-9a-f]{40} \d+ \d+", line):
            commit = line[:40]
        elif line.startswith("committer-time "):
            when = int(line.split()[1])
        elif line.startswith("\t"):
            out.append(Blamed(commit, when))
    return out


def occurrences(lines: list[str], blamed: list[Blamed]) -> list[list[int]]:
    """The line indexes of each occurrence in a `source` block (blank lines skipped), oldest first."""
    idx = [i for i, line in enumerate(lines) if line.strip()]
    if not idx:
        return []
    zero = "0" * 40
    times = [blamed[i].time if blamed[i].commit != zero else 2 ** 62 for i in idx]
    oldest = min(times)
    cut = max(k for k, t in enumerate(times) if t == oldest)
    groups = [idx[:cut + 1]]
    prev = None
    for k in range(cut + 1, len(idx)):
        i = idx[k]
        # One commit may append two occurrences, each a line of its own (a one-line entry runs long; a wrapped one
        # keeps its lines short): a new sentence after a long line starts the next occurrence.
        same = blamed[i].commit == prev and len(lines[idx[k - 1]].strip()) <= WRAPPED
        if same or CONTINUES.match(lines[i].strip()):
            groups[-1].append(i)
        else:
            groups.append([i])
        prev = blamed[i].commit
    return groups


# --------------------------------------------------------------------------- one store

@dataclass
class Plan:
    rel: str
    home: str
    text: str
    new_text: str
    archive_rel: str
    archive: str | None
    new_archive: str | None
    sources: list[dict] = field(default_factory=list)       # {id, occurrences, counter, last, note}
    formulas: list[dict] = field(default_factory=list)      # {id, how}
    by_hand: list[dict] = field(default_factory=list)       # {id, field, why, text}
    moved: list[dict] = field(default_factory=list)         # {id, state, as}
    waiting: list[dict] = field(default_factory=list)       # refused records with no decision
    problems: list[str] = field(default_factory=list)

    @property
    def changes(self) -> bool:
        return self.new_text != self.text or self.new_archive != self.archive


def _span(lines: list[str], rid: str) -> tuple[int, int, int]:
    try:
        return counter._record_span(lines, rid)
    except counter.CounterError as exc:
        raise MigrationError(str(exc)) from exc


def _key_line(lines: list[str], start: int, end: int, indent: int, key: str) -> int | None:
    rx = re.compile(rf"^(?P<indent>[ ]*){re.escape(key)}:(?P<value>.*)$")
    hits = [i for i in range(start, end) if (m := rx.match(lines[i])) and len(m.group("indent")) == indent]
    return hits[0] if len(hits) == 1 else None


def _block(lines: list[str], at: int, end: int) -> tuple[int, int]:
    """(first line of the value, line after it) of the block scalar whose key is on line `at`."""
    return at + 1, counter._value_end(lines, at, end)


def _shorten_source(lines, rec, rid, blamed, plan) -> list[str]:
    start, end, keys = _span(lines, rid)
    sig = _key_line(lines, start, end, keys, "source_signal")
    if sig is None:
        return lines
    inner = counter._value_end(lines, sig, end)
    child = [i for i in range(sig + 1, inner) if lines[i].strip()]
    if not child:
        return lines
    src = _key_line(lines, sig + 1, inner, counter._indent(lines[child[0]]), "source")
    if src is None:
        return lines
    value = lines[src].split(":", 1)[1].strip()
    if not value.startswith(">") and not value.startswith("|"):
        return lines   # a one-line source is one occurrence
    first, stop = _block(lines, src, inner)
    block = lines[first:stop]
    count = rec.get("counter")
    groups = occurrences(block, blamed[first:stop]) if blamed is not None else [[i for i, x in enumerate(block)
                                                                               if x.strip()]]
    if len(groups) < 2:
        return lines
    texts = [" ".join(" ".join(block[i].split()) for i in g) for g in groups]
    entry = {"id": rid, "occurrences": len(groups), "counter": count, "first": texts[0], "dropped": texts[1:]}
    if count == 1:
        entry["note"] = "counter 1 — left as it stands"
        plan.sources.append(entry)
        return lines
    latest = len(texts) - 1
    while latest > 0 and PERSON_ACCEPTED.match(texts[latest]):
        latest -= 1
    keep_last = "last" in (rec.get("source_signal") or {})
    entry["last"] = None if keep_last else (texts[latest] if latest > 0 else None)
    if keep_last:
        entry["note"] = "`last` already written — kept"
    if len(groups) - 1 != (count or 0) - 1:
        entry["note"] = (entry.get("note", "") + "; " if entry.get("note") else "") + \
            f"{len(groups)} occurrences by git, counter {count} — check the cut"
    plan.sources.append(entry)
    lines = lines[:first] + block[:max(groups[0]) + 1] + lines[stop:]
    if entry["last"]:
        start, end, keys = _span(lines, rid)
        try:
            lines = counter._set_last(lines, start, end, keys, entry["last"], rid)
        except counter.CounterError as exc:
            raise MigrationError(str(exc)) from exc
    return lines


def _strip_formula(lines, rec, rid, plan) -> list[str]:
    value = " ".join(str(rec.get("exception_path") or "").split())
    if not NEW_RULE.search(value):
        return lines
    found = stripped_exception_path(value)
    if found is None:
        plan.by_hand.append({"id": rid, "field": "exception_path", "why": "formula of a new rule the list does not know",
                             "text": value[-220:]})
        return lines
    new_value, how = found
    start, end, keys = _span(lines, rid)
    at = _key_line(lines, start, end, keys, "exception_path")
    if at is None:
        raise MigrationError(f"`{rid}`: no single `exception_path` line")
    head = lines[at].split(":", 1)[1].strip()
    first, stop = _block(lines, at, end) if head.startswith((">", "|")) else (at, at + 1)
    if head.startswith('"') and head.endswith('"') and counter._value_end(lines, at, end) == at + 1:
        # A one-line double-quoted value: written again whole, quoted the same way (JSON escapes are YAML's).
        lines = lines[:at] + [lines[at][:lines[at].index(":") + 1] + " " + json.dumps(new_value, ensure_ascii=False)] \
            + lines[at + 1:]
        first = stop = None
    elif not head.startswith(">"):
        plan.by_hand.append({"id": rid, "field": "exception_path", "why": "not a folded block — edit by hand",
                             "text": value[-220:]})
        return lines
    if first is not None:
        lines = _cut_folded(lines, first, stop, value, new_value, how)
    after = yaml.safe_load(change._join(lines, "\n", True))
    got = next(r for r in after["rules"] if isinstance(r, dict) and r.get("id") == rid).get("exception_path")
    if " ".join(str(got).split()) != new_value:
        raise MigrationError(f"`{rid}`: the exception path would not read as the old one without the formula")
    plan.formulas.append({"id": rid, "how": how})
    return lines


def _cut_folded(lines, first, stop, value, new_value, how) -> list[str]:
    """Walk the folded lines: every line that lies wholly within the kept text stays byte for byte, the line where the
    kept text ends is cut there (with a closing dot where a clause went), and every line after it goes."""
    if how == "sentence":
        keep_chars, add_dot = len(new_value), False
    elif how == "clause":
        keep_chars, add_dot = len(new_value) - 1, True
    else:
        m = JOINED.search(value)
        keep_chars, add_dot = m.start("keep") + len(m.group("keep")), True
    out: list[str] = []
    pos = 0
    for i in (i for i in range(first, stop) if lines[i].strip()):
        piece = " ".join(lines[i].split())
        end_pos = pos + len(piece)
        indent = lines[i][:len(lines[i]) - len(lines[i].lstrip(" "))]
        if end_pos < keep_chars or (end_pos == keep_chars and not add_dot):
            out.append(lines[i])
            pos = end_pos + 1
            continue
        tail = piece[:max(keep_chars - pos, 0)].rstrip()
        if add_dot:
            if tail:
                tail = tail.rstrip(";,") + "."
            elif out:
                out[-1] = out[-1].rstrip().rstrip(";,") + "."
        if tail:
            out.append(indent + tail)
        break
    return lines[:first] + out + lines[stop:]


def plan_store(root: Path, path: Path, decisions: dict, today: date, use_git: bool = True) -> Plan:
    rel = store.rel(path, root)
    text = path.read_bytes().decode("utf-8")
    beside = store.archive_path(path)
    archive = beside.read_bytes().decode("utf-8") if beside.is_file() else None
    data = yaml.safe_load(text)
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise MigrationError(f"{rel}: not a store with a list `rules`")
    home = str(data.get("home"))
    plan = Plan(rel, home, text, text, store.rel(beside, root), archive, archive)
    lines, newline, ends = change._split(text)
    blamed = blame(root, rel, "\n".join(lines) + "\n") if use_git else None
    if blamed is not None and len(blamed) != len(lines):
        blamed = None
        plan.problems.append("git blame did not match the file line for line — sources left as they stand")

    records = [r for r in data["rules"] if isinstance(r, dict)]
    # Edits run from the last record up, so the line numbers of the records above stay valid for blame.
    for rec in reversed(records):
        rid = rec.get("id")
        lines = _shorten_source(lines, rec, rid, blamed, plan) if blamed is not None or not use_git else lines
        if rec.get("state") not in store.BINDING_STATES:
            continue   # it goes to the archive as it stands, but for its source: a rule that binds no more is not edited
        lines = _strip_formula(lines, rec, rid, plan)
        for fld in ("scope", "anti_scope"):
            for aside in dated_asides(rec.get(fld) or ""):
                plan.by_hand.append({"id": rid, "field": fld, "why": "dated aside", "text": aside})
    plan.sources.reverse()
    plan.formulas.reverse()
    plan.by_hand.reverse()
    if change._join(lines, newline, ends) != text:
        change._touch_updated(lines, today)
    new_text = change._join(lines, newline, ends)

    # The edited records parse as before, but for the fields the migration owns.
    old_records = {r["id"]: r for r in records}
    for rec in yaml.safe_load(new_text)["rules"]:
        old = old_records.get(rec.get("id"))
        if old is None:
            raise MigrationError(f"{rel}: the record `{rec.get('id')}` appeared")
        a = {k: v for k, v in old.items() if k not in ("source_signal", "exception_path")}
        b = {k: v for k, v in rec.items() if k not in ("source_signal", "exception_path")}
        if a != b or old.get("source_signal", {}).get("kind") != rec.get("source_signal", {}).get("kind"):
            raise MigrationError(f"{rel}: the record `{rec.get('id')}` would change outside its source and exception path")
    if len(yaml.safe_load(new_text)["rules"]) != len(records):
        raise MigrationError(f"{rel}: the number of records would change")

    # The move of the records that bind no more.
    ended = [r for r in yaml.safe_load(new_text)["rules"] if r.get("state") in store.ARCHIVE_STATES]
    for rec in ended:
        rid, state = rec["id"], rec["state"]
        if state == store.WITHDRAWN:
            plan.moved.append({"id": rid, "state": state, "as": state})
            continue
        dec = decisions.get((home, rid))
        if dec is None:
            plan.waiting.append({"id": rid})
        else:
            plan.moved.append({"id": rid, "state": state, "as": dec["as"], "decision": dec})
    new_archive = archive
    if plan.moved and not plan.waiting:
        new_text, new_archive = _move(new_text, archive, plan, path, root, today)
    plan.new_text, plan.new_archive = new_text, new_archive
    return plan


def _move(text: str, archive: str | None, plan: Plan, path: Path, root: Path, today: date) -> tuple[str, str]:
    """Each ended record to the archive, in the store's order, through change.py's mover (one move per state, so
    the record's state and fields come out as decided); successors named in `replaced_by` get `replaces`."""
    groups: dict[str, list[dict]] = {}
    for m in plan.moved:
        groups.setdefault(m["as"], []).append(m)
    for as_state, items in groups.items():
        ids = [m["id"] for m in items]
        fields = {m["id"]: m.get("decision") or {} for m in items}
        if as_state == store.WITHDRAWN and any(m["state"] == store.REFUSED for m in items):
            text = _link_successors(text, items)
            text = _withdraw_fields(text, items)
        try:
            text, archive = change._moved(text, archive, ids, as_state, lambda keys: [],
                                          lambda old: old, [], today=today, path=path, root=root)
        except change.ChangeError as exc:
            raise MigrationError(f"{plan.rel}: {exc}") from exc
    return text, archive


def _withdraw_fields(text: str, items: list[dict]) -> str:
    """A refused record decided as withdrawn gets `state: withdrawn`, `withdrawn_on`, `replaced_by` and, with no
    successor, `withdrawn_reason` — written in the store before the move, so the mover carries it as it stands."""
    lines, newline, ends = change._split(text)
    for m in items:
        if m["state"] != store.REFUSED:
            continue
        d = m["decision"]
        start, end, keys = _span(lines, m["id"])
        st = [i for i in range(start, end) if (x := change.STATE_LINE.match(lines[i])) and len(x.group("indent")) == keys]
        if len(st) != 1:
            raise MigrationError(f"`{m['id']}`: no single `state` line")
        lines[st[0]] = " " * keys + "state: withdrawn"
        last = change._last_line(lines, start, end)
        extra = [" " * keys + f"withdrawn_on: {d['withdrawn_on']}",
                 " " * keys + f"replaced_by: {change._ids(list(d.get('replaced_by') or []))}"]
        if not d.get("replaced_by"):
            extra += change._folded("withdrawn_reason", keys, change._text(d.get("reason"), f"the reason of `{m['id']}`"))
        lines[last + 1:last + 1] = extra
    return change._join(lines, newline, ends)


def _link_successors(text: str, items: list[dict]) -> str:
    """`replaces` written into each successor a decision names — the link the validator checks both ways."""
    lines, newline, ends = change._split(text)
    wanted: dict[str, list[str]] = {}
    for m in items:
        for succ in (m.get("decision") or {}).get("replaced_by") or []:
            wanted.setdefault(succ, []).append(m["id"])
    for succ, preds in wanted.items():
        start, end, keys = _span(lines, succ)
        if _key_line(lines, start, end, keys, "replaces") is not None:
            raise MigrationError(f"`{succ}` already names what it replaces — link it by hand")
        last = change._last_line(lines, start, end)
        lines[last + 1:last + 1] = [" " * keys + f"replaces: {change._ids(preds)}"]
    return change._join(lines, newline, ends)


# --------------------------------------------------------------------------- the history of refused records

STATE_IN = re.compile(r"^\s+(?:state|stan):\s*[\"']?(?P<s>[a-ząćęłńóśźż]+)", re.MULTILINE)
STATE_WORDS = {"propozycja": "proposed", "przyjeta": "accepted", "odrzucona": "refused", "proposed": "proposed",
               "accepted": "accepted", "refused": "refused", "withdrawn": "withdrawn"}
STORE_PATHS = ["rules.yaml", "**/rules.yaml", "**/rules.archive.yaml", "**/dobre-praktyki*.yaml"]
REPLACED_BY = re.compile(r"zastąpion\w* (?:regułą|przez regułę) `(?P<id>[a-z0-9-]+)`")
REFUSAL = re.compile(r"Odrzucon\w* przez operatora[^„\"]*(?P<q>[„\"][^”\"]+[”\"])")


def _record_text(blob: str, rid: str) -> str | None:
    lines = blob.split("\n")
    rx = re.compile(rf"^(?P<indent>[ ]*)- id:[ ]*[\"']?{re.escape(rid)}[\"']?[ ]*(?:#.*)?$")
    for i, line in enumerate(lines):
        m = rx.match(line)
        if m:
            dash = len(m.group("indent"))
            j = i + 1
            while j < len(lines) and (not lines[j].strip() or counter._indent(lines[j]) > dash):
                j += 1
            return "\n".join(lines[i:j])
    return None


def history(root: Path, ids: list[str]) -> dict[str, list[dict]]:
    """For each id, every state its record had in the history of the stores: [{commit, day, subject, path, state}],
    oldest first. A record whose state line cannot be read gives the state `?`."""
    log = subprocess.run(["git", "-C", str(root), "log", "--no-merges", "--format=@%H\t%cI\t%s", "--name-only", "--",
                          *(f":(glob){p}" for p in STORE_PATHS)], capture_output=True)
    if log.returncode != 0:
        raise MigrationError("git log failed: " + log.stderr.decode("utf-8", "replace"))
    pairs, meta, cur = [], {}, None
    for line in log.stdout.decode("utf-8", "replace").split("\n"):
        if line.startswith("@"):
            h, when, subj = line[1:].split("\t", 2)
            cur = h
            meta[h] = (when[:10], subj, when)
        elif line.strip() and cur:
            pairs.append((cur, line.strip()))
    batch = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"],
                           input="".join(f"{h}:{p}\n" for h, p in pairs).encode("utf-8"), capture_output=True)
    data, out, k = batch.stdout, {rid: [] for rid in ids}, 0
    for h, p in pairs:
        nl = data.index(b"\n", k)
        header = data[k:nl].decode()
        k = nl + 1
        if header.endswith("missing"):
            continue
        size = int(header.split()[2])
        blob = data[k:k + size].decode("utf-8", "replace")
        k += size + 1
        for rid in ids:
            if rid not in blob:
                continue
            rec = _record_text(blob, rid)
            if rec is None:
                continue
            m = STATE_IN.search(rec)
            state = STATE_WORDS.get(m.group("s"), "?") if m else "?"
            day, subj, when = meta[h]
            out[rid].append({"commit": h[:10], "day": day, "when": when, "subject": subj, "path": p, "state": state})
    for rid in out:
        out[rid].sort(key=lambda e: e["when"])
    return out


def proposal(root: Path, plans: list[Plan]) -> list[dict]:
    """A decision proposed for every refused record waiting in a store: withdrawn when git shows it `accepted` once,
    refused when it never was, undetermined when a state could not be read."""
    waiting = [(p, w["id"]) for p in plans for w in p.waiting]
    hist = history(root, sorted({rid for _, rid in waiting}))
    out = []
    for plan, rid in waiting:
        rec = next(r for r in yaml.safe_load(plan.text)["rules"] if r.get("id") == rid)
        events = hist.get(rid, [])
        states = [e["state"] for e in events]
        source = " ".join(str((rec.get("source_signal") or {}).get("source") or "").split())
        entry = {"home": plan.home, "id": rid, "evidence": events}
        if "accepted" in states:
            last_acc = max(i for i, s in enumerate(states) if s == "accepted")
            moved = next((e for e in events[last_acc + 1:] if e["state"] == "refused"), None)
            entry["as"] = "withdrawn"
            entry["withdrawn_on"] = moved["day"] if moved else "unsettled"
            entry["moved_in"] = moved
            m = REPLACED_BY.search(source)
            store_ids = {r.get("id") for r in yaml.safe_load(plan.text)["rules"]
                         if r.get("state") in store.BINDING_STATES}
            entry["replaced_by"] = [m.group("id")] if m and m.group("id") in store_ids else []
            q = REFUSAL.search(source)
            entry["reason"] = (f"(proposal) {q.group(0)}" if q else "unsettled") if not entry["replaced_by"] else None
        elif "?" in states or not events:
            entry["as"] = "undetermined"
        else:
            entry["as"] = "refused"
        out.append(entry)
    return out


# --------------------------------------------------------------------------- reports

def read_decisions(path: Path | None) -> dict:
    if path is None:
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    out = {}
    for d in raw:
        if d.get("as") not in ("refused", "withdrawn"):
            raise MigrationError(f"{path}: `{d.get('id')}` — `as` must be refused or withdrawn, not {d.get('as')!r}")
        if d["as"] == "withdrawn":
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(d.get("withdrawn_on"))):
                raise MigrationError(f"{path}: `{d.get('id')}` — withdrawn needs `withdrawn_on` as YYYY-MM-DD")
            if not d.get("replaced_by") and not str(d.get("reason") or "").strip():
                raise MigrationError(f"{path}: `{d.get('id')}` — withdrawn with no successor needs a `reason`")
            if str(d.get("reason") or "").startswith("(proposal)"):
                raise MigrationError(f"{path}: `{d.get('id')}` — the reason is still a proposal; a person confirms it")
        out[(str(d["home"]), str(d["id"]))] = d
    return out


def summary(plan: Plan) -> dict:
    return {"store": plan.rel, "home": plan.home, "changes": plan.changes,
            "sources_shortened": sum(1 for s in plan.sources if s.get("note") != "counter 1 — left as it stands"),
            "sources_left": [s["id"] for s in plan.sources if s.get("note") == "counter 1 — left as it stands"],
            "formulas_removed": len(plan.formulas), "by_hand": len(plan.by_hand),
            "to_archive": [m["id"] for m in plan.moved], "waiting_for_decision": [w["id"] for w in plan.waiting],
            "chars_before": len(plan.text), "chars_after": len(plan.new_text), "problems": plan.problems}


def markdown(plans: list[Plan]) -> str:
    out = []
    for p in plans:
        s = summary(p)
        out.append(f"### `{p.rel}` — dom `{p.home}`\n")
        if not p.changes and not p.waiting and not p.by_hand:
            out.append("Bez zmian.\n")
            continue
        out.append(f"- źródła skrócone: {s['sources_shortened']}; formuła usunięta ze ścieżki wyjątku: "
                   f"{s['formulas_removed']}; do poprawki ręcznej: {s['by_hand']}; do archiwum: "
                   f"{len(s['to_archive'])}; czeka na decyzję: {len(s['waiting_for_decision'])}")
        out.append(f"- znaki magazynu: {s['chars_before']} → {s['chars_after']}")
        for prob in p.problems:
            out.append(f"- ⚠ {prob}")
        flagged = [x for x in p.sources if x.get("note")]
        if flagged:
            out.append("- źródła do sprawdzenia:")
            for x in flagged:
                out.append(f"  - `{x['id']}` — {x['note']}")
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=None)
    ap.add_argument("--home", action="append", default=[], help="only this home (repeatable)")
    ap.add_argument("--decisions", type=Path, help="the confirmed split of refused records (YAML)")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--report", type=Path, help="write the per-store list as Markdown")
    ap.add_argument("--json", type=Path, help="write the full result (every list) as JSON")
    ap.add_argument("--proposal", type=Path, help="write the split the git history suggests (YAML) for a person")
    ap.add_argument("--today", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = (args.root or store.default_root()).resolve()
    today = date.fromisoformat(args.today) if args.today else date.today()
    try:
        decisions = read_decisions(args.decisions)
    except MigrationError as exc:
        print(exc, file=sys.stderr)
        return 2
    stores, _archives, _skipped = store.discover_all(root)
    plans, failed = [], []
    for path in stores:
        try:
            home = str((yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("home"))
        except yaml.YAMLError:
            continue
        if args.home and home not in args.home:
            continue
        try:
            plans.append(plan_store(root, path, decisions, today))
        except MigrationError as exc:
            failed.append(f"{store.rel(path, root)}: {exc}")
    for p in plans:
        s = summary(p)
        print(f"{p.rel}: " + ("no change" if not p.changes and not p.waiting else
              f"sources {s['sources_shortened']} · formula {s['formulas_removed']} · by hand {s['by_hand']} · "
              f"archive {len(s['to_archive'])} · waiting {len(s['waiting_for_decision'])} · "
              f"chars {s['chars_before']} → {s['chars_after']}"))
    for f in failed:
        print(f"REFUSED {f}", file=sys.stderr)
    if args.report:
        args.report.write_text(markdown(plans), encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps([{**summary(p), "sources": p.sources, "formulas": p.formulas,
                                          "by_hand": p.by_hand, "moved": p.moved, "waiting": p.waiting}
                                         for p in plans], ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    if args.proposal:
        try:
            prop = proposal(root, plans)
        except MigrationError as exc:
            print(exc, file=sys.stderr)
            return 1
        args.proposal.write_text(yaml.safe_dump(prop, allow_unicode=True, sort_keys=False, width=120),
                                 encoding="utf-8")
    if args.write:
        blocked = [p for p in plans if p.waiting]
        for p in blocked:
            print(f"REFUSED {p.rel}: refused records with no decision — {', '.join(w['id'] for w in p.waiting)}; "
                  "nothing written for this store", file=sys.stderr)
        for p in plans:
            if p.waiting or not p.changes:
                continue
            if p.new_archive is not None and p.new_archive != p.archive:
                change._write(root / p.archive_rel, p.new_archive)
            change._write(root / p.rel, p.new_text)
        if blocked:
            return 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
