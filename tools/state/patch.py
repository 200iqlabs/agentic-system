#!/usr/bin/env python3
"""Accept a patch to the state of one run of a process — validate, merge, write. No model.

State as a patch (component 07): a state file says
what is true now about one run of a process, not what happened; the model emits a patch
and this script accepts it. The order is fixed: check the patch's shape, check the patch
against the process schema, merge, check the merged state against the full schema, and
only then write. A patch that breaks the schema is rejected and the file is left exactly
as it was.

Merge semantics are JSON Merge Patch (RFC 7396): a mapping merges into a mapping, a
value replaces a value, and `null` deletes — deleting a fact that went out of date is a
first-class operation, not an oversight. Lists are replaced whole; anything that has to
be patched item by item is a mapping keyed by a stable id.

Where things live:
  schema  <skill folder>/state.schema.yaml — beside the skill, wherever it lives
          (skills/, skills/, or a department's skills/, departments found through
          tools/tasks/layout.py), so this script knows no field of any process:
          the schema is the box's, the organ is the foundation's.
  state   <owner>/state/<process>/<person>/<run>.yaml — in the repository.
          <owner> is the department whose skills/ holds the process, else the repository
          root (a process of the foundation). <person> is a person of the people registry,
          or an automaton under its own name. One file per run: the next run of a cyclical
          process gets a file of its own instead of overwriting the last one, and a closed
          run leaves the folder (git keeps it), so the folder lists the runs still live.
          The file reaches the person's other station with their commits — the pre-commit
          hook stages it (--stage-paths), in the commit of the chat that runs it: the file
          names that chat in `session`.
  station ~/.local/state/agentic-state/<checkout>-<hash>/ on every system — outside the
          repository, one per checkout: state of the station itself (the scheduler's last-run
          signals), never of a process. `state_dir()`.

    tools/py tools/state/patch.py example-process --show                 # the live run(s)
    tools/py tools/state/patch.py example-process --run 2031-01-15 --reset <<'EOF'
    state: {date: 2031-01-15, step: day_state, queue: {}}
    EOF
    tools/py tools/state/patch.py example-process --run 2031-01-15 <<'EOF'
    state:
      step: manifest
      queue:
        item-1:email: {status: w_manifescie}
        item-2:email: null        # the item is gone from the day's queue
    EOF
    tools/py tools/state/patch.py example-process --run 2031-01-15 --close   # the run is over
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import yaml

# Code and data have two roots. The tools this script imports are found from this file
# (CODE_ROOT); the data — skills and their schemas, departments, state files, the people
# registry, the station's identity — from the repository root it is given: `--root`, else the
# git root of the working directory (`default_root`). The pre-commit hook may run a copy of
# this script taken out of the git index, from a temporary directory, against the real
# repository; a data root derived from this file would then read and write in the copy.
CODE_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CODE_ROOT / "tools" / "common"))
import minischema  # noqa: E402

PATCH_KEYS = {"state", "notebook"}
# `session` names the chat that wrote the run last — the Claude Code session in whose process the
# organ ran — so the pre-commit hook stages the file with that chat's commit and no other's
#. A write outside any session leaves it out.
SESSION_KEY = "session"
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"
SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MANAGED_KEYS = {"skill", "schema_version", "updated", SESSION_KEY}
NOTEBOOK_MAX_DEFAULT = 1500
STATE_DIR_NAME = "state"
STATION_FOLDER = "agentic-state"
IS_WINDOWS = os.name == "nt"
PERSON_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
RUN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# A text field must say how long it may be: free text with no limit is prose in the
# costume of a field, and prose belongs in the notebook, which has one.
TEXT_BOUNDS = ("maxLength", "enum", "const", "pattern", "format")


class Rejected(Exception):
    """The patch was refused; the state file was not touched."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


# ─────────────────────────────── locations ───────────────────────────────

def default_root() -> Path:
    """The data root when none is given: the git root of the working directory, else the
    working directory itself."""
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
        if out:
            return Path(out).resolve()
    except (OSError, subprocess.CalledProcessError):
        pass
    return Path.cwd().resolve()


def _data_root(root: Path | None) -> Path:
    return default_root() if root is None else root


def _layout(root: Path):
    """Departments as the task contract declares them — the one answer for every tool."""
    sys.path.insert(0, str(CODE_ROOT / "tools" / "tasks"))
    import layout  # noqa: PLC0415 — only commands that look for a process need it

    contract = root / "tools" / "tasks" / "schema.yaml"
    return layout.load(root, layout.load_schema(contract) if contract.exists() else {})


def skill_dir(skill: str, root: Path | None = None) -> Path:
    """The folder of `skill` — the first source that has it, in the order the link script
    (tools/sync-skills.sh) decides a clash: the template, repo-local skills, then every
    department. The repo-local address when none has it, so an error names the usual place."""
    root = _data_root(root)
    candidates = [root / "skills" / skill, root / "skills" / skill]
    candidates += [d.path / "skills" / skill for d in sorted(_layout(root).departments, key=lambda d: d.name)]
    return next((c for c in candidates if c.is_dir()), root / "skills" / skill)


def owner_root(skill: str, root: Path | None = None) -> Path:
    """Where the process keeps its state: the department holding the skill, else the
    repository root (a process of the foundation)."""
    root = _data_root(root)
    folder = skill_dir(skill, root).resolve()
    for d in _layout(root).departments:
        if folder.parent == (d.path / "skills").resolve():
            return d.path
    return root


def schema_path(skill: str, root: Path | None = None) -> Path:
    return skill_dir(skill, root) / "state.schema.yaml"


def runs_dir(skill: str, person: str, root: Path | None = None) -> Path:
    """The folder holding one person's runs of one process."""
    return owner_root(skill, root) / STATE_DIR_NAME / skill / person


def checkout_folder(root: Path) -> str:
    """The name of one checkout's station folder: the checkout's folder name and a short hash
    of its path, so two checkouts of one repository never share a folder."""
    resolved = root.resolve()
    return f"{resolved.name}-{hashlib.sha256(str(resolved).encode('utf-8')).hexdigest()[:8]}"


def station_base(env: dict | None = None) -> Path:
    """The folder holding every checkout's station folder: `$XDG_STATE_HOME/agentic-state`,
    else `~/.local/state/agentic-state` — on every system, Windows included.

    An older version kept it in `%LOCALAPPDATA%` on Windows (`legacy_station_bases`)."""
    env = os.environ if env is None else env
    return Path(env.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / STATION_FOLDER


def legacy_station_bases(env: dict | None = None, windows: bool | None = None) -> list[Path]:
    """Where an older version kept the station folders and a newer one still reads them while
    the new place does not exist: `%LOCALAPPDATA%\\agentic-state` on
    Windows — also when `$XDG_STATE_HOME` was set after the folder grew there — and nowhere
    else, where the place never changed. A process of a packaged app sees there the
    package's private copy merged with the real folder."""
    env = os.environ if env is None else env
    windows = IS_WINDOWS if windows is None else windows
    if not windows or not env.get("LOCALAPPDATA"):
        return []
    old = Path(env["LOCALAPPDATA"]) / STATION_FOLDER
    return [] if old == station_base(env) else [old]


def state_dir(explicit: str | None = None, root: Path | None = None) -> Path:
    """The station's own state directory — outside the repository, one per checkout.

    Not for processes: their state lives in the repository. What stays here
    is state of the station itself, which must not travel.

    A station whose folder still lies in the old place (`legacy_station_bases`) and has none
    in the new one keeps using the old one, so an update loses nothing before the migration
    moves it; once the new folder exists, it is the only one read."""
    chosen = explicit or os.environ.get("AGENT_STATE_DIR")
    if chosen:
        return Path(chosen)
    folder = checkout_folder(_data_root(root))
    current = station_base() / folder
    if not current.is_dir():
        for base in legacy_station_bases():
            if (base / folder).is_dir():
                return base / folder
    return current


def resolve_person(explicit: str | None = None, root: Path | None = None) -> str:
    """Whose run this is: --person, then $STATE_PERSON, then this station's identity file,
    then the git identity looked up in the people registry — the order the events ledger
    uses for its writer (one home of the map). An automaton with no person
    behind it passes its own name explicitly."""
    person = explicit or os.environ.get("STATE_PERSON")
    if not person:
        root = _data_root(root)
        sys.path.insert(0, str(CODE_ROOT / "tools" / "people"))
        try:
            import identity  # noqa: PLC0415
            import people_registry  # noqa: PLC0415
        except ImportError:
            identity = people_registry = None
        if identity is not None:
            try:
                _path, person = identity.find_identity(root)
            except Exception:  # noqa: BLE001 — no git, no file: fall through to the next source
                person = None
        if not person and people_registry is not None:
            registry = root / people_registry.REGISTRY_REL
            try:
                email = subprocess.run(["git", "-C", str(root), "config", "user.email"],
                                       capture_output=True, text=True, encoding="utf-8", check=False).stdout.strip()
                found = people_registry.load(registry).person_for_email(email) if registry.exists() else None
                person = found.id if found else None
            except (OSError, people_registry.RegistryError):
                person = None
    if not person:
        raise SystemExit("state: cannot tell whose run this is — set this station's identity "
                         "(tools/py tools/people/identity.py), pass --person <id> or set STATE_PERSON")
    if not PERSON_RE.match(person):
        raise SystemExit(f"state: person {person!r} is not a valid id (lowercase, digits, hyphens)")
    return person


def current_session(env: dict | None = None) -> str | None:
    """The chat this process runs in: the Claude Code session id, which Claude Code exports to every
    process it starts — a shell command, a hook, an MCP server. None outside
    any session (a terminal, a scheduled job with no model) and for a value that is no session id."""
    value = (os.environ if env is None else env).get(SESSION_ENV) or ""
    return value if SESSION_RE.match(value) else None


def session_of(doc) -> str | None:
    """The chat a run's file names in `session`, or None — a file written outside any session,
    or one that cannot be read as a run."""
    value = doc.get(SESSION_KEY) if isinstance(doc, dict) else None
    return value if isinstance(value, str) and SESSION_RE.match(value) else None


def live_runs(directory: Path) -> list[str]:
    """Runs with a file — the live ones; a closed run has left the folder."""
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob("*.yaml") if not p.name.startswith("."))


def old_shape_problem(schema: dict, directory: Path) -> str | None:
    """The refusal for runs left in the shape a process had before a rename, or None.

    The state of a process lies in a folder named after it and carries its name in `skill:`; a run file written by a
    station on the old code lies where the new code does not look — read as if it were new it would vanish from the
    list of live runs, or fail the schema with a message that does not say why. The schema's `old_shape` names what the
    process was called (`process`: its runs lay in a folder of that name beside this one), the old values of fields of
    the state (`values`: field -> {old value: new value}) and the command that migrates the files (`migration`). A
    schema without `old_shape` is never refused here."""
    old = schema.get("old_shape")
    if not isinstance(old, dict):
        return None
    parts: list[str] = []
    name = old.get("process")
    if name and name != schema.get("skill") and len(directory.parents) >= 2:
        left = live_runs(directory.parents[1] / str(name) / directory.name)
        if left:
            parts.append(f"{len(left)} run(s) lie in the folder of the old process name {name} (now {schema.get('skill')}): "
                         + ", ".join(left[:5]) + (" …" if len(left) > 5 else ""))
    values = old.get("values") if isinstance(old.get("values"), dict) else {}
    for run in live_runs(directory):
        try:
            doc = minischema.load_yaml((directory / f"{run}.yaml").read_text(encoding="utf-8")) or {}
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue                          # a file that cannot be read is the caller's error, not an old shape
        if not isinstance(doc, dict):
            continue
        if name and doc.get("skill") == name:
            parts.append(f"run {run}: `skill: {name}` (now {schema.get('skill')})")
        body = doc.get("state") if isinstance(doc.get("state"), dict) else {}
        for field, mapping in values.items():
            if isinstance(mapping, dict) and isinstance(body.get(field), (str, int)) and body[field] in mapping:
                parts.append(f"run {run}: state.{field} {body[field]} (now {mapping[body[field]]})")
    if not parts:
        return None
    return "old shape — " + "; ".join(parts) + f"; migrate it: {old.get('migration') or 'by hand — the schema names no command'}"


def schema_if_any(skill: str, schema_file: Path | None, root: Path) -> dict | None:
    """The process's schema, or None when it has none (a process with no patch state)."""
    path = schema_file or schema_path(skill, root)
    return load_schema(path, skill) if path.exists() else None


# ─────────────────────────────── the schema ───────────────────────────────

def unbounded_text(node, path: str = "state") -> list[str]:
    """Every text field of a schema with no limit on what it may hold."""
    found: list[str] = []
    if isinstance(node, dict):
        kind = node.get("type")
        is_text = kind == "string" or (isinstance(kind, list) and "string" in kind)
        if is_text and not any(k in node for k in TEXT_BOUNDS):
            found.append(path)
        for key, value in node.items():
            found += unbounded_text(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            found += unbounded_text(value, f"{path}[{i}]")
    return found


def load_schema(path: Path, skill: str) -> dict:
    if not path.exists():
        raise SystemExit(f"state: no schema for {skill!r} at {path} — this process has no patch state")
    schema = minischema.load_yaml(path.read_text(encoding="utf-8"))
    if not isinstance(schema, dict) or schema.get("skill") != skill or not isinstance(schema.get("state"), dict):
        raise SystemExit(f"state: {path} must carry `skill: {skill}`, `schema_version` and a `state` schema")
    loose = unbounded_text(schema["state"])
    if loose:
        raise SystemExit(f"state: {path} has text fields with no length limit — prose belongs in the "
                         f"notebook, a field needs maxLength, enum, const, pattern or format: {', '.join(loose)}")
    key = schema.get("run_key")
    if key is not None and key not in (schema["state"].get("required") or []):
        raise SystemExit(f"state: {path} names its runs by `{key}`, which must be a required field of `state`")
    return schema


def run_of(schema: dict, body) -> str | None:
    """The run a state names through the schema's `run_key` field, if the schema has one."""
    key = schema.get("run_key")
    if key and isinstance(body, dict) and body.get(key) is not None:
        return str(body[key])
    return None


# ─────────────────────────────── the organ ───────────────────────────────

def merge(target, patch):
    """RFC 7396 JSON Merge Patch."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    out = copy.deepcopy(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = merge(out.get(key), value)
    return out


def check_patch(patch, schema: dict, root: dict, path: str = "state") -> list[str]:
    """Check a merge patch against the schema: present values must be valid where they
    land, `null` may only delete what is not required, required fields are left to the
    check of the merged state (a patch is partial by nature)."""
    errors: list[str] = []
    resolved = minischema.resolve(schema, root)
    if not isinstance(patch, dict) or not (
        resolved.get("type") == "object" or "properties" in resolved or "additionalProperties" in resolved
    ):
        return minischema.validate(patch, schema, root, path)
    required = set(resolved.get("required") or [])
    names = resolved.get("propertyNames")
    for key, value in patch.items():
        sub_path = f"{path}.{key}"
        if names is not None:
            errors += minischema.validate(key, names, root, f"{sub_path} (key)")
        target = minischema.child_schema(resolved, key, root)
        if target is None:
            errors.append(f"{path}: field {key!r} is not allowed")
            continue
        if value is None:
            if key in required:
                errors.append(f"{sub_path}: a required field cannot be deleted")
            continue
        errors += check_patch(value, target, root, sub_path)
    return errors


def changes(before, after, path: str = "") -> list[str]:
    """Leaf-level description of what the merge changed, for the caller's confirmation."""
    if isinstance(before, dict) and isinstance(after, dict):
        out: list[str] = []
        for key in list(before) + [k for k in after if k not in before]:
            sub = f"{path}.{key}" if path else str(key)
            if key not in after:
                out.append(f"- {sub}")
            elif key not in before:
                out.append(f"+ {sub}")
            else:
                out += changes(before[key], after[key], sub)
        return out
    return [] if before == after else [f"~ {path}: {before!r} → {after!r}"]


def pick_run(explicit: str | None, schema: dict, patch_doc, directory: Path) -> str:
    """Which run a command acts on: --run, else the run the patch names through the
    schema's `run_key` field, else the only live run. Never a guess between two."""
    run = explicit or run_of(schema, (patch_doc or {}).get("state") if isinstance(patch_doc, dict) else None)
    if not run:
        live = live_runs(directory)
        if len(live) == 1:
            run = live[0]
        elif not live:
            key = schema.get("run_key")
            named = f" and `state.{key}`" if key else ""
            raise Rejected([f"no live run in {directory} — a new run starts with --reset, --run <name>{named}"])
        else:
            raise Rejected([f"several live runs ({', '.join(live)}) — name one with --run"])
    if not RUN_RE.match(run):
        raise Rejected([f"run {run!r} is not a valid name (letters, digits, . _ -)"])
    return run


def apply(skill: str, patch_doc, *, run: str | None = None, reset: bool = False, root: Path | None = None,
          person: str | None = None, directory: Path | None = None, schema_file: Path | None = None,
          now: str | None = None, session: str | None = None) -> tuple[dict, list[str], Path]:
    """Validate and merge `patch_doc` into one run of `skill`; returns (state, changes, path).
    Nothing is written here — the caller writes, under the run's lock. The state names the chat
    that writes it (`session`, from the environment unless given), so the pre-commit hook knows
    whose commit carries the file; a write outside any session names none."""
    if schema_file is None or directory is None:
        root = _data_root(root)
    schema = load_schema(schema_file or schema_path(skill, root), skill)
    target_dir = directory or runs_dir(skill, person or resolve_person(root=root), root)
    shape = old_shape_problem(schema, target_dir)
    if shape:
        raise Rejected([shape])
    problems: list[str] = []

    # 1. shape of the patch
    if not isinstance(patch_doc, dict) or not patch_doc:
        raise Rejected(["a patch is a mapping with `state` and/or `notebook`"])
    for key in patch_doc:
        if key in MANAGED_KEYS:
            problems.append(f"{key}: set by this script, not by a patch")
        elif key not in PATCH_KEYS:
            problems.append(f"{key}: not a patch key (allowed: {sorted(PATCH_KEYS)})")
    if "state" in patch_doc and not isinstance(patch_doc["state"], dict):
        problems.append("state: must be a mapping")
    if problems:
        raise Rejected(problems)

    run_name = pick_run(run, schema, patch_doc, target_dir)
    state_file = target_dir / f"{run_name}.yaml"
    current: dict = {}
    if state_file.exists() and not reset:
        current = minischema.load_yaml(state_file.read_text(encoding="utf-8")) or {}
        if current.get("schema_version") != schema.get("schema_version"):
            raise Rejected([f"run {run_name} has schema_version {current.get('schema_version')}, the schema "
                            f"{schema.get('schema_version')} — start the run over with --reset"])

    # 2. the patch against the schema
    body_schema = schema["state"]
    if "state" in patch_doc:
        problems += check_patch(patch_doc["state"], body_schema, body_schema)
    limit = int(schema.get("notebook_max", NOTEBOOK_MAX_DEFAULT))
    note = patch_doc.get("notebook", current.get("notebook"))
    if "notebook" in patch_doc and note is not None:
        if not isinstance(note, str):
            problems.append("notebook: must be text")
        elif len(note) > limit:
            problems.append(f"notebook: {len(note)} characters, the limit is {limit} — cut, do not append")
    if problems:
        raise Rejected(problems)

    # 3. merge, then 4. the merged state against the full schema — and against its run
    merged_body = merge(current.get("state") or {}, patch_doc.get("state") or {})
    problems += minischema.validate(merged_body, body_schema, body_schema, "state")
    named = run_of(schema, merged_body)
    if named is not None and named != run_name:
        problems.append(f"state.{schema['run_key']}: {named!r}, but this is run {run_name!r} — "
                        "a run keeps its name; the next run starts with --reset")
    if problems:
        raise Rejected(problems)

    state = {
        "skill": skill,
        "schema_version": schema.get("schema_version"),
        "updated": now or datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    writer = session if session is not None else current_session()
    if writer and SESSION_RE.match(writer):
        state[SESSION_KEY] = writer
    state["state"] = merged_body
    if note is not None:
        state["notebook"] = note
    diff = changes(current.get("state") or {}, merged_body, "state")
    if note != current.get("notebook"):
        diff.append("~ notebook")
    return state, diff, state_file


@contextlib.contextmanager
def locked(path: Path):
    """Hold one run for the whole read → merge → write. Two patches sent at once — tool
    calls run in parallel — would otherwise both read the old state, and the second write
    would silently drop the first patch. The lock file lives outside the repository."""
    lock_dir = Path(tempfile.gettempdir()) / "agentic-state-locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:16]
    with open(lock_dir / f"{key}.lock", "a+", encoding="utf-8") as handle:
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl  # noqa: PLC0415
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def write_atomic(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(state, allow_unicode=True, sort_keys=False, width=100)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# ─────────────────────────────── for the commit ───────────────────────────────

def changed_paths(person: str, root: Path | None = None) -> list[str]:
    """Repository paths of this person's state files that differ from the last commit —
    written, patched or closed (deleted). Only the person's own files: another person's state
    is theirs to commit."""
    root = _data_root(root)
    owners = [root] + [d.path for d in _layout(root).departments]
    specs = []
    for owner in owners:
        try:
            specs.append((owner / STATE_DIR_NAME).relative_to(root).as_posix())
        except ValueError:
            continue
    proc = subprocess.run(["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all",
                           "--", *specs], capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.returncode != 0:
        return []
    fields = proc.stdout.split("\0")
    out: list[str] = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if "R" in status or "C" in status:
            i += 1  # the original path of a rename follows; the new path is the one to stage
        parts = Path(path).parts
        if (len(parts) >= 4 and parts[-4] == STATE_DIR_NAME and parts[-2] == person
                and path.endswith(".yaml") and not parts[-1].startswith(".")):
            out.append(path)
    return sorted(dict.fromkeys(out))


def _committed_text(root: Path, path: str) -> str | None:
    """The file as the last commit holds it, or None when it holds none."""
    proc = subprocess.run(["git", "-C", str(root), "show", f"HEAD:{path}"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=False)
    return proc.stdout if proc.returncode == 0 else None


def writer_of(root: Path, path: str) -> str | None:
    """The chat a changed state file belongs to: the one its file names in `session` — for a closed run,
    whose file is gone, the one its last committed version names, the last word a commit kept about who
    ran it. None when no chat can be named: the file names none or cannot be read."""
    disk = root / path
    try:
        text = disk.read_text(encoding="utf-8") if disk.is_file() else _committed_text(root, path)
        return session_of(minischema.load_yaml(text)) if text else None
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None


def sessions_here(root: Path, sessions: set[str]) -> dict[str, str]:
    """What is known of each of `sessions` — "unknown" for every one: no other conversation can be told finished or live, and its state files wait for the commit
    that names them (`unclaimed_note`)."""
    return {sid: "unknown" for sid in sessions}


def stage_plan(person: str, root: Path | None = None, session: str | None = None) -> tuple[list[str], list[str]]:
    """What the pre-commit hook does with this person's changed state files in a commit of `session`
    (None: a commit outside any session, typed in a terminal) — (the paths to stage, the paths left
    with no chat to carry them).

    A file goes with the commit of the chat that runs it: the committing chat's own; a
    finished chat's, which will commit no more; and, in a commit outside any session,
    a file written outside any session. A file of another chat still live on this station stays in
    the working tree for that chat's commit, and so does one whose chat cannot be told — no `session`,
    or a session the register does not know — which is the second list, for the hook to name."""
    root = _data_root(root)
    if session is not None and not SESSION_RE.match(session):
        session = None
    changed = changed_paths(person, root)
    writers = {path: writer_of(root, path) for path in changed}
    others = sessions_here(root, {w for w in writers.values() if w and w != session})
    stage: list[str] = []
    unclaimed: list[str] = []
    for path in changed:
        writer = writers[path]
        if writer is None:
            (stage if session is None else unclaimed).append(path)
        elif writer == session or others.get(writer) == "finished":
            stage.append(path)
        elif others.get(writer) != "live":
            unclaimed.append(path)
    return stage, unclaimed


def stage_paths(person: str, root: Path | None = None, session: str | None = None) -> list[str]:
    """Repository paths of this person's changed state files that the commit of `session` carries
    (`stage_plan`). The pre-commit hook stages them, so a run's state rides with the commits of
    the chat that runs it and reaches the person's other station."""
    return stage_plan(person, root, session)[0]


def unclaimed_note(paths: list[str]) -> str:
    """The hook's one line on state files no commit of this chat carries and no live chat will."""
    shown = ", ".join(paths[:5]) + (f" i {len(paths) - 5} innych" if len(paths) > 5 else "")
    return (f"⚠ Pre-commit: pliki stanu przebiegów, o których nie wiadomo, który czat je prowadzi, zostają poza "
            f"tym commitem ({len(paths)}): {shown}. Plik zmieniony przez czat trafi do jego commita; zamknięty "
            f"przebieg, który ma iść teraz, podaj w commicie ścieżką (commit idzie dalej)")


# ─────────────────────────────── command line ───────────────────────────────

def _updated(path: Path) -> str:
    try:
        return str((minischema.load_yaml(path.read_text(encoding="utf-8")) or {}).get("updated", "?"))
    except (OSError, yaml.YAMLError):
        return "unreadable"


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("skill", nargs="?", help="process name; the schema is state.schema.yaml beside the skill")
    ap.add_argument("--run", help="the run to act on (default: the run the patch names, else the only live run)")
    ap.add_argument("--person", help="whose run (default: this station's identity); an automaton passes its name")
    ap.add_argument("--patch", help="YAML file with the patch (default: stdin)")
    ap.add_argument("--reset", action="store_true", help="start the run from an empty state (a new run)")
    ap.add_argument("--show", action="store_true", help="print the run's state — the handover — and exit")
    ap.add_argument("--list", action="store_true", help="list the live runs and exit")
    ap.add_argument("--check", action="store_true", help="validate the run's file as it is and exit")
    ap.add_argument("--close", action="store_true", help="the run is over: remove its file (git keeps it)")
    ap.add_argument("--copy", metavar="DEST", help="write a copy of the run's state for a subagent and exit")
    ap.add_argument("--where", action="store_true", help="print where this person's runs live and exit")
    ap.add_argument("--schema", help="schema file (default: beside the skill)")
    ap.add_argument("--runs-dir", help="the folder of this person's runs (default: from the skill's owner)")
    ap.add_argument("--stage-paths", action="store_true",
                    help="print the changed state files of this person the committing chat carries, for the "
                         "pre-commit hook, and exit")
    ap.add_argument("--session", help="with --stage-paths: the committing chat (default: the session in the "
                                      "environment; none — a commit outside any session)")
    ap.add_argument("--root", help="repository root the data is read from and written to "
                                   "(default: the git root of the working directory)")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else default_root()

    if args.stage_paths:
        try:
            person = resolve_person(args.person, root=root)
        except SystemExit:
            return 0  # the hook must never block a commit; no identity, nothing to stage
        session = args.session if args.session is not None else current_session()
        try:
            stage, unclaimed = stage_plan(person, root, session or None)
        except Exception as exc:  # noqa: BLE001 — the hook must never block a commit
            print(f"⚠ Pre-commit: pliki stanu przebiegów nie dołożone — {type(exc).__name__}: {exc} "
                  f"(commit idzie dalej)", file=sys.stderr)
            return 0
        for path in stage:
            print(path)
        if unclaimed:
            print(unclaimed_note(unclaimed), file=sys.stderr)
        return 0
    if not args.skill:
        ap.error("the process (skill) name is required")

    directory = (Path(args.runs_dir) if args.runs_dir
                 else runs_dir(args.skill, resolve_person(args.person, root=root), root))
    schema_file = Path(args.schema) if args.schema else None
    live = live_runs(directory)

    if args.where:
        print(directory)
        return 0
    shape_schema = schema_if_any(args.skill, schema_file, root)
    shape = old_shape_problem(shape_schema, directory) if shape_schema else None
    if shape:
        print(f"state: {shape}", file=sys.stderr)
        return 1
    if args.list or (args.show and not args.run and len(live) > 1):
        if not live:
            print(f"state: no live run of {args.skill} ({directory})")
        for run in live:
            print(f"{run}  updated {_updated(directory / f'{run}.yaml')}  {_rel(directory / f'{run}.yaml', root)}")
        if args.show:
            print("state: several live runs — show one with --run")
        return 0
    if args.show or args.check or args.close or args.copy:
        run = args.run or (live[0] if len(live) == 1 else None)
        if run is None:
            print(f"state: no live run of {args.skill} ({directory})")
            return 0 if args.show else 1
        state_file = directory / f"{run}.yaml"
        if not state_file.exists():
            print(f"state: no run {run} of {args.skill} ({state_file})")
            return 0 if args.show else 1
        if args.show:
            print(state_file.read_text(encoding="utf-8"), end="")
            return 0
        if args.copy:
            dest = Path(args.copy)
            if dest.resolve().parent == directory.resolve():
                print("state: a copy goes outside the runs folder — it is not a run", file=sys.stderr)
                return 1
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(state_file, dest)
            print(f"state: copy of {args.skill} run {run} → {dest} (read it; the run itself is patched only here)")
            return 0
        if args.close:
            with locked(state_file):
                state_file.unlink()
            print(f"state: {args.skill} run {run} closed — {_rel(state_file, root)} removed (git keeps its history)")
            return 0
        schema = load_schema(schema_file or schema_path(args.skill, root), args.skill)
        current = minischema.load_yaml(state_file.read_text(encoding="utf-8")) or {}
        problems = minischema.validate(current.get("state"), schema["state"], schema["state"], "state")
        named = run_of(schema, current.get("state"))
        if named is not None and named != run:
            problems.append(f"state.{schema['run_key']}: {named!r}, but the file is run {run!r}")
        for p in problems:
            print(f"ERROR {p}")
        print(f"state: {args.skill} run {run} — {'valid' if not problems else f'{len(problems)} problem(s)'}")
        return 1 if problems else 0

    text = Path(args.patch).read_text(encoding="utf-8") if args.patch else sys.stdin.read()
    try:
        patch_doc = minischema.load_yaml(text)
    except yaml.YAMLError as exc:
        print(f"state: the patch is not valid YAML — {str(exc).splitlines()[0]}", file=sys.stderr)
        return 1
    try:
        if not isinstance(patch_doc, dict) or not patch_doc:
            raise Rejected(["a patch is a mapping with `state` and/or `notebook`"])
        schema = load_schema(schema_file or schema_path(args.skill, root), args.skill)
        run = pick_run(args.run, schema, patch_doc, directory)
        with locked(directory / f"{run}.yaml"):
            state, diff, path = apply(args.skill, patch_doc, run=run, reset=args.reset, root=root,
                                      directory=directory, schema_file=schema_file)
            write_atomic(path, state)
    except Rejected as exc:
        print(f"state: patch rejected, {args.skill} unchanged —", file=sys.stderr)
        for p in exc.problems:
            print(f"  {p}", file=sys.stderr)
        return 1
    shown = diff[:12] + ([f"… and {len(diff) - 12} more"] if len(diff) > 12 else [])
    print(f"state: {args.skill} run {run} updated ({len(diff)} change(s)) → {_rel(path, root)}")
    for line in shown:
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
