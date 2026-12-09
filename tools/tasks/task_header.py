"""
A task file's header — read once and judged once, for every tool that looks at it.

The registry generator (regen.py), the linter (context-lint, checks #10, #11 and #14), the
successor of a recurring task (successor.py) and the task view (serve.py) all read task
headers. Each used to carry its own copy of how: where the header ends, how its dates are
parsed, what makes it valid, which file is a task at all. The copies drifted without a
sound — the generator checked no date against the calendar, the linter checked only `due`
— and a tool that falls behind reports nothing: it lets through what the other refuses.
So there is one copy, here.

Its inputs are the header and the task contract it is handed. The one file it reads is the task
contract itself, in `load_contract()` — every tool that reads the contract takes it from there,
so one key in a shape the tools do not know gets one refusal, in the same words, everywhere —
and, through the contract, the field validator modules it names (`field_validators`), imported
at the first check. It reads no tool's configuration, prints nothing and writes nothing; what
to do about a problem is the caller's business.
"""

from __future__ import annotations

import hashlib
import importlib.util
import keyword
import os
import re
import sys
from datetime import date
from pathlib import Path

import yaml

DATE_FIELDS = ("created", "start", "due", "closed")
ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# The cadences a recurring task may carry in `repeat`, with the months between two
# occurrences. A contract lists the ones it allows in `repeats`; the successor of a closed task
# (successor.py) takes its step from here, so a cadence the header rules accept is one the
# closing pass can continue.
REPEAT_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12, "biennial": 24, "triennial": 36}
# The three a contract without `repeats` still knows — the successor's cadences before the key.
DEFAULT_REPEATS = ("monthly", "quarterly", "yearly")
ID_LINE_RE = re.compile(r"^id:\s*[\"']?([^\"'\s]+)", re.MULTILINE)

# The kind of a problem. The linter files a WINDOW problem under its own check (#11), every
# other one under the header check (#10); the generator treats both alike.
HEADER = "header"
WINDOW = "window"


# What a header is parsed with: PyYAML's C loader (libyaml) when the interpreter's PyYAML carries
# it — the same values as SafeLoader at 11-16 times the speed (measured 15.10.2026: the 870 task
# headers of this repository read both ways, not one apart), and every tool that reads tasks
# reads them through here — else SafeLoader, as on the copy bundled in tools/_vendor/, which
# ships without libyaml. The resolvers below hold for both: the C loader builds the nodes and
# leaves their tags to the same Python resolver.
_BASE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class HeaderLoader(_BASE_LOADER):
    """SafeLoader that leaves dates as the text they were written as.

    PyYAML turns an unquoted `2026-02-30` into a date and fails with a ValueError, outside
    YAMLError — one such file used to take a whole run down, the pre-commit hook's with it.
    Read as text, a date is judged by problems(), which names the field, and it is judged
    the same way whether it was quoted or not.
    """


HeaderLoader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in _BASE_LOADER.yaml_implicit_resolvers.items()
}


def is_task_file(name: str) -> bool:
    """Whether a file in a tasks/ directory is a task. `_*` are generated files — the index,
    the report, the monthly pool review — and a README describes the directory."""
    return name.endswith(".md") and not (name.startswith("_") or name.lower() == "readme.md")


# The two shapes of a task identifier. A repository hands out new ones in the shape its
# contract's `id_scheme` names — `sequential` (the default, no key): `<id_prefix>-<number>`, the
# next number of one series for the whole repository; `entity-random`: `<entity prefix>-NNNN`, a
# four-digit number drawn at random (tools/tasks/id_alloc.py), the prefix of the entity the task
# was born in (`org-4821`, `acme-1307`). Every reader accepts BOTH shapes, whatever the scheme:
# a repository switching schemes keeps its old identifiers valid, and an identifier never changes.
# An entity prefix is a lowercase word, or several joined by `-` (a department's prefix is
# kebab-case, as `example-department`); each word starts with a letter, so the number is what follows
# the last `-`.
ID_SCHEMES = ("sequential", "entity-random")
ENTITY_PREFIX_SHAPE = r"[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*"
ENTITY_RANDOM_SHAPE = ENTITY_PREFIX_SHAPE + r"-\d{4}"
# A task identifier of either shape when the contract's prefix is not at hand (a tool that only
# recognises an id among other words): the sequential shape under any upper-case prefix, or the entity-random shape.
ANY_ID_SHAPE = rf"(?:[A-Z][A-Z0-9]*-\d+|{ENTITY_RANDOM_SHAPE})"


def id_scheme(contract: dict) -> str:
    """The contract's `id_scheme` — `sequential` when the key is absent. Any other value raises
    ValueError naming the allowed ones: a typo must not silently fall back to the old scheme."""
    value = contract.get("id_scheme")
    if value in (None, ""):
        return "sequential"
    if value not in ID_SCHEMES:
        raise ValueError(f"`id_scheme: {value}` in the task contract is not one of {list(ID_SCHEMES)}")
    return str(value)


def id_pattern(prefix: str | None) -> str:
    """Regex source (no anchors, no capture group) of an identifier of either shape: the
    sequential one under the contract's prefix, or the entity-random one. No prefix — the
    entity-random shape alone."""
    if not prefix:
        return f"(?:{ENTITY_RANDOM_SHAPE})"
    return rf"(?:{re.escape(str(prefix))}-\d+|{ENTITY_RANDOM_SHAPE})"


def id_re(prefix: str | None) -> re.Pattern:
    """An identifier of either shape, whole: `<prefix>-<number>` or `<entity prefix>-NNNN`."""
    return re.compile(rf"^{id_pattern(prefix)}$")


def sequential_number(task_id: str, prefix: str | None) -> int | None:
    """The number of a sequential identifier under `prefix`, or None for any other shape — what
    `sequential` allocation counts from, so a drawn `org-4821` never moves the series on."""
    if not prefix:
        return None
    m = re.fullmatch(rf"{re.escape(str(prefix))}-(\d+)", str(task_id or ""))
    return int(m.group(1)) if m else None


def text_id_pattern(prefix: str | None, entity_prefixes=(), after_hyphen: bool = False) -> str:
    """Regex source, with ONE capture group, of an identifier written among other words: the
    sequential shape under the contract's prefix (`\\bLABS-12\\b`, as before), and the entity-random
    shape under the KNOWN entity prefixes only — a generic `word-NNNN` would take `iso-8601` for a
    task. The entity-random shape glues to no neighbouring word or `-`; `after_hyphen` lets a `-`
    stand before it, for a slug that ends in the identifier (`2026-10-10-review-org-4821`)."""
    parts = []
    if prefix:
        parts.append(rf"\b{re.escape(str(prefix))}-\d+\b")
    known = sorted({str(p) for p in entity_prefixes if p}, key=len, reverse=True)
    if known:
        alternatives = "|".join(re.escape(p) for p in known)
        left = r"(?<!\w)" if after_hyphen else r"(?<![\w-])"
        parts.append(rf"{left}(?:{alternatives})-\d{{4}}(?![\w-])")
    if not parts:
        return r"(?!x)x"  # matches nothing: no prefix of either kind is known
    return "(" + "|".join(parts) + ")"


def read_text(path) -> tuple[str | None, str | None]:
    """(text, None), or (None, why the file cannot be read).

    Line endings are kept as written, so a tool that rewrites the header can give the file
    back the way it found it. A file that is not UTF-8 is a problem of that one task, not
    a reason for the run to end.
    """
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read(), None
    except (OSError, UnicodeError) as exc:
        return None, f"cannot be read ({exc.__class__.__name__})"


def split_lines(text: str) -> tuple[str, list[str], list[str]] | None:
    """(opening `---` line, header lines, closing `---` line + body lines), endings kept.

    The delimiters are lines of their own — the first line of the file, and the next line
    that is `---` and nothing else — so a title containing `---` does not end the header
    early. None when the file has no complete header.
    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            return lines[0], lines[1:i], lines[i:]
    return None


def split_header(text: str) -> tuple[str, str] | None:
    """(header, body) — the text between the delimiter lines, and what follows the second."""
    parts = split_lines(text)
    if parts is None:
        return None
    _, header, rest = parts
    return "".join(header), "".join(rest[1:])


def load(header: str) -> dict | str:
    """The header text as a mapping of fields, or the reason it is not one."""
    try:
        data = yaml.load(header, Loader=HeaderLoader)
    except yaml.MarkedYAMLError as exc:
        # The mark counts from the first header line; +2 makes it the file's own line
        # number (one for counting from 1, one for the opening `---`).
        where = f"line {exc.problem_mark.line + 2}: " if exc.problem_mark else ""
        return f"YAML header does not parse — {where}{exc.problem or exc.context}"
    except (yaml.YAMLError, ValueError) as exc:
        # ValueError too: an explicit `!!timestamp` tag still builds a date.
        return f"YAML header does not parse — {str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__}"
    return data if isinstance(data, dict) else "YAML header is not a mapping of fields"


def read(text: str) -> dict | str:
    """The header of a task file's text as a mapping of fields, or why there is none."""
    parts = split_header(text)
    if parts is None:
        first = text.splitlines()[0].rstrip() if text else ""
        return "unterminated YAML header" if first == "---" else "no YAML header"
    return load(parts[0])


def read_file(path) -> dict | str:
    """The header of the task file at `path`, or why there is none."""
    text, why = read_text(path)
    return why if text is None else read(text)


def header_id(text: str) -> str | None:
    """The `id` written in the header, read off its line rather than through the parser.

    Identifier uniqueness and allocation look at every task, the archived ones included,
    and a header that does not parse still holds a number that is spoken for.
    """
    parts = split_header(text)
    if parts is None:
        return None
    match = ID_LINE_RE.search(parts[0])
    return match.group(1) if match else None


def as_date(value) -> date | None:
    """A header value as a date, or None when it is not an ISO date in the calendar."""
    text = str(value)
    if not ISO_DATE_RE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def old_shape(data: dict, contract: dict, path: str | None = None) -> str | None:
    """The refusal for a header that still has the Polish field names, or None when it has none.

    `old_shape` in the contract (before the fourth round of English names, 23.10.2026) maps each
    old header field to its new name in `header_fields` and gives the command that migrates a file
    in `migration` (`{path}` — the file; the placeholder `<file>` stands when the caller has no
    path). A station still on the old code keeps writing the old names, and such a file arrives
    with a merge — so a header with an old name is never read as if it were new (its group, creator
    and budget would be read as absent) and never passed over: it is a problem of the task, named
    with the command, and the task stays out of the index until it is migrated. A contract without
    the key keeps no old names, and nothing is refused.
    """
    shape = contract.get("old_shape") or {}
    fields = shape.get("header_fields") or {}
    found = [(old, new) for old, new in fields.items() if old in data]
    if not found:
        return None
    names = ", ".join(f"`{old}` (now `{new}`)" for old, new in found)
    command = str(shape.get("migration") or "").replace("{path}", path or "<file>")
    return f"old shape — header field {names}" + (f"; migrate it: {command}" if command else "")


# --- the task contract ------------------------------------------------------------------------


class ContractError(Exception):
    """The task contract cannot be used: a key in a shape the tools do not know, a file that is
    not a YAML mapping, or a field validator that will not load, refused its settings or failed
    on a value. Not a problem of one task — the caller stops (the generator with code 2, the
    reservation with a refusal, the linter with one ERROR `task-contract`).

    `problems` holds every sentence; the text of the exception is them joined with `; `."""

    def __init__(self, problems):
        self.problems = [problems] if isinstance(problems, str) else [str(p) for p in problems]
        super().__init__("; ".join(self.problems))


# Where load_contract() puts the validator objects of `field_validators`, one per field. A
# contract read as raw YAML has no such key, and problems() refuses to judge with it rather
# than skip the validators: two readings of one registry would disagree on what is valid.
VALIDATORS_KEY = "_field_validators"

# The fields the header rules below already judge; a validator from the contract is not let
# onto them, so two rules never answer for one field. The contract's own `required_fields`
# and `forbidden_fields` join these when the shape is checked.
CHECKED_FIELDS = ("id", "title", "owner", "status", "priority", *DATE_FIELDS,
                  "executor", "blocked_by", "repeat", "stage")
VALIDATOR_KEYS = ("module", "function", "settings", "contract_check")


def load_contract(path, root) -> dict:
    """The task contract at `path`, its shape checked, its field validators set up for the
    repository at `root` — the one way every tool reads the contract.

    Keys the foundation does not know (an instance's own settings) are kept as they are. A file
    that cannot be read raises its OSError, so each caller keeps its own words for a missing
    contract; YAML that does not parse, a file that is no mapping and every problem
    contract_problems() finds raise ContractError. An empty file is an empty contract.

    The validators are not imported here: each module is imported at the first check of a
    header (problems()) or when a tool asks for it (load_validators()), relative to `root`.
    """
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        data = yaml.load(text, Loader=_BASE_LOADER)
    except yaml.MarkedYAMLError as exc:
        where = f"line {exc.problem_mark.line + 1}: " if exc.problem_mark else ""
        raise ContractError(f"the task contract does not parse — {where}{exc.problem or exc.context}") from None
    except (yaml.YAMLError, ValueError) as exc:
        first = str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__
        raise ContractError(f"the task contract does not parse — {first}") from None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ContractError("the task contract is not a mapping of keys")
    found = contract_problems(data)
    if found:
        raise ContractError(found)
    data[VALIDATORS_KEY] = {
        str(field): FieldValidator(str(field), root, spec, data.get(spec["settings"]))
        for field, spec in (data.get("field_validators") or {}).items()
    }
    return data


def contract_problems(contract: dict) -> list[str]:
    """Every problem in the shape of the keys a repository built on the foundation may set —
    empty when there is none. No key is demanded: an absent key, or one set to null, is the
    foundation's default. One rule per key in CONTRACT_KEY_RULES; the label rules stay with
    the generator (regen.configure), which is the one tool that writes labels.

    Called by load_contract(); a tool that needs only the shape (the synchronisation's
    renumbering) calls this alone."""
    found: list[str] = []
    for key, rule in CONTRACT_KEY_RULES.items():
        value = contract.get(key)
        if value is None:
            continue
        found += rule(value, contract)
    return found


def _is_name_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)


def _repeats_problems(value, contract: dict) -> list[str]:
    """`repeats` — the cadences the contract allows in `repeat`, each one of REPEAT_MONTHS."""
    allowed = list(REPEAT_MONTHS)
    if not isinstance(value, list):
        return [f"`repeats` must be a list of cadences, each one of {allowed}"]
    return [f"`repeats`: `{item}` is not one of {allowed}" for item in value if item not in REPEAT_MONTHS]


def _stages_problems(value, contract: dict) -> list[str]:
    """`stages` — the names a task's `stage` may hold: a list of at least one non-empty name."""
    if not _is_name_list(value) or not value:
        return ["`stages` must be a list of at least one stage name, each a non-empty text"]
    return []


def _module_path(raw) -> str | None:
    """A validator module's path, `/`-separated and without `.` segments — or None when it is
    not a relative path inside the repository: absolute (`/x.py`), on a drive (`C:x.py`), on
    a network share (`\\\\server\\x.py`), climbing out (`a\\..\\..\\x.py`), or empty."""
    if not isinstance(raw, str):
        return None
    written = raw.strip().replace("\\", "/")
    if not written or written.startswith("/") or re.match(r"[A-Za-z]:", written):
        return None
    parts = [part for part in written.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def _is_identifier(value) -> bool:
    return isinstance(value, str) and value.isidentifier() and not keyword.iskeyword(value)


def _field_validators_problems(value, contract: dict) -> list[str]:
    """`field_validators` — header field → {module, function, settings, contract_check?}.

    `module` is a path from the repository's root (its existence is not checked here: the
    module is imported at the first check); `function` and `contract_check` are Python names;
    `settings` names a key the contract has, whose value the functions get. A validator may
    not sit on a field the header rules already judge."""
    if not isinstance(value, dict):
        return ["`field_validators` must be a mapping of a header field to its validator"]
    checked = set(CHECKED_FIELDS) | set(contract.get("required_fields") or []) \
        | set(contract.get("forbidden_fields") or {})
    found: list[str] = []
    for field, spec in value.items():
        where = f"`field_validators.{field}`"
        if not isinstance(field, str) or not field.strip():
            found.append(f"{where}: the field must be a header field's name")
            continue
        if field in checked:
            found.append(f"{where}: `{field}` is judged by the task header rules themselves "
                         "— a validator cannot be set on it")
        if not isinstance(spec, dict):
            found.append(f"{where} must be a mapping with `module`, `function` and `settings`")
            continue
        for key in spec:
            if key not in VALIDATOR_KEYS:
                found.append(f"{where}: unknown key `{key}` — only {list(VALIDATOR_KEYS)}")
        for key in ("module", "function", "settings"):
            if spec.get(key) in (None, ""):
                found.append(f"{where}: `{key}` is missing")
        module = spec.get("module")
        if module not in (None, "") and _module_path(module) is None:
            found.append(f"{where}.module: `{module}` is not a path inside the repository — "
                         "relative to its root, with no `..`, no drive and no network share")
        for key in ("function", "contract_check"):
            name = spec.get(key)
            if name not in (None, "") and not _is_identifier(name):
                found.append(f"{where}.{key}: `{name}` is not a Python name")
        settings = spec.get("settings")
        if settings not in (None, "") and (not isinstance(settings, str) or settings not in contract):
            found.append(f"{where}.settings: the contract has no key `{settings}`")
    return found


# The two switches of `id_allocation` (D1): `branches` — other branches and the HEADs of other
# worktrees, read by default; `worktrees` — task files on the disk of other worktrees, not read by
# default. tools/tasks/id_alloc.py `taken_ids` reads them.
ALLOCATION_SWITCHES = ("branches", "worktrees")


def _id_allocation_problems(value, contract: dict) -> list[str]:
    """`id_allocation` — which sources a new number is checked against: a mapping with
    `branches` and `worktrees`, each true or false. A misspelt switch is refused, not read as
    absent: it would leave on what the repository meant to turn off."""
    if not isinstance(value, dict):
        return [f"`id_allocation` must be a mapping with {list(ALLOCATION_SWITCHES)}, each true or false"]
    found: list[str] = []
    for key, switch in value.items():
        if key not in ALLOCATION_SWITCHES:
            found.append(f"`id_allocation`: unknown key `{key}` — only {list(ALLOCATION_SWITCHES)}")
        elif not isinstance(switch, bool):
            found.append(f"`id_allocation.{key}` must be true or false, not `{switch}`")
    return found


ACTIVITY_KEYS = ("skip_merges", "housekeeping_scopes")


def _activity_problems(value, contract: dict) -> list[str]:
    """`activity` — which commits are no move of an entity (regen_today.is_move): `skip_merges`,
    true or false, and `housekeeping_scopes`, a list of commit scopes, each a non-empty text.
    Either may be left out or set to null."""
    if not isinstance(value, dict):
        return [f"`activity` must be a mapping with `skip_merges` and `housekeeping_scopes`, not `{value}`"]
    found = [f"`activity`: unknown key `{key}` — only {list(ACTIVITY_KEYS)}"
             for key in value if key not in ACTIVITY_KEYS]
    skip = value.get("skip_merges")
    if skip is not None and not isinstance(skip, bool):
        found.append(f"`activity.skip_merges` must be true or false, not `{skip}`")
    scopes = value.get("housekeeping_scopes")
    if scopes is not None and not _is_name_list(scopes):
        found.append("`activity.housekeeping_scopes` must be a list of commit scopes, each a non-empty text")
    return found


def _board_row_statuses_problems(value, contract: dict) -> list[str]:
    """`board_row_statuses` — the live states whose tasks get a full row on an entity's board: a
    non-empty list of states, none twice, each one of `live_statuses` (when the contract lists
    them; without the list only the shape is checked — the generator demands the list anyway)."""
    if not _is_name_list(value) or not value:
        return ["`board_row_statuses` must be a list of at least one task state, each a non-empty text"]
    found = [f"`board_row_statuses`: `{state}` is listed twice"
             for state in sorted({s for s in value if value.count(s) > 1})]
    live = contract.get("live_statuses")
    if isinstance(live, list):
        found += [f"`board_row_statuses`: `{state}` is not one of the live states {live}"
                  for state in value if state not in live]
    return found


# `due_without_start` (D6): what the report does with a task that has a due date ahead and no
# start — it waits for its day (the default), or it is current at once.
DUE_WITHOUT_START = ("waits", "current")


def _due_without_start_problems(value, contract: dict) -> list[str]:
    if not isinstance(value, str) or value not in DUE_WITHOUT_START:
        return [f"`due_without_start` must be one of {list(DUE_WITHOUT_START)}"]
    return []


# `status_columns` (D6): the cells of a board's 🔴 row, numbered from zero — the mark's, the
# topic's and the waited-on party's.
STATUS_COLUMNS = ("state", "topic", "waiting_on")


def _cell_number(value) -> bool:
    """A whole number ≥ 0 — and not a truth value, which YAML's `true` would otherwise pass as 1."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _status_columns_problems(value, contract: dict) -> list[str]:
    keys = list(STATUS_COLUMNS)
    if not isinstance(value, dict) or set(value) != set(STATUS_COLUMNS):
        return [f"`status_columns` must be a mapping of exactly the keys {keys} to cell numbers"]
    bad = [key for key in STATUS_COLUMNS if not _cell_number(value[key])]
    if bad:
        return [f"`status_columns`: {', '.join(f'`{k}`' for k in bad)} must be a whole number ≥ 0 "
                "(the cell, counted from zero between the outer `|`)"]
    return []


def _status_cell_max_chars_problems(value, contract: dict) -> list[str]:
    """A whole number ≥ 0 (0 is no limit), set only beside `status_columns` — the cut belongs to
    the one rule of a 🔴 row, which exists only with the columns."""
    if not _cell_number(value):
        return ["`status_cell_max_chars` must be a whole number ≥ 0 (0 is no limit)"]
    if contract.get("status_columns") is None:
        return ["`status_cell_max_chars` is set without `status_columns` — the cut applies only to a "
                "row read by the columns the contract names"]
    return []


# The shape rule of each key a repository may set, `rule(value, contract) -> [problem, ...]`,
# called only for a key that is present and not null. One line per key, so the rules of
# different keys are written without touching each other.
# `successor` (change skille-fundamentu-dla-instancji, D1): how the successor of a recurring task
# is named — `cycle`, the predecessor's name with the cycle's suffix (the default), or `plain`, the
# predecessor's name as it is — and which further fields it starts empty, beside `start`, `closed`
# and `blocked_by` (successor.RESET_EMPTY). `due` is computed and `repeat` carries the series, so
# neither may be reset.
SUCCESSOR_NAMES = ("cycle", "plain")
SUCCESSOR_KEYS = ("name", "reset")
SUCCESSOR_NOT_RESET = ("due", "repeat")


def _successor_problems(value, contract: dict) -> list[str]:
    """`successor` — {name: cycle|plain, reset: [field, …]}. A field in `reset` must be one the
    contract lets a task carry and nobody requires: an optional field, or a field a validator of
    the contract judges (`field_validators`)."""
    if not isinstance(value, dict):
        return [f"`successor` must be a mapping with {list(SUCCESSOR_KEYS)}, not `{value}`"]
    found = [f"`successor`: unknown key `{key}` — only {list(SUCCESSOR_KEYS)}"
             for key in value if key not in SUCCESSOR_KEYS]
    name = value.get("name")
    if name is not None and name not in SUCCESSOR_NAMES:
        found.append(f"`successor.name` must be one of {list(SUCCESSOR_NAMES)}, not `{name}`")
    reset = value.get("reset")
    if reset is None:
        return found
    if not _is_name_list(reset):
        return found + ["`successor.reset` must be a list of header fields, each a non-empty text"]
    allowed = set(contract.get("optional_fields") or []) | set(contract.get("field_validators") or {})
    for field_name in reset:
        if field_name in SUCCESSOR_NOT_RESET:
            found.append(f"`successor.reset`: `{field_name}` cannot be reset — "
                         + ("the successor's `due` is computed" if field_name == "due"
                            else "`repeat` carries the series"))
        elif field_name not in allowed:
            found.append(f"`successor.reset`: `{field_name}` is not an optional field of the contract "
                         "nor a field of `field_validators`")
    return found


def successor_settings(contract: dict) -> tuple[str, tuple[str, ...]]:
    """(name, reset) of the contract's `successor`, the defaults filled in: ("cycle", ()) without the key."""
    value = contract.get("successor") or {}
    return str(value.get("name") or "cycle"), tuple(value.get("reset") or ())


# `instance_tools` (D2): the tools of the deployment the foundation's skills call by role —
# `reminders` (the calendar step) and `session_material` (the close ritual's material). A role
# the foundation does not know is no fault: a deployment may keep others there.
INSTANCE_TOOL_ROLES = ("reminders", "session_material")


def _instance_tools_problems(value, contract: dict) -> list[str]:
    """`instance_tools` — role → a path from the repository's root, inside it. Whether the file
    exists is not checked here: the step that calls it says so when it runs."""
    if not isinstance(value, dict):
        return [f"`instance_tools` must be a mapping of a role to a tool's path, not `{value}`"]
    return [f"`instance_tools.{role}`: `{path}` is not a path inside the repository"
            for role, path in value.items() if _module_path(path) is None]


def instance_tool(contract: dict, role: str) -> str | None:
    """The path `instance_tools` gives for `role`, `/`-separated — None when it names none."""
    value = contract.get("instance_tools")
    if not isinstance(value, dict):
        return None
    return _module_path(value.get(role))


CONTRACT_KEY_RULES = {
    "id_allocation": _id_allocation_problems,  # D1 — the number allocation
    "activity": _activity_problems,         # D2 — an entity's last activity
    "repeats": _repeats_problems,           # D3
    "stages": _stages_problems,             # D3
    "field_validators": _field_validators_problems,  # D4
    "board_row_statuses": _board_row_statuses_problems,  # D5 — the rows of a board's AUTO section
    "due_without_start": _due_without_start_problems,  # D6 — the `/today` report
    "status_columns": _status_columns_problems,                # D6 — the cells of a 🔴 row
    "status_cell_max_chars": _status_cell_max_chars_problems,  # D6
    "successor": _successor_problems,       # skille-fundamentu-dla-instancji D1 — the successor's name and reset
    "instance_tools": _instance_tools_problems,  # skille-fundamentu-dla-instancji D2 — the deployment's tools
}


# One module object per file content, for the life of the process: a long-lived tool (the task
# view, a server) reads the contract many times, and a module is executed once per content.
_VALIDATOR_MODULES: dict[tuple[str, str], object] = {}


def _messages(result, where: str) -> list[str]:
    """What a validator function returned, as messages — a list or tuple of texts and nothing
    else, so a function that forgot its return is not read as "no problem"."""
    if not isinstance(result, (list, tuple)) or not all(isinstance(m, str) for m in result):
        raise ContractError(f"{where} returned {type(result).__name__}, not a list of messages")
    return list(result)


class FieldValidator:
    """The validator of one header field, from `field_validators` — the module, its function,
    its optional `contract_check` and the value of the contract key named in `settings`.

    The module is imported at the first check, never when the contract is read: tools that read
    the contract only for the layout or the labels run no code of the instance. `contract_check`
    is called once, at that import. Every failure — no file, no function, an exception at the
    import or in a function, a message from `contract_check`, a return that is not a list of
    messages — is a ContractError naming the field, the module and the function; a failed import
    raises the same error again at every later check."""

    def __init__(self, field: str, root, spec: dict, settings):
        self.field = field
        self.root = Path(root) if root is not None else Path.cwd()
        self.module = _module_path(spec["module"])
        self.function = str(spec["function"])
        self.contract_check = str(spec["contract_check"]) if spec.get("contract_check") else None
        self.settings_key = str(spec["settings"])
        self.settings = settings
        self._callable = None
        self._failure: ContractError | None = None

    def __repr__(self) -> str:
        return f"FieldValidator({self.field!r}, {self.module!r}, {self.function!r})"

    # The validator belongs to the contract it was made for; a copy of the contract shares it.
    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    @property
    def where(self) -> str:
        return f"`field_validators.{self.field}` ({self.module})"

    def load(self) -> None:
        """Import the module and run `contract_check`, once; raise ContractError when either fails."""
        if self._callable is not None:
            return
        if self._failure is not None:
            raise self._failure
        try:
            module = self._import()
            function = getattr(module, self.function, None)
            if not callable(function):
                raise ContractError(f"{self.where}: the module has no function `{self.function}`")
            if self.contract_check:
                check = getattr(module, self.contract_check, None)
                if not callable(check):
                    raise ContractError(f"{self.where}: the module has no function `{self.contract_check}`")
                what = f"{self.where}: `{self.contract_check}`"
                try:
                    result = check(self.settings)
                except Exception as exc:  # noqa: BLE001 — the instance's code; named, never a traceback
                    raise ContractError(f"{what} failed on `{self.settings_key}` — "
                                        f"{exc.__class__.__name__}: {exc}") from None
                refused = _messages(result, what)
                if refused:
                    raise ContractError([f"{what}: {message}" for message in refused])
        except ContractError as exc:
            self._failure = exc
            raise
        self._callable = function

    def _import(self):
        path = Path(os.path.abspath(self.root / self.module))
        try:
            source = path.read_bytes()
        except OSError as exc:
            raise ContractError(f"{self.where}: the module cannot be read "
                                f"({exc.__class__.__name__})") from None
        key = (str(path), hashlib.sha256(source).hexdigest())
        module = _VALIDATOR_MODULES.get(key)
        if module is not None:
            return module
        # A private name, never the module's own: an instance's `remind.py` must not stand in
        # for a module of the same name that some tool imports.
        name = "_task_header_field_validator_" + hashlib.sha256("\0".join(key).encode("utf-8")).hexdigest()[:16]
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            # The bytes just hashed, compiled here: no `__pycache__` written beside the module
            # (the generator imports it from a snapshot of the commit), no stale bytecode read.
            exec(compile(source, str(path), "exec"), module.__dict__)
        except Exception as exc:  # noqa: BLE001 — the instance's code; named, never a traceback
            sys.modules.pop(name, None)
            raise ContractError(f"{self.where}: the module fails on import — "
                                f"{exc.__class__.__name__}: {exc}") from None
        _VALIDATOR_MODULES[key] = module
        return module

    def check(self, value) -> list[str]:
        """The messages `function(value, settings)` returns for one header value."""
        self.load()
        what = f"{self.where}: `{self.function}`"
        try:
            result = self._callable(value, self.settings)
        except Exception as exc:  # noqa: BLE001 — the instance's code; named, never a traceback
            raise ContractError(f"{what} failed on `{self.field}: {value}` — "
                                f"{exc.__class__.__name__}: {exc}") from None
        return _messages(result, what)


def validators(contract: dict) -> dict:
    """The contract's field validators, field → FieldValidator. Raises ContractError for a
    contract that names validators but was not read through load_contract()."""
    found = contract.get(VALIDATORS_KEY)
    if found is None:
        if contract.get("field_validators"):
            raise ContractError("the contract has `field_validators` but was read as plain YAML — "
                                "read it through task_header.load_contract(), which sets the validators up")
        return {}
    return found


def load_validators(contract: dict) -> None:
    """Import every field validator of the contract now, and run its `contract_check` — for a
    tool that must see a broken validator even when no task carries its field (the linter, at
    the start of its run). Raises ContractError."""
    for validator in validators(contract).values():
        validator.load()


def _blank(value) -> bool:
    """An empty value is no value: a field left as `repeat:` is a task with no cadence."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict)):
        return not value
    return False


def problems(data: dict, contract: dict, path: str | None = None) -> list[tuple[str, str]]:
    """Every problem in a task header, as (kind, message) — empty when the task is valid.

    `contract` is the task contract (schema.yaml): `required_fields`, `id_prefix`,
    `owners`, `statuses`, `priorities`, `executors` and `forbidden_fields` are read from it.
    A task with any problem is left out of the index, so the linter reports each of these as
    an error in exactly these words — what the generator refuses and what the linter flags
    cannot drift apart. A header with a field named in the contract's `old_shape` is refused first
    (`old_shape()` above); `path`, when the caller has one, goes into its migration command.

    Three rules follow keys a contract may carry, and none applies without its key: `repeats`
    (the cadences `repeat` may hold, on every task, a closed one too), `stages` (the names
    `stage` may hold, on a task that is not `done`) and `field_validators` (a module of the
    repository judges the value of a field; what it returns are problems of that field). A
    validator that will not load or fails raises ContractError — the contract is broken, not
    the task — and so does a contract with `field_validators` read as plain YAML.
    """
    found: list[tuple[str, str]] = []

    def add(message: str, kind: str = HEADER) -> None:
        found.append((kind, message))

    # First, before any rule: a broken validator is a broken contract whatever this task holds,
    # so every tool that judges a header stops on it at the same place.
    field_validators = validators(contract)
    for validator in field_validators.values():
        validator.load()

    refusal = old_shape(data, contract, path)
    if refusal:
        add(refusal)
    for field in contract["required_fields"]:
        if not data.get(field):
            add(f"required field `{field}` is missing")
    prefix = contract.get("id_prefix")
    if data.get("id") and not id_re(prefix).match(str(data["id"])):
        shapes = (f"`{prefix}-<number>` or " if prefix else "") + "`<entity prefix>-NNNN`"
        add(f"`id: {data['id']}` does not match {shapes}")
    for field, key in (("owner", "owners"), ("status", "statuses"), ("priority", "priorities")):
        allowed = list(contract[key])
        if data.get(field) and data[field] not in allowed:
            add(f"`{field}: {data[field]}` is not one of {allowed}")
    # `executor` names the system the owner gave the work to (the software factory, say); the
    # owner stays the person who answers for the result. Optional, and its values come from the
    # contract's `executors` only — a contract with an empty list or no list allows none, so a
    # repository that runs no executor refuses the field instead of indexing a name nobody reads.
    # An empty value is no executor: clearing it is how an executor hands the task back.
    executor = data.get("executor")
    if executor:
        allowed = list(contract.get("executors") or [])
        if executor not in allowed:
            add(f"`executor: {executor}` is not one of {allowed}"
                + ("" if allowed else " — the contract's `executors` lists none"))
    if data.get("status") == "blocked" and not data.get("blocked_by"):
        add("`status: blocked` without `blocked_by` — name who we wait on")
    if data.get("status") == "done" and not data.get("closed"):
        add("`status: done` without a date in `closed`")
    for field, reason in (contract.get("forbidden_fields") or {}).items():
        if field in data:
            add(f"field `{field}` does not belong in a task — {reason}")
    for field in DATE_FIELDS:
        value = data.get(field)
        if not value:
            continue
        if not ISO_DATE_RE.fullmatch(str(value)):
            add(f"`{field}: {value}` is not an ISO date (YYYY-MM-DD)")
        elif as_date(value) is None:
            add(f"`{field}: {value}` is not a date in the calendar")
    # A window nobody can ever be inside is a typo, not a plan. Judged only between two real
    # dates: a date that is not one has already been named above.
    start, due = as_date(data.get("start")), as_date(data.get("due"))
    if start and due and start > due:
        add(f"`start: {data['start']}` is later than `due: {data['due']}` — the window closes "
            "before it opens", WINDOW)
    # A cadence the closing pass cannot continue is refused on every task, a closed one too:
    # it is the closed task the successor is made from.
    repeats = contract.get("repeats")
    if repeats is not None and not _blank(data.get("repeat")) and data["repeat"] not in list(repeats):
        add(f"`repeat: {data['repeat']}` is not one of {list(repeats)}")
    # A closed task keeps the stage it had: a list of stages changed later does not turn the
    # archive into errors.
    stages = contract.get("stages")
    if (stages is not None and data.get("status") != "done" and not _blank(data.get("stage"))
            and data["stage"] not in list(stages)):
        add(f"`stage: {data['stage']}` is not one of {list(stages)}")
    # A field the instance's own module judges: what it returns are problems of that field. An
    # empty value is no value — the function is not called.
    for field, validator in field_validators.items():
        value = data.get(field)
        if _blank(value):
            continue
        for message in validator.check(value):
            add(f"`{field}`: {message}")
    return found
