"""The onboarding tool's inputs: its configuration, the check files of every layer, the skills
of the repository, the departments and the station's person — read, and checked for shape.

Nothing here runs a probe and nothing here writes. Every path that depends on the deployment
comes from the configuration (`config.yaml`) or from the task contract it names; the code holds
only the shape of the files and the folder name the placement rules give a layer's checks
(`<company>/onboarding/*.yaml`, `<department>/onboarding/*.yaml`).
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent

CONFIG_SCHEMA = "onboarding-config/1"
CHECKS_SCHEMA = "onboarding-checks/1"
# The key these files had before the fourth round of English names (23.10.2026). The tool reads the new name
# alone; a file that still has the old one — a station on the old code writes them — is reported with the command that
# migrates it (`old_shape.migration` in the configuration, `{path}` is the file) and refused: never read as if it were
# new, never passed over.
OLD_KEYS = {"schemat": "schema"}
OLD_SHAPE_FALLBACK = "see tools/onboarding/README.md, *A file in the old shape*"
# Where a repository keeps its deployment's configuration of this tool, relative to the root;
# when it has none, the configuration beside this file is used.
DEFAULT_CONFIG = Path("tools") / "onboarding" / "config.yaml"
# The folder of a company's or a department's check files — one file per onboarding block,
# read in the order of file names (placement rules: "department onboarding").
LAYER_DIR = "onboarding"
LAYER_GLOB = "*.yaml"

SCOPES = ("station", "person", "organization")
LAYER_FOUNDATION, LAYER_COMPANY, LAYER_DEPARTMENT, LAYER_EXTRA = "foundation", "company", "department", "extra"

CONFIG_KEYS = {
    "schema", "task_contract", "layout", "people_registry", "unset_marker", "state_dir",
    "skill_sources", "timeout_seconds", "hook_timeout_seconds", "commands",
    # optional: the foundation's check file, relative to the root; default: checks.yaml beside this file
    "foundation_checks",
    # optional: the session-start hook and the skip of setup for one session (`session`, `skip-session`)
    "session",
    # optional: the placement tool, relative to the root — needed by the `placement_home` probe
    "placement",
    # optional: `migration` — the command that migrates a file in the old shape (`{path}` is the file)
    "old_shape",
}
CONFIG_REQUIRED = ("schema", "task_contract", "layout", "people_registry", "state_dir", "skill_sources", "commands")

FILE_KEYS = {"schema", "description", "department", "checks"}
CHECK_KEYS = {"id", "scope", "step", "what", "effect", "fix", "blocks", "informs", "slow", "person_action",
              "unblocked_by", "probe"}
CHECK_REQUIRED = ("id", "scope", "step", "what", "effect", "fix", "probe")
# The marks a person can leave on a check. None of them lets a blocked skill start — unless the check's
# own `unblocked_by` lists it: the exception of one check, written in its entry and nowhere else.
MARKS = ("skipped", "declined", "dont_know", "deferred")

ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
STEP_RE = re.compile(r"^(setup|onboarding:[a-z0-9][a-z0-9_-]*|box:[A-Za-z0-9_][A-Za-z0-9_-]*)$")
SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
PLACEHOLDERS = ("root", "company", "department", "person", "people_registry", "task_contract")

# The closed list of probe kinds: the fields each may carry and the ones it must.
PROBE_FIELDS: dict[str, tuple[set[str], tuple[str, ...]]] = {
    "command": ({"run", "argv", "ok", "person", "missing", "json", "equals", "empty", "nonempty",
                 "stdout_empty"}, ()),
    "file": ({"path", "min_bytes"}, ("path",)),
    "glob": ({"pattern", "min"}, ("pattern",)),
    "record": ({"pattern", "where", "min"}, ("pattern", "where")),
    "yaml_value": ({"path", "key", "equals", "not_equals", "nonempty", "absent", "present", "contains"},
                   ("path", "key")),
    "person_field": ({"field", "present", "nonempty"}, ("field",)),
    "git_identity": (set(), ()),
    "git_hooks": ({"hooks"}, ("hooks",)),
    "skill_links": ({"dir"}, ("dir",)),
    "mcp_station": ({"run", "settings"}, ("run",)),
    "sqlite_fts5": (set(), ()),
    "env_present": ({"file", "name"}, ("file", "name")),
    "company": ({"file"}, ("file",)),
    "placement_home": ({"home", "min", "where"}, ("home",)),
}
YAML_CONDITIONS = ("equals", "not_equals", "nonempty", "absent", "present", "contains")
FLAG_CONDITIONS = ("nonempty", "absent", "present")
JSON_CONDITIONS = ("equals", "empty", "nonempty")
PERSON_FIELD_CONDITIONS = ("present", "nonempty")

# --- the `session` section: the session-start hook and the skip of setup for one session ------------------
SESSION_KEYS = {"setup_skill", "setup_aliases", "onboarding_skill", "skip_file", "cache_file", "cache_minutes",
                "station_cache_minutes", "max_lines", "ledger", "messages"}
SESSION_REQUIRED = ("skip_file", "cache_file")
SESSION_DEFAULTS = {"setup_skill": "sa-onboarding-setup", "setup_aliases": [], "onboarding_skill": "sa-onboarding",
                    "cache_minutes": 10, "station_cache_minutes": 60, "max_lines": 8}
LEDGER_KEYS = {"command", "entry"}
# What a ledger entry's text fields may name: filled when `skip-session` writes the entry.
LEDGER_PLACEHOLDERS = ("session", "person", "station", "reason", "gaps")
# Every message may name these; a message's own list adds the rest.
MESSAGE_COMMON = ("setup_skill", "onboarding_skill", "session", "script")
# The messages the hook puts before the agent: name -> (the neutral default, the placeholders of its own).
# A deployment writes its own text, in its own language, under `session.messages` in the configuration.
MESSAGES: dict[str, tuple[str, tuple[str, ...]]] = {
    "block": (
        "**Onboarding — setup first.** Setup is not finished on this station. Missing:\n{items}\n"
        "Before anything else, tell the person in your first answer that setup comes first and what each gap "
        "breaks, and offer `/{setup_skill}`. Take on no other work. Exception: the person explicitly says they "
        "skip setup for now — run `tools/py {script} skip-session --session {session} --reason \"<one short "
        "line, in your words>\"` and work normally until the session ends.",
        ("items", "count")),
    "reminder": (
        "Onboarding: setup still unfinished (gaps: {count}) — setup first, unless the person explicitly skips it.",
        ("count",)),
    "skipped": (
        "Onboarding: setup skipped in this session on the person's word (gaps: {count}) — do not return to it "
        "until the session ends.",
        ("count",)),
    "suggest": (
        "**Onboarding — gaps to fill.**\n{items}\nIn your first answer offer in one sentence "
        "`/{onboarding_skill}` (the blocks of the foundation and the company) or `/{onboarding_skill} "
        "<DEPARTMENT>` (a box); do not hold up the work. The full list: `tools/py {script} gaps`.",
        ("items", "count")),
    "item_setup": ("- `{id}`: {what} Breaks: {effect}", ("id", "what", "effect", "fix", "state")),
    "item_block": ("- block `{name}` — gaps: {count}", ("name", "count")),
    "item_box": ("- box `{name}` — gaps: {count} (`/{onboarding_skill} {name}`)", ("name", "count")),
    "more": ("- and {count} more", ("count",)),
    "marked": ("Marked by the person (skipped, declined, \"don't know\", deferred) and not shown: {count}.",
               ("count",)),
}


def old_shape_error(path: str, found: list[str], migration: str | None, place: str = "") -> str:
    """The line for a file that still has an old key: where, which key and what it is now, and the command."""
    keys = ", ".join(f"`{key}` (now `{OLD_KEYS[key]}`)" for key in found)
    command = (migration or OLD_SHAPE_FALLBACK).replace("{path}", path)
    return f"{path}{': ' + place if place else ''}: old shape — key {keys}; migrate it: {command}"


class ConfigError(Exception):
    """The configuration or a check file cannot be used; `errors` lists what is wrong."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class Config:
    path: Path
    root: Path
    task_contract: str
    layout: list[str]
    people_registry: str
    unset_marker: str
    state_dir: str
    skill_sources: list[str]
    timeout: float
    hook_timeout: float
    commands: dict[str, list[str]]
    foundation_checks: Path
    session: object = None       # the raw `session` section; read with load_session()
    placement: str | None = None  # the placement tool, relative to the root
    old_shape_migration: str = ""  # the command that migrates a file in the old shape; `{path}` is the file

    def at(self, value: str | Path) -> Path:
        """A path of the configuration, resolved against the root (an absolute one stays as it is)."""
        return self.root / value


@dataclass
class Check:
    id: str
    scope: str
    step: str
    what: str
    effect: str
    fix: str
    blocks: list[str]
    slow: bool
    person_action: bool
    probe: dict
    layer: str                  # foundation | company | department | extra
    source: Path
    department: str | None = None       # the department's name, for a department's (or an extra) file
    department_dir: str | None = None   # its folder, relative to the root — the `{department}` value
    unblocked_by: list[str] = field(default_factory=list)   # marks that let the blocked skills start anyway
    informs: list[str] = field(default_factory=list)        # skills told of the gap when they start

    @property
    def layer_label(self) -> str:
        return f"{self.layer}:{self.department}" if self.department else self.layer

    @property
    def block(self) -> str | None:
        """The onboarding block the check belongs to: the one its `onboarding:<block>` step names, or — for a
        box's check (`box:<DEPARTMENT>`) — the block its file is named after, one file per block. A `setup`
        check belongs to no block."""
        if self.step.startswith("onboarding:"):
            return self.step.split(":", 1)[1]
        if self.step.startswith("box:"):
            return self.source.stem
        return None


@dataclass
class Layout:
    company: str | None                       # the company folder, relative to the root; None: none declared
    departments: dict[str, str]               # name -> folder relative to the root, in the layout's order
    warnings: list[str] = field(default_factory=list)
    module_dir: Path | None = None            # where the layout module lies — its sibling reads the station


@dataclass
class Loaded:
    checks: list[Check]
    files: list[Path]
    errors: list[str]


# --- small readers ---------------------------------------------------------------------------------------


# The C loader when the station's PyYAML has it: the pure-Python one takes seconds over a repository's files.
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
NAME_LINE = re.compile(r"^name:[ \t]*(.*?)[ \t]*$", re.MULTILINE)


def rel(root: Path, path: Path) -> str:
    path = Path(path)
    for base, target in ((root, path), (root.resolve(), path.resolve())):
        try:
            return target.relative_to(base).as_posix()
        except ValueError:
            continue
    return path.as_posix()


def load_yaml_text(text: str):
    return yaml.load(text, Loader=LOADER)  # noqa: S506 — a safe loader, C or Python


def read_yaml(path: Path):
    return load_yaml_text(Path(path).read_text(encoding="utf-8"))


def frontmatter(text: str):
    """The YAML header of a Markdown file, or None when it has none."""
    if not text.startswith("---"):
        return None
    lines = text.splitlines()
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return load_yaml_text("\n".join(lines[1:i]))
    return None


def find_root(start: Path) -> Path:
    """The working tree's root, or the folder itself outside git."""
    try:
        out = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        pass
    return Path(start).resolve()


# --- configuration -----------------------------------------------------------------------------------------


def default_config(root: Path) -> Path:
    candidate = root / DEFAULT_CONFIG
    return candidate if candidate.is_file() else HERE / "config.yaml"


def _str_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def load_config(root: Path, path: Path | None) -> Config:
    path = Path(path) if path else default_config(root)
    if not path.is_absolute():
        path = (Path.cwd() / path) if (Path.cwd() / path).exists() else root / path
    try:
        data = read_yaml(path)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConfigError([f"{path}: cannot be read ({exc.__class__.__name__}: {exc})"]) from exc
    if not isinstance(data, dict):
        raise ConfigError([f"{path}: not a mapping of fields"])
    where = rel(root, path)
    old_block = data.get("old_shape")
    migration = old_block.get("migration") if isinstance(old_block, dict) else None
    old = [k for k in OLD_KEYS if k in data]
    if old:
        raise ConfigError([old_shape_error(where, old, migration if isinstance(migration, str) else None)])
    errors = [f"{where}: unknown key `{k}`" for k in data if k not in CONFIG_KEYS]
    errors += [f"{where}: required key `{k}` is missing" for k in CONFIG_REQUIRED if k not in data]
    if data.get("schema") not in (None, CONFIG_SCHEMA):
        errors.append(f"{where}: `schema` is `{data.get('schema')}`, expected `{CONFIG_SCHEMA}`")
    if "old_shape" in data and not (isinstance(old_block, dict) and set(old_block) <= {"migration"}
                                    and isinstance(migration, str) and migration):
        errors.append(f"{where}: `old_shape` must be a mapping with `migration`, the command that migrates a file")
    for key in ("task_contract", "people_registry", "state_dir"):
        if key in data and not (isinstance(data[key], str) and data[key]):
            errors.append(f"{where}: `{key}` must be a path")
    if "layout" in data and not _str_list(data["layout"]):
        errors.append(f"{where}: `layout` must be a list: the layout module, then its arguments")
    if "skill_sources" in data and not _str_list(data["skill_sources"]):
        errors.append(f"{where}: `skill_sources` must be a list of folders (globs allowed)")
    commands = data.get("commands") or {}
    if not isinstance(commands, dict):
        errors.append(f"{where}: `commands` must map a name to an argv list")
        commands = {}
    for name, argv in commands.items():
        if not _str_list(argv):
            errors.append(f"{where}: command `{name}` must be a non-empty list of strings")
    for key in ("timeout_seconds", "hook_timeout_seconds"):
        value = data.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0):
            errors.append(f"{where}: `{key}` must be a positive number of seconds")
    if "unset_marker" in data and not isinstance(data["unset_marker"], str):
        errors.append(f"{where}: `unset_marker` must be a string")
    if "placement" in data and not (isinstance(data["placement"], str) and data["placement"]):
        errors.append(f"{where}: `placement` must be the path of the placement tool")
    if errors:
        raise ConfigError(errors)
    foundation = data.get("foundation_checks")
    return Config(
        path=path, root=root,
        task_contract=data["task_contract"],
        layout=list(data["layout"]),
        people_registry=data["people_registry"],
        unset_marker=data.get("unset_marker") or "",
        state_dir=data["state_dir"],
        skill_sources=list(data["skill_sources"]),
        timeout=float(data.get("timeout_seconds") or 20),
        hook_timeout=float(data.get("hook_timeout_seconds") or 3),
        commands={str(k): list(v) for k, v in commands.items()},
        foundation_checks=(root / foundation) if foundation else HERE / "checks.yaml",
        session=data.get("session"),
        placement=data.get("placement"),
        old_shape_migration=migration if isinstance(migration, str) else "",
    )


# --- the session section -----------------------------------------------------------------------------------


@dataclass
class SessionConfig:
    setup_skill: str
    setup_aliases: list[str]
    onboarding_skill: str
    skip_file: str
    cache_file: str
    cache_minutes: float
    max_lines: int
    ledger_command: list[str] | None
    ledger_entry: dict | None
    messages: dict[str, str]
    station_cache_minutes: float = 60   # how long the station remembers a probe's answer (0: never)

    @property
    def setup_entries(self) -> set[str]:
        """The names a prompt opening setup may start with: the setup skill and its old entries."""
        return {self.setup_skill, *self.setup_aliases}


def _placeholder_problems(text: str, allowed) -> list[str]:
    return [f"placeholder `{{{name}}}` is unknown — expected one of {['{' + a + '}' for a in allowed]}"
            for name in dict.fromkeys(PLACEHOLDER_RE.findall(text)) if name not in allowed]


def load_session(config: Config) -> tuple[SessionConfig | None, list[str]]:
    """(the `session` section, the errors in its shape). No section: (None, []) — the session hook then
    stays silent and `skip-session` refuses."""
    raw = config.session
    if raw is None:
        return None, []
    where = f"{rel(config.root, config.path)}: `session`"
    if not isinstance(raw, dict):
        return None, [f"{where} must be a mapping"]
    errors = [f"{where}: unknown key `{k}`" for k in raw if k not in SESSION_KEYS]
    errors += [f"{where}: required key `{k}` is missing" for k in SESSION_REQUIRED if k not in raw]
    values = {**SESSION_DEFAULTS, **raw}
    for key in ("setup_skill", "onboarding_skill"):
        if not (isinstance(values[key], str) and SKILL_NAME_RE.match(values[key])):
            errors.append(f"{where}: `{key}` must be a skill name")
    aliases = values["setup_aliases"]
    if not (isinstance(aliases, list) and all(isinstance(a, str) and SKILL_NAME_RE.match(a) for a in aliases)):
        errors.append(f"{where}: `setup_aliases` must be a list of skill names (the old entries of setup)")
        aliases = []
    for key in SESSION_REQUIRED:
        if key in raw and not (isinstance(raw[key], str) and raw[key]):
            errors.append(f"{where}: `{key}` must be a path")
    minutes = values["cache_minutes"]
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes < 0:
        errors.append(f"{where}: `cache_minutes` must be a number of minutes, 0 or more")
    station_minutes = values["station_cache_minutes"]
    if isinstance(station_minutes, bool) or not isinstance(station_minutes, (int, float)) or station_minutes < 0:
        errors.append(f"{where}: `station_cache_minutes` must be a number of minutes, 0 or more")
    lines = values["max_lines"]
    if isinstance(lines, bool) or not isinstance(lines, int) or lines < 1:
        errors.append(f"{where}: `max_lines` must be a whole number, 1 or more")
    command, entry = None, None
    ledger = values.get("ledger")
    if ledger is not None:
        if not isinstance(ledger, dict):
            errors.append(f"{where}: `ledger` must be a mapping with `command` and `entry`")
        else:
            errors += [f"{where}: `ledger`: unknown key `{k}`" for k in ledger if k not in LEDGER_KEYS]
            command, entry = ledger.get("command"), ledger.get("entry")
            if not _str_list(command):
                errors.append(f"{where}: `ledger.command` must be a non-empty list of strings — the command "
                              "that takes one entry as YAML on its input")
                command = None
            if not (isinstance(entry, dict) and entry
                    and all(isinstance(k, str) and isinstance(v, (str, int, float, bool)) for k, v in entry.items())):
                errors.append(f"{where}: `ledger.entry` must map field names to values")
                entry = None
            else:
                for key, value in entry.items():
                    if isinstance(value, str):
                        errors += [f"{where}: `ledger.entry.{key}`: {p}"
                                   for p in _placeholder_problems(value, LEDGER_PLACEHOLDERS)]
    messages = {name: default for name, (default, _) in MESSAGES.items()}
    given = values.get("messages") or {}
    if not isinstance(given, dict):
        errors.append(f"{where}: `messages` must map a message name to its text")
        given = {}
    for name, text in given.items():
        if name not in MESSAGES:
            errors.append(f"{where}: `messages`: unknown message `{name}` — expected one of {sorted(MESSAGES)}")
        elif not (isinstance(text, str) and text.strip()):
            errors.append(f"{where}: `messages.{name}` must be a non-empty text")
        else:
            allowed = MESSAGE_COMMON + MESSAGES[name][1]
            errors += [f"{where}: `messages.{name}`: {p}" for p in _placeholder_problems(text, allowed)]
            messages[name] = text
    if errors:
        return None, errors
    return SessionConfig(
        setup_skill=values["setup_skill"], setup_aliases=list(aliases), onboarding_skill=values["onboarding_skill"],
        skip_file=raw["skip_file"], cache_file=raw["cache_file"], cache_minutes=float(minutes),
        max_lines=int(lines), ledger_command=list(command) if command else None,
        ledger_entry=dict(entry) if entry else None, messages=messages,
        station_cache_minutes=float(station_minutes),
    ), []


def session_problems(config: Config, skills: dict[str, str]) -> tuple[list[str], list[str]]:
    """(errors, warnings) of the `session` section for `check-config`. A skill it names that the repository
    does not have yet is a warning: the hook names the skill, and the skill may be under construction."""
    session, errors = load_session(config)
    if errors or session is None:
        return errors, []
    where = f"{rel(config.root, config.path)}: `session`"
    if session.ledger_command:
        problem = script_problem(config, session.ledger_command, {"root": str(config.root)})
        if problem:
            errors.append(f"{where}: `ledger.command`: {problem}")
    warnings = [f"{where}: `{key}` names `{name}`, which is no skill of the repository (yet)"
                for key, name in (("setup_skill", session.setup_skill), ("onboarding_skill", session.onboarding_skill))
                if name not in skills]
    return errors, warnings


def load_contract(config: Config) -> dict:
    try:
        data = read_yaml(config.at(config.task_contract))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConfigError([f"{config.task_contract}: the task contract cannot be read ({exc.__class__.__name__})"]) \
            from exc
    if not isinstance(data, dict):
        raise ConfigError([f"{config.task_contract}: the task contract is not a mapping"])
    return data


# --- layout: the company and the departments --------------------------------------------------------------


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def _layout_schema(config: Config) -> str:
    args = config.layout[1:]
    if "--schema" in args:
        i = args.index("--schema")
        if i + 1 < len(args):
            return args[i + 1]
    return config.task_contract


def load_layout(config: Config, contract: dict) -> Layout:
    """The company folder and the departments, from the layout module the configuration names —
    the one reader of the entity layout every tool asks. When it cannot be loaded, the task
    contract is read directly (roots + marker) and a warning says so."""
    root = config.root
    module_path = config.at(config.layout[0])
    schema_rel = _layout_schema(config)
    schema = contract
    if schema_rel != config.task_contract:
        try:
            schema = read_yaml(config.at(schema_rel)) or {}
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise ConfigError([f"{schema_rel}: the layout's contract cannot be read ({exc.__class__.__name__})"]) \
                from exc
    try:
        module = _load_module("_onboarding_layout", module_path)
        lay = module.load(root, schema)
        company = rel(root, lay.company) if getattr(lay, "company", None) is not None else None
        departments = {d.name: rel(root, d.path) for d in lay.departments}
        return Layout(company, departments, module_dir=module_path.parent)
    except ConfigError:
        raise
    except Exception as exc:  # noqa: BLE001 — a broken module falls back to the contract, with a warning
        warning = (f"the layout module {config.layout[0]} could not be used ({exc.__class__.__name__}) — "
                   "departments read from the task contract directly")
    section = schema.get("departments") or {}
    marker = str(section.get("marker") or "box.yaml")
    departments: dict[str, str] = {}
    for droot in section.get("roots") or ():
        base = root / str(droot)
        if not base.is_dir():
            continue
        for p in sorted(base.iterdir(), key=lambda p: p.name):
            if p.is_dir() and not p.name.startswith(("_", ".")) and (p / marker).is_file():
                departments.setdefault(p.name, rel(root, p))
    raw = schema.get("company")
    company = str(raw).strip("/") if isinstance(raw, str) and raw.strip("/") else None
    return Layout(company, departments, [warning], module_dir=module_path.parent)


# --- the station's person ----------------------------------------------------------------------------------

PERSON_ENV = "STATION_PERSON"
PERSON_LINE = re.compile(r"^person:[ \t]*(\S+)[ \t]*$", re.MULTILINE)
# The station's own name: the variable first (a place without the file), then the file's `station:` line.
STATION_ENV = "STATION_NAME"
STATION_LINE = re.compile(r"^station:[ \t]*(\S+)[ \t]*$", re.MULTILINE)
IDENTITY_FILE = "CLAUDE.local.md"


def _station_reader(layout: Layout):
    """The station-identity reader beside the layout module, when it imports cleanly; else None."""
    reader = (layout.module_dir / "station_identity.py") if layout.module_dir else None
    if not (reader and reader.is_file()):
        return None
    try:
        return sys.modules.get("_onboarding_station") or _load_module("_onboarding_station", reader)
    except Exception:  # noqa: BLE001 — a reader that does not import is read around, here
        return None


def _identity_line(root: Path, pattern: re.Pattern) -> str | None:
    try:
        match = pattern.search((root / IDENTITY_FILE).read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return None
    return match.group(1) if match else None


def station_person(root: Path, layout: Layout) -> tuple[str | None, str | None]:
    """(the station's person, where it came from): through the station-identity reader beside the
    layout module when it imports cleanly, else the same order read here — `STATION_PERSON`,
    then the `person:` line of `CLAUDE.local.md` at the root."""
    module = _station_reader(layout)
    if module is not None:
        try:
            path, person = module.find_identity(root)
            if person:
                return person, (rel(root, path) if path else f"${PERSON_ENV}")
            return None, None
        except Exception:  # noqa: BLE001 — outside git, or the reader changed: read the file here
            pass
    value = (os.environ.get(PERSON_ENV) or "").strip()
    if value:
        return value, f"${PERSON_ENV}"
    person = _identity_line(root, PERSON_LINE)
    return (person, IDENTITY_FILE) if person else (None, None)


def station_name(root: Path, layout: Layout) -> tuple[str | None, str | None]:
    """(this station's name, where it came from): `STATION_NAME` first, then the `station:` line of
    `CLAUDE.local.md` — through the station-identity reader when it imports cleanly. A station's marks in a
    person's onboarding state hold only on the station that wrote them; this is the name they are held to."""
    value = (os.environ.get(STATION_ENV) or "").strip()
    if value:
        return value, f"${STATION_ENV}"
    module = _station_reader(layout)
    if module is not None:
        try:
            path, station = module.find_station(root)
            return (station, rel(root, path)) if station else (None, None)
        except Exception:  # noqa: BLE001 — outside git, or the reader changed: read the file here
            pass
    station = _identity_line(root, STATION_LINE)
    return (station, IDENTITY_FILE) if station else (None, None)


def people_entry(config: Config, person: str | None) -> tuple[dict | None, str | None]:
    """(the person's entry in the people registry, an error): the registry is read as YAML — a list
    `people` of entries keyed by `id`."""
    if not person:
        return None, None
    try:
        data = read_yaml(config.at(config.people_registry))
    except FileNotFoundError:
        return None, f"no people registry at {config.people_registry}"
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        return None, f"the people registry cannot be read ({exc.__class__.__name__})"
    people = data.get("people") if isinstance(data, dict) else None
    if not isinstance(people, list):
        return None, f"{config.people_registry} has no list `people`"
    for entry in people:
        if isinstance(entry, dict) and str(entry.get("id")) == person:
            return entry, None
    return None, None


# --- skills ------------------------------------------------------------------------------------------------


def skill_name(folder: Path) -> str:
    """A skill's name: the `name` line of its SKILL.md header, else its folder's name. The line is read, not
    the whole header parsed — a repository has dozens of skills and this runs on every call."""
    try:
        text = (folder / "SKILL.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return folder.name
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return folder.name
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    match = NAME_LINE.search("\n".join(lines[1:end])) if end else None
    name = match.group(1).strip().strip("'\"") if match else ""
    return name or folder.name


def discover_skills(config: Config) -> dict[str, str]:
    """Every skill in the configured sources: name -> folder relative to the root."""
    import glob as globmod
    found: dict[str, str] = {}
    for source in config.skill_sources:
        for base in sorted(globmod.glob(str(config.root / source))):
            base_path = Path(base)
            if not base_path.is_dir():
                continue
            for folder in sorted(base_path.iterdir(), key=lambda p: p.name):
                if folder.is_dir() and (folder / "SKILL.md").is_file():
                    found.setdefault(skill_name(folder), rel(config.root, folder))
    return found


# --- check files -------------------------------------------------------------------------------------------


def layer_files(config: Config, layout: Layout, extras: list[Path]) -> list[tuple[Path, str, str | None, str | None]]:
    """(file, layer, department name, department folder) in reading order: the foundation's file, the
    company's files, each department's files, then the extra files."""
    out: list[tuple[Path, str, str | None, str | None]] = [(config.foundation_checks, LAYER_FOUNDATION, None, None)]
    if layout.company:
        folder = config.root / layout.company / LAYER_DIR
        for path in sorted(folder.glob(LAYER_GLOB)) if folder.is_dir() else ():
            out.append((path, LAYER_COMPANY, None, None))
    for name, dept_dir in layout.departments.items():
        folder = config.root / dept_dir / LAYER_DIR
        for path in sorted(folder.glob(LAYER_GLOB)) if folder.is_dir() else ():
            out.append((path, LAYER_DEPARTMENT, name, dept_dir))
    for path in extras:
        out.append((Path(path), LAYER_EXTRA, None, None))
    return out


def may_block(config: Config, extras: list[Path], skill: str) -> bool:
    """Whether some check file a layer could hold names `skill` in `blocks` or `informs` — the skill hook's
    first question, asked before the layout module, the skills of the repository or the people are read.

    It reads wider than the layers, never narrower: the foundation's file, the company folder's files and
    `<folder>/onboarding/*.yaml` of *every* folder under a department root of the contract the layout reads,
    marker or not, plus the extra files — each with the C loader, the two lists only. So a "no" is
    final, and the hook ends without a probe; a "yes", or a file that cannot be read, sends it to the full
    reading, where the layout module decides which files are layers. What a department is stays the layout
    module's: this function never answers "yes, it is a department", only "no file anywhere names it"."""
    try:
        contract = load_contract(config)
        schema_rel = _layout_schema(config)
        schema = contract if schema_rel == config.task_contract else read_yaml(config.at(schema_rel))
    except Exception:  # noqa: BLE001 — anything unreadable: the full reading decides
        return True
    schema = schema if isinstance(schema, dict) else {}
    files: list[Path] = [config.foundation_checks]
    company = schema.get("company")
    if isinstance(company, str) and company.replace("\\", "/").strip("/"):
        files += sorted((config.root / company.replace("\\", "/").strip("/") / LAYER_DIR).glob(LAYER_GLOB))
    section = schema.get("departments") if isinstance(schema.get("departments"), dict) else {}
    roots = section.get("roots") if isinstance(section.get("roots"), list) else []
    for droot in roots:
        base = config.root / str(droot)
        if not base.is_dir():
            continue
        for folder in sorted(base.iterdir(), key=lambda p: p.name):
            if folder.is_dir():
                files += sorted((folder / LAYER_DIR).glob(LAYER_GLOB))
    files += list(extras)
    for path in files:
        try:
            data = read_yaml(path)
        except FileNotFoundError:
            continue                  # the full reading would refuse it too — and say nothing
        except Exception:  # noqa: BLE001
            return True
        entries = data.get("checks") if isinstance(data, dict) else None
        for entry in entries if isinstance(entries, list) else ():
            for key in ("blocks", "informs"):
                named = entry.get(key) if isinstance(entry, dict) else None
                if isinstance(named, list) and skill in (str(b) for b in named):
                    return True
    return False


def _resolve_extra_department(value, layout: Layout, root: Path) -> tuple[str | None, str | None]:
    """An extra file's `department:` — a department's name, or its folder."""
    text = str(value).strip().strip("/")
    if text in layout.departments:
        return text, layout.departments[text]
    for name, folder in layout.departments.items():
        if folder == text:
            return name, folder
    if (root / text).is_dir():
        return Path(text).name, text
    return None, None


def load_checks(config: Config, layout: Layout, extras: list[Path]) -> Loaded:
    """Every check of every layer, with the shape errors found while reading (the full check is
    `validate`)."""
    root = config.root
    checks: list[Check] = []
    files: list[Path] = []
    errors: list[str] = []
    for path, layer, dept, dept_dir in layer_files(config, layout, extras):
        where = rel(root, path)
        try:
            data = read_yaml(path)
        except FileNotFoundError:
            if layer in (LAYER_FOUNDATION, LAYER_EXTRA):
                errors.append(f"{where}: no such check file")
            continue
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            errors.append(f"{where}: cannot be read ({exc.__class__.__name__}: {exc})")
            continue
        files.append(path)
        if not isinstance(data, dict):
            errors.append(f"{where}: not a mapping with `schema` and `checks`")
            continue
        old = [k for k in OLD_KEYS if k in data]
        if old:
            errors.append(old_shape_error(where, old, config.old_shape_migration))
            continue
        errors += [f"{where}: unknown key `{k}`" for k in data if k not in FILE_KEYS]
        if data.get("schema") != CHECKS_SCHEMA:
            errors.append(f"{where}: `schema` is `{data.get('schema')}`, expected `{CHECKS_SCHEMA}`")
        if "department" in data:
            if layer == LAYER_EXTRA:
                dept, dept_dir = _resolve_extra_department(data["department"], layout, root)
                if dept is None:
                    errors.append(f"{where}: `department: {data['department']}` names no department")
            elif layer == LAYER_DEPARTMENT:
                if str(data["department"]) not in (dept, dept_dir):
                    errors.append(f"{where}: `department: {data['department']}` differs from the folder "
                                  f"it lies in ({dept})")
            else:
                errors.append(f"{where}: `department:` belongs only in a department's or an extra check file")
        entries = data.get("checks")
        if entries is None:
            entries = []
        if not isinstance(entries, list):
            errors.append(f"{where}: `checks` must be a list")
            continue
        for i, raw in enumerate(entries):
            label = f"{where}: check #{i + 1}"
            if not isinstance(raw, dict):
                errors.append(f"{label}: not a mapping")
                continue
            if raw.get("id"):
                label = f"{where}: check `{raw.get('id')}`"
            problems = _entry_shape(raw)
            errors += [f"{label}: {p}" for p in problems]
            probe_where = raw.get("probe", {}).get("where") if isinstance(raw.get("probe"), dict) else None
            old_where = [k for k in OLD_KEYS if isinstance(probe_where, dict) and k in probe_where]
            if old_where:
                errors.append(old_shape_error(where, old_where, config.old_shape_migration,
                                              place=f"check `{raw.get('id', i + 1)}`, probe `where`"))
            if any(k not in raw for k in CHECK_REQUIRED) or not isinstance(raw.get("probe"), dict):
                continue
            blocks = raw.get("blocks")
            informs = raw.get("informs")
            unblocked = raw.get("unblocked_by")
            checks.append(Check(
                id=str(raw["id"]), scope=str(raw["scope"]), step=str(raw["step"]),
                what=str(raw["what"]), effect=str(raw["effect"]), fix=str(raw["fix"]),
                blocks=[str(b) for b in blocks] if isinstance(blocks, list) else [],
                slow=raw.get("slow") is True, person_action=raw.get("person_action") is True,
                probe=dict(raw["probe"]), layer=layer, source=path,
                department=dept, department_dir=dept_dir,
                unblocked_by=[str(m) for m in unblocked if m in MARKS] if isinstance(unblocked, list) else [],
                informs=[str(s) for s in informs] if isinstance(informs, list) else [],
            ))
    return Loaded(checks, files, errors)


def _entry_shape(raw: dict) -> list[str]:
    out = [f"unknown field `{k}`" + (" — set from the file a check lies in, not written" if k == "departments"
                                      else "")
           for k in raw if k not in CHECK_KEYS]
    out += [f"required field `{k}` is missing" for k in CHECK_REQUIRED if k not in raw]
    if "id" in raw and not (isinstance(raw["id"], str) and ID_RE.match(raw["id"])):
        out.append(f"`id: {raw['id']}` is not kebab-case")
    if "scope" in raw and raw["scope"] not in SCOPES:
        out.append(f"`scope: {raw['scope']}` — expected one of {list(SCOPES)}")
    if "step" in raw and not (isinstance(raw["step"], str) and STEP_RE.match(raw["step"])):
        out.append(f"`step: {raw['step']}` — expected setup, onboarding:<block> or box:<DEPARTMENT>")
    for key in ("what", "effect", "fix"):
        if key in raw and not (isinstance(raw[key], str) and raw[key].strip()):
            out.append(f"`{key}` must be a non-empty sentence")
    for key in ("blocks", "informs"):
        if key in raw and not (isinstance(raw[key], list) and all(isinstance(b, str) for b in raw[key])):
            out.append(f"`{key}` must be a list of skill names")
    informs, blocks = raw.get("informs"), raw.get("blocks")
    both = [s for s in informs if s in blocks] if isinstance(informs, list) and isinstance(blocks, list) else []
    if both:
        out.append(f"`{both[0]}` stands in both `blocks` and `informs` — a check refuses a skill or informs it")
    for key in ("slow", "person_action"):
        if key in raw and not isinstance(raw[key], bool):
            out.append(f"`{key}` must be true or false")
    if "unblocked_by" in raw:
        marks = raw["unblocked_by"]
        if not (isinstance(marks, list) and all(isinstance(m, str) and m in MARKS for m in marks)):
            out.append(f"`unblocked_by` must be a list of marks from {list(MARKS)}")
        elif len(marks) != len(set(marks)):
            out.append("`unblocked_by` names a mark twice")
    if "probe" in raw and not isinstance(raw["probe"], dict):
        out.append("`probe` must be a mapping with `kind`")
    return out


# --- the full check ----------------------------------------------------------------------------------------


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(k)
            yield from _strings(v)


def _int_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, int) and not isinstance(v, bool) for v in value)


def code_lists(probe: dict) -> tuple[list, list, list]:
    """(ok, person, missing) exit codes of a command probe. Defaults: `ok` [0], `person` none, `missing` [1]
    unless 1 is already given to `ok` or `person`."""
    ok = probe.get("ok", [0])
    person = probe.get("person", [])
    if "missing" in probe:
        missing = probe["missing"]
    else:
        missing = [] if (isinstance(ok, list) and 1 in ok) or (isinstance(person, list) and 1 in person) else [1]
    return ok, person, missing


def script_problem(config: Config, argv: list[str], values: dict[str, str]) -> str | None:
    """Why the script an argv starts cannot be found, or None. A bare name is a program on PATH and is
    not checked here: a station without it gets `unknown` when the probe runs."""
    if not argv:
        return "the argv is empty"
    first = argv[0]
    for name, value in values.items():
        first = first.replace("{" + name + "}", value)
    if PLACEHOLDER_RE.search(first):
        return None
    if first.endswith(".py") or "/" in first:
        path = config.at(first)
        if not path.is_file():
            return f"script `{first}` does not exist"
    return None


def probe_problems(probe: dict, config: Config, has_company: bool, has_department: bool,
                   values: dict[str, str]) -> list[str]:
    kind = probe.get("kind")
    if kind not in PROBE_FIELDS:
        return [f"probe kind `{kind}` is unknown — expected one of {sorted(PROBE_FIELDS)}"]
    allowed, required = PROBE_FIELDS[kind]
    out = [f"probe `{kind}`: unknown field `{k}`" for k in probe if k != "kind" and k not in allowed]
    out += [f"probe `{kind}`: required field `{k}` is missing" for k in required if k not in probe]
    if kind in ("command", "mcp_station"):
        has_run, has_argv = "run" in probe, "argv" in probe
        if kind == "command" and has_run == has_argv:
            out.append("probe `command`: give exactly one of `run` and `argv`")
        argv = None
        if has_run:
            if probe["run"] not in config.commands:
                out.append(f"probe `{kind}`: command `{probe['run']}` is not named in the configuration's `commands`")
            else:
                argv = config.commands[probe["run"]]
        if has_argv:
            if not _str_list(probe["argv"]):
                out.append("probe `command`: `argv` must be a non-empty list of strings")
            else:
                argv = probe["argv"]
        if argv:
            problem = script_problem(config, argv, values)
            if problem:
                out.append(f"probe `{kind}`: {problem}")
    if kind == "command":
        for key in ("ok", "person", "missing"):
            if key in probe and not _int_list(probe[key]):
                out.append(f"probe `command`: `{key}` must be a list of exit codes")
        codes = [c for codes_of in code_lists(probe) if _int_list(codes_of) for c in codes_of]
        if len(codes) != len(set(codes)):
            out.append("probe `command`: an exit code stands in two of `ok`, `person`, `missing`")
        conditions = [c for c in JSON_CONDITIONS if c in probe]
        if "json" in probe:
            if not (isinstance(probe["json"], str) and probe["json"]):
                out.append("probe `command`: `json` must be a key path")
            if len(conditions) != 1:
                out.append("probe `command`: with `json` give exactly one of `equals`, `empty`, `nonempty`")
        elif conditions:
            out.append(f"probe `command`: `{conditions[0]}` needs `json`")
        for flag in ("empty", "nonempty", "stdout_empty"):
            if flag in probe and probe[flag] is not True:
                out.append(f"probe `command`: `{flag}` takes only `true`")
    if kind == "yaml_value":
        conditions = [c for c in YAML_CONDITIONS if c in probe]
        if len(conditions) != 1:
            out.append(f"probe `yaml_value`: give exactly one of {list(YAML_CONDITIONS)}")
        for flag in FLAG_CONDITIONS:
            if flag in probe and probe[flag] is not True:
                out.append(f"probe `yaml_value`: `{flag}` takes only `true`")
    if kind == "person_field":
        conditions = [c for c in PERSON_FIELD_CONDITIONS if c in probe]
        if len(conditions) != 1:
            out.append("probe `person_field`: give exactly one of `present`, `nonempty`")
        for flag in conditions:
            if probe[flag] is not True:
                out.append(f"probe `person_field`: `{flag}` takes only `true`")
    if kind in ("record", "placement_home"):
        where = probe.get("where")
        if "where" in probe and not (isinstance(where, dict) and where):
            out.append(f"probe `{kind}`: `where` must map keys to values")
    for key in ("min", "min_bytes"):
        if key in probe and not (isinstance(probe[key], int) and not isinstance(probe[key], bool) and probe[key] >= 0):
            out.append(f"probe `{kind}`: `{key}` must be a whole number")
    if kind == "git_hooks" and "hooks" in probe and not _str_list(probe["hooks"]):
        out.append("probe `git_hooks`: `hooks` must be a non-empty list of hook names")
    if kind == "env_present" and "name" in probe and not (isinstance(probe["name"], str)
                                                          and ENV_NAME_RE.match(probe["name"])):
        out.append("probe `env_present`: `name` must be a variable name")
    if kind == "company" and "file" in probe and not (isinstance(probe["file"], str) and probe["file"].strip()):
        out.append("probe `company`: `file` must be the name of the company's declaration file")
    if kind == "placement_home" and "home" in probe and not (isinstance(probe["home"], str)
                                                             and ID_RE.match(probe["home"])):
        out.append("probe `placement_home`: `home` must be the `id` of a kind in the placement rule set "
                   "(kebab-case)")
    for text in _strings({k: v for k, v in probe.items() if k != "kind"}):
        for name in PLACEHOLDER_RE.findall(text):
            if name not in PLACEHOLDERS:
                out.append(f"probe `{kind}`: placeholder `{{{name}}}` is unknown — expected one of "
                           f"{['{' + p + '}' for p in PLACEHOLDERS]}")
            elif name == "company" and not has_company:
                out.append(f"probe `{kind}`: `{{company}}` but the task contract declares no company")
            elif name == "department" and not has_department:
                out.append(f"probe `{kind}`: `{{department}}` outside a department's check file")
    return out


def validate(config: Config, layout: Layout, loaded: Loaded, skills: dict[str, str]) -> list[str]:
    """Everything `check-config` reports as an error: the shape errors met while reading, then ids unique
    across the layers, skills in `blocks` that exist, departments named in `box:` steps, probes,
    placeholders, the scripts of the configuration's commands, and the shape of the `session` section."""
    errors = list(layout_errors(config, layout))
    errors += list(loaded.errors)
    root = config.root
    seen: dict[str, Path] = {}
    base_values = {"root": str(root), "people_registry": config.people_registry,
                   "task_contract": config.task_contract}
    if layout.company:
        base_values["company"] = layout.company
    for check in loaded.checks:
        where = f"{rel(root, check.source)}: check `{check.id}`"
        if check.id in seen:
            errors.append(f"{where}: id already used in {rel(root, seen[check.id])}")
        else:
            seen[check.id] = check.source
        for key, named in (("blocks", check.blocks), ("informs", check.informs)):
            for skill in named:
                if skill not in skills:
                    errors.append(f"{where}: `{key}` names `{skill}`, which is no skill of the repository "
                                  f"(sources: {', '.join(config.skill_sources)})")
        if check.step.startswith("box:") and check.step[4:] not in layout.departments:
            errors.append(f"{where}: `step: {check.step}` names no department")
        values = dict(base_values)
        if check.department_dir:
            values["department"] = check.department_dir
        errors += [f"{where}: {p}" for p in probe_problems(check.probe, config, layout.company is not None,
                                                          check.department_dir is not None, values)]
    for name, argv in config.commands.items():
        problem = script_problem(config, argv, base_values)
        if problem:
            errors.append(f"{rel(root, config.path)}: command `{name}`: {problem}")
    errors += session_problems(config, skills)[0]
    errors += placement_problems(config, [c for c in loaded.checks if c.probe.get("kind") == "placement_home"])
    return errors


# --- the placement rule set --------------------------------------------------------------------------------


def placement_rules(config: Config):
    """(the placement tool's module, its merged rule set) — or ConfigError. Loaded once per process: the
    rule set is what every `placement_home` probe of a call reads."""
    cached = getattr(config, "_placement_cache", None)
    if cached is not None:
        return cached
    if not config.placement:
        raise ConfigError([f"{rel(config.root, config.path)}: a `placement_home` probe needs `placement` — the "
                           "path of the placement tool"])
    path = config.at(config.placement)
    if not path.is_file():
        raise ConfigError([f"{rel(config.root, config.path)}: `placement` names {config.placement}, which does "
                           "not exist"])
    try:
        module = sys.modules.get("_onboarding_placement") or _load_module("_onboarding_placement", path)
        rules, _ = module.load(config.root)
    except Exception as exc:  # noqa: BLE001 — the tool's own error, named
        raise ConfigError([f"{config.placement}: the placement rule set cannot be read "
                           f"({exc.__class__.__name__}: {exc})"]) from exc
    config._placement_cache = (module, rules)
    return module, rules


def placement_problems(config: Config, checks: list[Check]) -> list[str]:
    """The `placement_home` probes whose kind the placement rule set does not name by `id`."""
    if not checks:
        return []
    try:
        module, rules = placement_rules(config)
    except ConfigError as exc:
        return exc.errors
    return [f"{rel(config.root, c.source)}: check `{c.id}`: probe `placement_home`: no kind of the placement "
            f"rule set has `id: {c.probe.get('home')}`"
            for c in checks if module.kind_by_id(rules, str(c.probe.get("home"))) is None]


def layout_errors(config: Config, layout: Layout):
    module = config.at(config.layout[0])
    if not module.is_file():
        yield f"{rel(config.root, config.path)}: `layout` names {config.layout[0]}, which does not exist"
    if shutil.which("git") is None:
        yield "git is not on PATH — the git probes cannot run"
