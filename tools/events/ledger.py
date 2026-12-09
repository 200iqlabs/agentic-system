"""The events ledger — one logical ledger for the whole system, one file per stream.

Every script in tools/events/ goes through this module: the contract (schema.yaml), the
line format, the per-entry and whole-ledger checks, and the two derived views that are
computed rather than written — live blocks and intent → consent → result chains. The write of one stream — id allocation, the stream's file, the one-line JSON, the
locked append — is stream_write.py beside it, standard library only, and every name of it
is re-exported here. No model anywhere in the path; ordinary text parsing plus the schema.

Layout. Each stream — a Claude Code session, a standing
chat channel, or an automaton with no session — appends to its own file:

    events/2026/09/<stream id>.jsonl
    {"strumien": "<stream id>", "schema_version": 1, "start": "...", "entrypoint": "cli", ...}
    {"id": "EV-20260927T120102.345Z-alice-k3x9", "typ": "decyzja", "kiedy": "...", ...}

The first line describes the stream, every further line is one entry. Two sessions never
touch the same file, so nothing has to be merged — which is what makes the ledger survive
a pull request, where GitHub ignores `merge=union`. Readers take every stream and order
the entries by id, i.e. by the moment they were written.

The single YAML file of Phase A (`context/events.yaml`) was migrated into the stream
`faza-a-context-events-yaml` on 2026-09-28, entry for entry with its ids unchanged.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import textwrap
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "common"))
import minischema  # noqa: E402


def _load_stream_write():
    """stream_write.py beside this file — the write of one stream, standard library only, kept apart so a
    writer can depend on it alone. Loaded by its path, not by putting this folder on sys.path, where
    its scripts (validate.py among them) would shadow the modules of whoever imports the ledger."""
    module = sys.modules.get("stream_write")
    if module is None:
        spec = importlib.util.spec_from_file_location("stream_write", Path(__file__).with_name("stream_write.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules["stream_write"] = module
        spec.loader.exec_module(module)
    return module


_load_stream_write()
# The ids, the streams, the line and the locked append live in stream_write.py; every name stays
# reachable here as before (`L.new_ids`, `L.append_stream`, …).
from stream_write import (  # noqa: E402,F401
    _SUFFIX_ALPHABET, ID_RE, SESSION_ENV, STREAM_RE, _Lock, _suffix, append_stream, dump_json, new_ids,
    now_local, parse_stream, resolve_stream, session, stream_header, stream_path)
from stream_write import read_text as _read_text  # noqa: E402,F401

CONTRACT_PATH = Path(__file__).with_name("schema.yaml")
TASKS_SCHEMA = ROOT / "tools" / "tasks" / "schema.yaml"
_WRITER_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
# A pointer (`ref`, `artefakt`) is one of three things: a repo-relative path (checked for
# existence), a URL (`https://…`), or a record in an external system written with the
# system as a prefix (`airtable:crm/Activities/recXXXX`). Only the first is checked.
_URL_RE = re.compile(r"^[a-z][a-z0-9+.-]*://")
_EXTERNAL_RE = re.compile(r"^[a-z][a-z0-9+.-]*:")


# ─────────────────────────────── contract ───────────────────────────────

def load_contract() -> dict:
    return minischema.load_yaml(CONTRACT_PATH.read_text(encoding="utf-8"))


# `<entity prefix>-NNNN` — a copy of task_header.ENTITY_RANDOM_SHAPE (tools/tasks/task_header.py); tools/tasks/test_id_alloc.py holds the copies to it.
ENTITY_RANDOM_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-\d{4}")


def events_dir(contract: dict, root: Path = ROOT) -> Path:
    return root / contract["events_dir"]


def registry_contract(root: Path = ROOT) -> tuple[set[str], str]:
    """People ids and the task id prefix. People come from the people registry when the
    repository has one, else from the task contract's owners."""
    path = root / "tools" / "tasks" / "schema.yaml"
    if not path.exists():
        path = TASKS_SCHEMA
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    people = set(data.get("owners") or []) - {data.get("shared_owner")}
    registry_mod, _ = _people_tools()
    people_file = root / registry_mod.REGISTRY_REL if registry_mod is not None else None
    if people_file is not None and people_file.exists():
        try:
            people = set(registry_mod.load(people_file).ids())
        except registry_mod.RegistryError:
            pass
    return people, str(data.get("id_prefix") or "")


def entry_schema(contract: dict, typ: str) -> dict:
    """The effective schema of one entry: envelope plus the body of its type, closed."""
    env = contract["envelope"]
    body = contract["bodies"][typ]
    return {
        "$defs": contract["$defs"],
        "type": "object",
        "required": list(env["required"]) + list(body.get("required") or []),
        "properties": {**env["properties"], **body["properties"]},
        "additionalProperties": False,
        "allOf": list(body.get("allOf") or []),
    }


# ─────────────────────────────── time and ids ───────────────────────────────

def id_time(event_id: str) -> datetime:
    """The moment an entry was written, read back from its id (UTC)."""
    stamp = event_id[3:3 + 19]  # 20260923T120102.345
    return datetime.strptime(stamp, "%Y%m%dT%H%M%S.%f").replace(tzinfo=timezone.utc)


def when(value: str) -> datetime:
    """`kiedy` as an aware datetime, for ordering; a bare date counts as its start, UTC."""
    if minischema.is_date(value):
        return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def when_latest(value: str) -> datetime:
    """The latest instant `kiedy` can mean, given how precisely it was written.

    An act written as `14:06:44` happened somewhere inside that second, so a consent
    written at 14:06:44.736 is not "after the act". The benefit of the doubt goes to the
    record: the end of the precision window — the second, the minute, or for a bare date
    the end of that day in the westernmost time zone."""
    if minischema.is_date(value):
        return datetime.fromisoformat(value).replace(tzinfo=timezone(timedelta(hours=-12))) + timedelta(days=1, microseconds=-1)
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    clock = value[11:].split("+")[0].split("-")[0].rstrip("Z")
    if "." in clock:
        return moment
    step = timedelta(seconds=1) if clock.count(":") == 2 else timedelta(minutes=1)
    return moment + step - timedelta(microseconds=1)


# ─────────────────────────────── streams ───────────────────────────────
# Ids, the stream's name, its file and its header: stream_write.py (imported above).

def _people_tools():
    """The people registry's reader and station identity (component 16), when present."""
    sys.path.insert(0, str(ROOT / "tools" / "people"))
    try:
        import identity
        import people_registry
    except ImportError:
        return None, None
    return people_registry, identity


def resolve_writer(explicit: str | None = None, root: Path = ROOT) -> str:
    """Who is writing: --writer, then $EVENTS_WRITER, then this station's identity file,
    then the git identity looked up in the people registry — the one home of that map
   ."""
    writer = explicit or os.environ.get("EVENTS_WRITER")
    registry_mod, identity_mod = _people_tools()
    if not writer and identity_mod is not None:
        try:
            _path, writer = identity_mod.find_identity(root)
        except Exception:  # noqa: BLE001 — no git, no file: fall through to the next source
            writer = None
    if not writer and registry_mod is not None:
        people_file = root / registry_mod.REGISTRY_REL
        try:
            email = subprocess.run(
                ["git", "-C", str(root), "config", "user.email"],
                capture_output=True, text=True, encoding="utf-8", check=False,
            ).stdout.strip()
            person = registry_mod.load(people_file).person_for_email(email) if people_file.exists() else None
            writer = person.id if person else None
        except (OSError, registry_mod.RegistryError):
            writer = None
    if not writer:
        raise SystemExit(
            "events: cannot tell who is writing — set this station's identity "
            "(tools/py tools/people/identity.py), pass --writer <person id> or set EVENTS_WRITER"
        )
    if not _WRITER_RE.match(writer):
        raise SystemExit(f"events: writer {writer!r} is not a valid id (lowercase, digits, hyphens)")
    return writer


# The body field naming the station an entry was written on. The types the
# contract lists under `station_filled` get it from append.py, read from the station's
# identity file.
STATION_FIELD = "stacja"


def station_types(contract: dict) -> set[str]:
    """The types whose station field append.py fills — those `station_filled` lists and whose
    body declares the field."""
    return {typ for typ in contract.get("station_filled") or []
            if STATION_FIELD in ((contract["bodies"].get(typ) or {}).get("properties") or {})}


def resolve_station(root: Path = ROOT, contract: dict | None = None) -> str | None:
    """This station's name: the `station:` line of its identity file, read by the file's one
    reader (tools/tasks/station_identity.py, through tools/people/identity.py).

    None when the file names no station, the directory is not a git working tree, or the name
    does not fit the contract's pattern — a place with no name is not an error, and an entry
    refused for a malformed name would lose the record it carries. identity.py validates the
    name when it writes it, so the last case is a hand edit."""
    _registry, identity_mod = _people_tools()
    if identity_mod is None:
        return None
    try:
        _path, station = identity_mod.find_station(root)
    except Exception:  # noqa: BLE001 — no git, no file: no name
        return None
    pattern = (contract or load_contract())["$defs"]["station"]["pattern"]
    return station if station and re.match(pattern, station) else None


# ─────────────────────────────── reading ───────────────────────────────

@dataclass
class Entry:
    line_no: int
    data: dict
    source: str = ""  # the file it came from, repo-relative

    @property
    def id(self) -> str:
        return str(self.data.get("id", ""))

    @property
    def typ(self) -> str:
        return str(self.data.get("typ", ""))


@dataclass
class Finding:
    level: str  # ERROR | WARN
    line_no: int | None
    event_id: str | None
    message: str
    source: str = ""

    def render(self) -> str:
        where = (f"{self.source}:{self.line_no}" if self.line_no else self.source) if self.source else \
            (f"line {self.line_no}" if self.line_no else "file")
        who = f" {self.event_id}" if self.event_id else ""
        return f"{self.level:5} {where}{who}: {self.message}"


@dataclass
class Ledger:
    path: Path
    entries: list[Entry] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def read_stream(path: Path, root: Path = ROOT) -> Ledger:
    """One stream file: a header naming the stream, then one JSON entry per line. Parsed
    line by line, so one broken line — say, a write cut short — never hides the others
    (stream_write.parse_stream, the one parser of a stream file)."""
    ledger = Ledger(path=path)
    src = _rel(path, root)
    entries, problems = parse_stream(_read_text(path), path.stem)
    ledger.findings += [Finding("ERROR", no, None, message, src) for no, message in problems]
    ledger.entries += [Entry(no, data, src) for no, data in entries]
    return ledger


def read_all(root: Path = ROOT, contract: dict | None = None) -> Ledger:
    """The whole logical ledger: every stream, ordered by id — the moment each entry was
    written."""
    contract = contract or load_contract()
    directory = events_dir(contract, root)
    whole = Ledger(path=directory)
    parts: list[Ledger] = []
    if directory.exists():
        parts += [read_stream(p, root) for p in sorted(directory.glob("*/*/*.jsonl"))]
    for part in parts:
        whole.entries += part.entries
        whole.findings += part.findings
    whole.entries.sort(key=lambda e: (e.id, e.source, e.line_no))
    return whole


# ─────────────────────────────── checking ───────────────────────────────

def person_fields(contract: dict, typ: str) -> list[str]:
    """Body fields declared with the `person` ref — checked against the people registry,
    not only against the pattern."""
    props = contract["bodies"][typ].get("properties") or {}
    return [k for k, v in props.items() if isinstance(v, dict) and v.get("$ref") == "#/$defs/person"]


# Every character str.splitlines() breaks a line at: a value holding one is more than one line to
# every reader of a stream, U+2028, U+2029 and U+0085 included.
LINE_BREAKS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")


def check_entry(data: dict, contract: dict, people: set[str], prefix: str,
                root: Path = ROOT, strict_paths: bool = True) -> list[tuple[str, str]]:
    """Shape and field-level checks of one entry. Returns (level, message) pairs."""
    out: list[tuple[str, str]] = []
    typ = data.get("typ")
    if typ not in contract["bodies"]:
        return [("ERROR", f"typ {typ!r} is not in the closed vocabulary {list(contract['bodies'])}")]
    for msg in minischema.validate(data, entry_schema(contract, typ)):
        out.append(("ERROR", explain(msg, data, typ, contract)))
    for key, value in data.items():
        if isinstance(value, str) and LINE_BREAKS.intersection(value):
            out.append(("ERROR", f"{key}: multi-line value — an entry is one line"))
    # On an act type `zamiar` belongs to a phase: only a result points back at its intent.
    if typ in contract["act_types"]:
        if data.get("faza") != "wynik" and "zamiar" in data:
            out.append(("ERROR", "zamiar: only a result (faza: wynik) points back at an intent"))
    for key in person_fields(contract, typ):
        value = data.get(key)
        if isinstance(value, str) and value not in people:
            out.append(("ERROR", f"{key}: {value!r} is not a person in the people registry {sorted(people)}"))
    task = str(data.get("zadanie") or "")
    if task and prefix and not task.startswith(prefix + "-") and not ENTITY_RANDOM_ID.fullmatch(task):
        out.append(("ERROR", f"zadanie: {data['zadanie']!r} does not carry the registry prefix {prefix!r} "
                             "nor has the shape `<entity prefix>-NNNN`"))
    level = "ERROR" if strict_paths else "WARN"
    encja = data.get("encja")
    if isinstance(encja, str) and not (root / encja).exists():
        out.append((level, f"encja: {encja!r} does not exist in the repository"))
    for key in ("ref", "artefakt", "wraca_do"):
        value = data.get(key)
        if isinstance(value, str) and "/" in value and not _EXTERNAL_RE.match(value) and not (root / value).exists():
            out.append((level, f"{key}: {value!r} does not exist in the repository"))
    # `dokad` is always a path in the repository — where a settlement kept an original — so it is checked
    # whatever its shape. An intake's `plik` is not: the file leaves the inbox by design.
    dokad = data.get("dokad")
    if isinstance(dokad, str) and not (root / dokad).exists():
        out.append((level, f"dokad: {dokad!r} does not exist in the repository"))
    # The same for the file kept in the repository that a deleted duplicate repeats.
    kept = data.get("duplikat_pliku")
    if isinstance(kept, str) and not (root / kept).exists():
        out.append((level, f"duplikat_pliku: {kept!r} does not exist in the repository"))
    return out


def index(entries: list[Entry]) -> dict[str, Entry]:
    return {e.id: e for e in entries if e.id}


def id_list(value: object) -> list[str]:
    """The ids a list field (`zwalnia`, `odrzuca`) names — none for any other shape, which the shape
    check reports once. A string there was read letter by letter, one `is not in the ledger` per character (2.11)."""
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


# ─────────────────────────────── the contract in words ───────────────────────────────
# What the writer's help prints and what a refusal adds to the shape check's message — both read from the
# contract, so the help, the refusal and the check never say different things (a client's onboarding of
# 29.10–1.11 learned the bodies from refusals, one at a time).

_ONE_LINE = r"^[^\n\r]*$"
# The envelope fields the caller never gives: append.py fills `id` and `sesja`, and `typ` names the body.
_NOT_THE_CALLERS = ("id", "typ", "sesja")


def _def_name(prop: object) -> str | None:
    ref = prop.get("$ref") if isinstance(prop, dict) else None
    return ref[len("#/$defs/"):] if isinstance(ref, str) and ref.startswith("#/$defs/") else None


def field_token(prop: object) -> str:
    """A body field's shape in one word, for a listing: the `$defs` entry it takes (`short`, `ids`), its closed
    values (`create|update|delete`) or a list of either (`[short]`); else its type."""
    if not isinstance(prop, dict):
        return "any"
    name = _def_name(prop)
    if name:
        return name
    if "enum" in prop:
        return "|".join(str(v) for v in prop["enum"])
    if "const" in prop:
        return str(prop["const"])
    if prop.get("type") == "array":
        return f"[{field_token(prop.get('items'))}]"
    kind = prop.get("type")
    return "/".join(kind) if isinstance(kind, list) else str(kind or "any")


def shape_text(schema: object, defs: dict) -> str:
    """One shape of the contract — a `$defs` entry or a field's own schema — in words."""
    s = minischema.resolve(schema, {"$defs": defs}) if isinstance(schema, dict) else {}
    if "anyOf" in s:
        return " or ".join(shape_text(x, defs) for x in s["anyOf"])
    if "enum" in s:
        return "one of " + ", ".join(str(v) for v in s["enum"])
    if s.get("type") == "array":
        least = s.get("minItems")
        return (f"a list in brackets, [{field_token(s.get('items'))}, …]" + (f", at least {least}" if least else "")
                + " — one item is a list of one")
    parts = []
    if s.get("format") == "date":
        parts.append("a date, YYYY-MM-DD")
    elif s.get("format") == "date-time":
        parts.append("a date-time with its offset")
    if s.get("pattern") == _ONE_LINE:
        parts.append("one line")
    elif s.get("pattern"):
        parts.append(f"matching {s['pattern']}")
    if "maxLength" in s:
        parts.append(f"at most {s['maxLength']} characters")
    return ", ".join(parts) or str(s.get("type") or "any value")


def explain(msg: str, data: dict, typ: str, contract: dict) -> str:
    """A message of the shape check with the shape the contract expects added, so one refusal says how to write
    the entry: the values of a missing field, the fields of the body, a list written out in brackets."""
    defs = contract["$defs"]
    body = contract["bodies"][typ]
    props = {**contract["envelope"]["properties"], **(body.get("properties") or {})}
    missing = re.fullmatch(r"<root>: missing required field '([^']+)'", msg)
    if missing and missing.group(1) in props:
        key = missing.group(1)
        return f"{msg} — {key}: {shape_text(props[key], defs)}"
    if re.fullmatch(r"<root>: field '[^']+' is not allowed", msg):
        envelope = [k for k in contract["envelope"]["properties"] if k not in _NOT_THE_CALLERS]
        return (f"{msg} — the body of {typ} takes {', '.join(body.get('properties') or {})}; "
                f"every entry also takes {', '.join(envelope)}")
    listed = re.fullmatch(r"([a-z_]+): (?:expected array, got \w+|fewer than \d+ items)", msg)
    key = listed.group(1) if listed else None
    if key in props and minischema.resolve(props[key], {"$defs": defs}).get("type") == "array":
        value = data.get(key)
        item = value if isinstance(value, str) and 0 < len(value) <= 80 else \
            f"<{field_token(minischema.resolve(props[key], {'$defs': defs}).get('items'))}>"
        optional = key not in (body.get("required") or [])
        return (f"{msg} — a list in brackets, also for one item: {key}: [{item}]"
                + (", or leave the field out" if optional else ""))
    return msg


def contract_help(contract: dict) -> str:
    """The bodies of the types the ledger takes, each field with its shape, and the shapes in words — what
    `append.py --help` prints after its options."""
    defs = contract["$defs"]
    envelope = contract["envelope"]
    used: set[str] = set()

    def tokens(props: dict, keys: list[str]) -> list[str]:
        out = []
        for key in keys:
            prop = props[key]
            items = prop.get("items") if isinstance(prop, dict) else None
            used.update(n for n in (_def_name(prop), _def_name(items)) if n)
            out.append(f"{key}:{field_token(prop)}")
        return out

    def wrapped(label: str, words: list[str]) -> list[str]:
        return textwrap.wrap(f"{label}: " + " ".join(words), width=100, initial_indent="    ",
                             subsequent_indent="      ", break_on_hyphens=False, break_long_words=False)

    env_props = {k: v for k, v in envelope["properties"].items() if k not in _NOT_THE_CALLERS}
    env_required = [k for k in envelope["required"] if k in env_props]
    lines = ["An entry is `typ`, the envelope and the body of its type, and nothing else: a field the body does not",
             "name is refused. `id` and `sesja` are this script's; `kiedy` is filled when it is missing.",
             "The contract is tools/events/schema.yaml; tools/events/README.md (The contract) says it in prose.",
             "", "  envelope"]
    lines += wrapped("required", tokens(env_props, env_required))
    lines += wrapped("optional", tokens(env_props, [k for k in env_props if k not in env_required]))
    for typ, body in contract["bodies"].items():
        props = body.get("properties") or {}
        required = [k for k in body.get("required") or [] if k in props]
        lines.append(f"  {typ}")
        lines += wrapped("required", tokens(props, required))
        optional = [k for k in props if k not in required]
        if optional:
            lines += wrapped("optional", tokens(props, optional))
    names = sorted(n for n in used if n in defs)
    width = max(map(len, names), default=0)
    lines += ["", "Shapes (schema.yaml, $defs):"]
    lines += [f"  {name:<{width}}  {shape_text(defs[name], defs)}" for name in names]
    lines += ["", "What a field needs when another is set — a result's `zamiar`, for one — is each body's",
              "`allOf` in schema.yaml. --dry-run checks a batch and prints its lines without writing them."]
    return "\n".join(lines)


def check_ledger(ledger: Ledger, contract: dict, root: Path = ROOT) -> list[Finding]:
    """Everything the validator reports: shape, references, and the consent detector."""
    people, prefix = registry_contract(root)
    findings = list(ledger.findings)
    seen: dict[str, Entry] = {}
    for e in ledger.entries:
        for level, msg in check_entry(e.data, contract, people, prefix, root, strict_paths=False):
            findings.append(Finding(level, e.line_no, e.id or None, msg, e.source))
        if e.id in seen:
            first = seen[e.id]
            findings.append(Finding("ERROR", e.line_no, e.id, f"id already used at {first.source}:{first.line_no}", e.source))
        elif e.id:
            seen[e.id] = e
    findings += check_references(ledger.entries, contract, root=root)
    return findings


def check_references(entries: list[Entry], contract: dict, new: list[Entry] | None = None,
                     root: Path = ROOT) -> list[Finding]:
    """Cross-entry rules. With `new`, only findings about the new entries are returned."""
    everything = entries + (new or [])
    by_id = index(everything)
    act_types = set(contract["act_types"])
    scope = new if new is not None else everything
    out: list[Finding] = []

    def intent(ref_id: str, e: Entry, key: str):
        target = by_id.get(ref_id)
        if target is None:
            out.append(Finding("ERROR", e.line_no, e.id, f"{key}: {ref_id} is not in the ledger", e.source))
            return None
        if target.typ not in act_types or target.data.get("faza") != "zamiar":
            out.append(Finding("ERROR", e.line_no, e.id, f"{key}: {ref_id} is not an intent (faza: zamiar)", e.source))
            return None
        return target

    technical_copy = contract.get("technical_copy_kind")

    def intake(ref_id: str, e: Entry, key: str):
        """The `przyjecie` an inbox entry points at, or None with an ERROR."""
        target = by_id.get(ref_id)
        if target is None or target.typ != "przyjecie":
            out.append(Finding("ERROR", e.line_no, e.id, f"{key}: {ref_id} is not a przyjecie in the ledger", e.source))
            return None
        return target

    for e in scope:
        d = e.data
        if e.typ == "odblokowanie":
            target = by_id.get(str(d.get("blokada_ref")))
            if target is None or target.typ != "blokada":
                out.append(Finding("ERROR", e.line_no, e.id, f"blokada_ref: {d.get('blokada_ref')} is not a blokada in the ledger", e.source))
        if d.get("faza") == "wynik" and d.get("zamiar"):
            intent(str(d["zamiar"]), e, "zamiar")
        if e.typ == "decyzja":
            released = set(id_list(d.get("zwalnia")))
            refused = set(id_list(d.get("odrzuca")))
            targets = {}
            for ref_id in sorted(released | refused):
                targets[ref_id] = intent(ref_id, e, "zwalnia" if ref_id in released else "odrzuca")
            both = released & refused
            if both:
                out.append(Finding("ERROR", e.line_no, e.id, f"the same intent is released and refused: {sorted(both)}", e.source))
        if e.typ == "przyjecie":
            for key in ("duplikat_ref", "pochodzi_z"):
                if d.get(key) is not None:
                    intake(str(d[key]), e, key)
        if e.typ == "rozliczenie_przyjecia":
            target = intake(str(d.get("przyjecie_ref")), e, "przyjecie_ref")
            # The original is kept as a reference: only a duplicate of a kept file and a technical copy go. The
            # kept file is another intake (`duplikat_ref` on the intake) or a file in the repository that came by
            # another way (`duplikat_pliku` on the settlement, checked by the inbox tool before it writes).
            if (target is not None and d.get("los") == "usuniety" and not target.data.get("duplikat_ref")
                    and not d.get("duplikat_pliku") and d.get("rodzaj") != technical_copy):
                out.append(Finding("ERROR", e.line_no, e.id,
                                   f"los: usuniety only for a duplicate (its intake {target.id} carries no duplikat_ref "
                                   f"and the settlement names no duplikat_pliku) or a technical copy "
                                   f"(rodzaj: {technical_copy}) — the original is kept", e.source))

    # A block lifted twice and an intake settled twice: legal, but worth a look.
    for typ, key, what in (("odblokowanie", "blokada_ref", "lifted"),
                           ("rozliczenie_przyjecia", "przyjecie_ref", "settled")):
        hits_by_target: dict[str, list[Entry]] = {}
        for e in everything:
            if e.typ == typ:
                hits_by_target.setdefault(str(e.data.get(key)), []).append(e)
        for target_id, hits in hits_by_target.items():
            if len(hits) > 1 and any(x in scope for x in hits):
                out.append(Finding("WARN", hits[-1].line_no, hits[-1].id, f"{target_id} is {what} more than once", hits[-1].source))

    for f in consent_findings(everything, contract):
        if new is None or any(f.event_id == x.id for x in new):
            out.append(f)
    return out


# ─────────────────────────────── derived views ───────────────────────────────

@dataclass
class Chain:
    intent: Entry
    # A person's decisions: the consents and refusals of the chain.
    consents: list[Entry] = field(default_factory=list)
    refusals: list[Entry] = field(default_factory=list)
    results: list[Entry] = field(default_factory=list)


def chains(entries: list[Entry], contract: dict) -> tuple[dict[str, Chain], list[Entry]]:
    """Every intent with its consents, refusals and results; plus act records with no intent."""
    act_types = set(contract["act_types"])
    out: dict[str, Chain] = {}
    loose: list[Entry] = []
    for e in entries:
        if e.typ in act_types and e.data.get("faza") == "zamiar":
            out[e.id] = Chain(e)
    for e in entries:
        d = e.data
        if e.typ == "decyzja":
            for ref_id in d.get("zwalnia") or []:
                if ref_id in out:
                    out[ref_id].consents.append(e)
            for ref_id in d.get("odrzuca") or []:
                if ref_id in out:
                    out[ref_id].refusals.append(e)
        elif e.typ in act_types and d.get("faza") == "wynik":
            chain = out.get(str(d.get("zamiar")))
            if chain:
                chain.results.append(e)
        elif e.typ in act_types and not d.get("faza"):
            loose.append(e)
    return out, loose


def consent_findings(entries: list[Entry], contract: dict) -> list[Finding]:
    """The consent detector: an act whose result has no consent written before the act; a refusal and a
    late consent count against it too."""
    out: list[Finding] = []
    all_chains, _ = chains(entries, contract)
    for chain in all_chains.values():
        released = chain.consents
        for result in chain.results:
            try:
                act_at = when_latest(str(result.data.get("kiedy")))
            except ValueError:
                continue
            if chain.refusals and not chain.consents:
                out.append(Finding("WARN", result.line_no, result.id,
                                   f"act after a refusal: intent {chain.intent.id} was turned down", result.source))
                continue
            if not released:
                out.append(Finding("WARN", result.line_no, result.id,
                                   f"irreversible act without consent in the trace (intent {chain.intent.id})", result.source))
                continue
            first = min(id_time(c.id) for c in released)
            if first > act_at:
                out.append(Finding("WARN", result.line_no, result.id,
                                   f"consent written after the act (consent {min(released, key=lambda c: id_time(c.id)).id})", result.source))
    return out


def live_blocks(entries: list[Entry]) -> list[Entry]:
    """Blocks with no lifting entry — current state, the rows a board projects."""
    lifted = {str(e.data.get("blokada_ref")) for e in entries if e.typ == "odblokowanie"}
    blocks = [e for e in entries if e.typ == "blokada" and e.id not in lifted]
    return sorted(blocks, key=lambda e: (when(str(e.data.get("kiedy"))), e.id))


def unsettled_intakes(entries: list[Entry]) -> list[Entry]:
    """Intakes no settlement points at — files still waiting in the inbox of the station that took them in
   . Oldest first."""
    settled = {str(e.data.get("przyjecie_ref")) for e in entries if e.typ == "rozliczenie_przyjecia"}
    return sorted((e for e in entries if e.typ == "przyjecie" and e.id not in settled), key=lambda e: e.id)


def sort_key(e: Entry):
    try:
        return (when(str(e.data.get("kiedy"))), e.id)
    except ValueError:
        return (datetime.max.replace(tzinfo=timezone.utc), e.id)


# ─────────────────────────────── writing ───────────────────────────────

def ordered(data: dict, contract: dict) -> dict:
    """Envelope first, then the body in contract order — stable, readable lines."""
    body = list(contract["bodies"].get(data.get("typ"), {}).get("properties", {}))
    order = ["id", "typ", "kiedy", "encja", "faza"] + [k for k in body if k != "faza"] + ["zadanie", "ref", "sesja"]
    out = {k: data[k] for k in order if k in data}
    out.update({k: v for k, v in data.items() if k not in out})
    return out


def dump_line(data: dict, contract: dict) -> str:
    """The entry as its line: the contract's order, then stream_write's one-line JSON. The locked
    append of the lines is stream_write.append_stream."""
    return dump_json(ordered(data, contract))
