#!/usr/bin/env python3
"""Reserve a task number by pushing the new task to the remote's main branch.

    tools/py tools/task-reserve/reserve.py next  [--entity ENTITY] [--no-fetch] [--json]
    tools/py tools/task-reserve/reserve.py claim <task file>... [-m MESSAGE | -F FILE]
                                                 [--dry-run] [--json]

`next` prints the first free number, in the task contract's `id_scheme`: `sequential` — the
highest one held by a task file on the remote's main branch, in HEAD, in the working tree or in
the other sources the contract's `id_allocation` names (other branches by default; the shared
reader is tools/tasks/id_alloc.py `taken_ids`), plus one; `entity-random` —
`<prefix of --entity>-NNNN`, drawn until none of those holds it.
`claim` commits the named task files on top of the remote's main branch — not on the local
branch — and pushes that commit without force. The remote accepting it is the reservation. A
push it rejects because the branch moved means: fetch, recount, give the task a free number
when its own is taken — the next of the series for `<prefix>-<number>`, a new draw in the same
prefix for `<entity prefix>-NNNN` — rewrite the number in the task file, try again — up to the
configured number of attempts. The local branch then gets the same patch.

The reservation commit skips the repository's hooks, so it carries nothing but new task
files — absent from HEAD and from the remote, in a tasks/ directory the contract allows,
with a header the contract accepts and a title within the length standard (block 25 of
the pre-commit hook stands for the same check) — and its tree is checked for exactly that right before
`commit-tree`. There is no way to add any other file.

Exit codes: 0 — reserved (or, with --dry-run, reservable); 1 — reserved, but the local
commit is left to the agent; 2 — not reserved. The last line of the plain output is one
sentence saying what happened. Description and decisions: tools/task-reserve/README.md.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
TOOL_REPO = TOOL_DIR.parent.parent
NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
# Variables through which git points a process at one repository and one index; a call made
# from inside a hook would otherwise act on the hook's repository, or on an index that is gone.
GIT_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_COMMON_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX")
OPERATIONS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")

OK, LOCAL_LEFT, FAILED = 0, 1, 2
CHECK_REFUSED = 3          # the exit code with which the message check refuses, as in the hook
LOCAL_TRIES = 3            # attempts at giving the local branch the patch while other commits land
INDEX_LOCK_TRIES = 10
DEFAULT_MODE = "100644"


class Refusal(Exception):
    """The reservation cannot go ahead — a reason the agent acts on, not a failure of the system."""


class Failure(Exception):
    """The reservation did not go through for a reason on the system's side; it leaves a trace."""


# --- foundation modules -------------------------------------------------------------------

def _foundation(module: str, subdir: str):
    """A module of the foundation template, found in either layout: `tools/<subdir>`
    in a repository that consumes the template from a subdirectory, `tools/<subdir>` in one
    made from it — so this file goes unchanged from one to the other."""
    for d in (TOOL_REPO / "tools" / subdir, TOOL_REPO / "tools" / subdir):
        if (d / f"{module}.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            return __import__(module)
    raise RuntimeError(f"brak modułu fundamentu {module}.py (tools/{subdir}/ ani tools/{subdir}/)")


# --- configuration ------------------------------------------------------------------------

@dataclass
class Settings:
    remote: str
    branch: str
    schema: str
    scan_exclude: tuple
    max_attempts: int
    network_timeout: float
    pause: float
    registry_scope: str
    message_template: str
    message_template_many: str
    renumber_note: str
    message_check: str
    events_append: str


def load_settings(environ: dict | None = None) -> Settings:
    deployment = _foundation("deployment", "deployment")
    env = os.environ if environ is None else environ

    def get(key: str, var: str, default: str | None = None) -> str:
        extra = {} if default is None else {"default": default}
        return deployment.resolve(TOOL_DIR, key, var, environ=env, **extra)

    return Settings(
        remote=get("remote", "TASK_RESERVE_REMOTE"),
        # The main branch has one home for every tool (`main_branch` beside the deployment
        # reader); TASK_RESERVE_BRANCH overrides it for the reservation alone.
        branch=get("branch", "TASK_RESERVE_BRANCH", deployment.main_branch(environ=env)),
        schema=get("schema", "TASK_RESERVE_SCHEMA"),
        scan_exclude=tuple(p.strip() for p in get("scan_exclude", "TASK_RESERVE_SCAN_EXCLUDE", "").split(",")
                           if p.strip()),
        max_attempts=max(1, int(get("max_attempts", "TASK_RESERVE_MAX_ATTEMPTS"))),
        network_timeout=float(get("network_timeout_seconds", "TASK_RESERVE_NETWORK_TIMEOUT")),
        pause=max(0.0, float(get("pause_seconds", "TASK_RESERVE_PAUSE"))),
        registry_scope=get("registry_scope", "TASK_RESERVE_REGISTRY_SCOPE"),
        message_template=get("message_template", "TASK_RESERVE_MESSAGE_TEMPLATE"),
        message_template_many=get("message_template_many", "TASK_RESERVE_MESSAGE_TEMPLATE_MANY"),
        renumber_note=get("renumber_note", "TASK_RESERVE_RENUMBER_NOTE"),
        message_check=get("message_check", "TASK_RESERVE_MESSAGE_CHECK", ""),
        events_append=get("events_append", "TASK_RESERVE_EVENTS_APPEND", ""),
    )


@dataclass
class Contract:
    prefix: str          # the sequential series' prefix (`id_prefix`); may be empty under entity-random
    registry: str        # the registry's own tasks/ directory, repository-relative POSIX
    tasks_dir: str
    archive_dir: str
    exclude: tuple
    id_re: re.Pattern
    raw: dict            # the whole contract, as the generator and the linter read it
    registry_open: bool = True   # whether the registry takes new tasks (`registry_takes_tasks`)
    scheme: str = "sequential"   # how a new identifier is handed out (`id_scheme`)


def load_contract(root: Path, s: Settings) -> Contract:
    path = root / s.schema
    task_header = _foundation("task_header", "tasks")
    # Read the way every tool reads it (task_header.load_contract): a key in a shape the tools do
    # not know is refused here in the words the generator and the linter use.
    try:
        data = task_header.load_contract(path, root)
    except OSError as exc:
        raise Refusal(f"nie da się przeczytać kontraktu zadań {s.schema} ({exc.strerror or exc})") from exc
    except task_header.ContractError as exc:
        raise Refusal(f"kontrakt zadań {s.schema}: {exc}") from None
    try:
        scheme = task_header.id_scheme(data)
    except ValueError as exc:
        raise Refusal(f"kontrakt zadań {s.schema}: {exc}") from None
    prefix = str(data.get("id_prefix") or "").strip()
    if not prefix and scheme == "sequential":
        raise Refusal(f"kontrakt zadań {s.schema} nie ma pola id_prefix")
    # Both shapes are read whatever the scheme (task_header.py); the scheme only says how a new
    # number is handed out.
    return Contract(prefix=prefix, registry=str(data.get("registry_path") or "").strip("/"),
                    tasks_dir=str(data.get("entity_dir_name") or "tasks"),
                    archive_dir=str(data.get("archive_dir") or "_archive"),
                    exclude=s.scan_exclude, id_re=task_header.id_re(prefix or None), raw=data,
                    registry_open=data.get("registry_takes_tasks", True) is not False, scheme=scheme)


def header_problems(text: str, c: Contract, task_header) -> list[str]:
    """What the generator would refuse in this task's header — the same function it and the
    linter judge a header with (`task_header.problems`), against the same contract. The
    reservation commit skips the pre-commit hook, so the check the hook stands for is made here."""
    data = task_header.read(text)
    if isinstance(data, str):
        return [data]
    try:
        return [message for _kind, message in task_header.problems(data, c.raw)]
    except KeyError as exc:
        return [f"kontrakt zadań nie ma pola {exc} potrzebnego do sprawdzenia nagłówka"]
    except task_header.ContractError as exc:
        # A field validator of the contract that will not load or failed — the contract's fault,
        # not this task's: no reservation goes ahead on it.
        raise Refusal(f"kontrakt zadań: {exc}") from None


def title_problem(path: str, title: str) -> str | None:
    """A new task's title over the limit of the length standard, as one sentence for the
    agent — or None. The reservation commit skips the pre-commit hook, whose block 25 halts a new
    task title over its limit, so the check it stands for is made
    here, with the limit, the variant and the exclusions of `tools/context-lint/text_length.yaml`.
    A new task has no old text, so only the variant `report` lets an overrun through; a standard
    that cannot be read is no reason to refuse a reservation."""
    try:
        length = _foundation("text_length", "context-lint")
        settings = length.read_settings()
        limit = settings.limit(length.TASK_TITLE)
    except Exception:   # noqa: BLE001 — no standard here is no reason to refuse a reservation
        return None
    if settings.variant == "report" or len(title) <= limit:
        return None
    if any(path.startswith(prefix) for prefix in settings.exclude):
        return None
    return (f"tytuł zadania {path} ma {len(title)} znaków przy limicie {limit} (standard długości tekstów) — "
            f"skróć go do efektu zadania w jednym zdaniu, szczegół "
            f"przenieś do treści zadania i zarezerwuj numer jeszcze raz")


def allowed_task_dirs(root: Path, c: Contract) -> set[str]:
    """The tasks/ directories the contract allows — one per entity, and the registry's while it
    takes new tasks — as the generator resolves them, through the one module that answers where the
    entities are. A registry closed to new tasks (`registry_takes_tasks: false`) still counts when
    a number is given out: `is_task_path` reads it and its archive whatever this set holds."""
    layout = _foundation("layout", "tasks")
    dirs = {c.registry} if c.registry and c.registry_open else set()
    for d in layout.load(root, c.raw).task_dirs(c.tasks_dir):
        try:
            dirs.add(Path(os.path.realpath(d)).relative_to(Path(os.path.realpath(root))).as_posix())
        except ValueError:
            continue
    return dirs


# --- git ----------------------------------------------------------------------------------

@dataclass
class Run:
    code: int
    out: str
    err: str
    raw: bytes = b""
    timed_out: bool = False


def clean_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in GIT_REPO_VARS}
    env.update(LC_ALL="C", LANGUAGE="C", GIT_TERMINAL_PROMPT="0")
    env.update(extra or {})
    return env


def _end(proc: subprocess.Popen) -> None:
    """End a child and everything it started: fetch and push start helpers (ssh, the https
    remote) that would otherwise outlive the limit and keep their locks."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, **NO_WINDOW)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def git(root: Path, *args: str, input: bytes | None = None, env: dict | None = None,
        timeout: float | None = None) -> Run:
    kwargs = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                  env=clean_env(env), cwd=str(root), **NO_WINDOW)
    if os.name != "nt":
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(["git", *args], **kwargs)
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        _end(proc)
        out, err = proc.communicate()
        timed_out = True
    return Run(proc.returncode if proc.returncode is not None else -1,
               out.decode("utf-8", "replace").rstrip(), err.decode("utf-8", "replace").strip(),
               out, timed_out)


def last_line(text: str, limit: int = 160) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("hint:")]
    line = next((ln for ln in lines if ln.startswith(("fatal:", "error:", "!"))), lines[-1] if lines else "")
    return line if len(line) <= limit else line[: limit - 1] + "…"


def rev(root: Path, ref: str) -> str | None:
    r = git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return r.out.strip() if r.code == 0 and r.out.strip() else None


def entries_at(root: Path, ref: str | None, paths: list[str]) -> dict[str, tuple[str, str]]:
    """{path: (mode, blob)} for the paths present in `ref`."""
    if not ref or not paths:
        return {}
    r = git(root, "ls-tree", "-z", ref, "--", *paths)
    found = {}
    for rec in r.out.split("\0"):
        if not rec:
            continue
        meta, _, path = rec.partition("\t")
        mode, kind, blob = meta.split()
        if kind == "blob":
            found[path] = (mode, blob)
    return found


def blob_text(root: Path, blob: str) -> str:
    return git(root, "cat-file", "blob", blob).raw.decode("utf-8", "replace")


def hash_text(root: Path, path: str, text: str, write: bool = True) -> str:
    """The blob git would store for this text at this path — clean filters and line-ending
    conversion of the path applied, so a CRLF checkout reserves the same blob as LF."""
    args = ["hash-object", f"--path={path}", "--stdin"] + (["-w"] if write else [])
    r = git(root, *args, input=text.encode("utf-8"))
    if r.code:
        raise Failure(f"git hash-object {path}: {last_line(r.err)}")
    return r.out.strip()


def index_info(entries: dict[str, tuple[str, str]]) -> bytes:
    return b"".join(f"{mode} {blob}\t{path}\0".encode("utf-8") for path, (mode, blob) in entries.items())


def build_tree(root: Path, base: str | None, entries: dict[str, tuple[str, str]]) -> str:
    """The tree of `base` with `entries` put in, built on a temporary index — the real one,
    which other sessions' staged work may sit in, is not touched."""
    with tempfile.TemporaryDirectory(prefix="task-reserve-") as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        if base:
            r = git(root, "read-tree", base, env=env)
            if r.code:
                raise Failure(f"git read-tree: {last_line(r.err)}")
        r = git(root, "update-index", "-z", "--index-info", input=index_info(entries), env=env)
        if r.code:
            raise Failure(f"git update-index: {last_line(r.err)}")
        r = git(root, "write-tree", env=env)
        if r.code:
            raise Failure(f"git write-tree: {last_line(r.err)}")
        return r.out.strip()


def tree_changes(root: Path, parent: str, tree: str) -> list[tuple[str, str, str, str]]:
    """(status, new mode, new blob, path) for every path `tree` changes against `parent`."""
    r = git(root, "diff-tree", "-r", "-z", "--no-renames", "--no-commit-id", parent, tree)
    if r.code:
        raise Failure(f"git diff-tree: {last_line(r.err)}")
    fields, changes, i = r.out.split("\0"), [], 0
    while i < len(fields) - 1:
        meta, path = fields[i], fields[i + 1]
        i += 2
        if meta:
            _old_mode, new_mode, _old, blob, status = meta.lstrip(":").split()
            changes.append((status, new_mode, blob, path))
    return changes


def verify_tree(root: Path, parent: str, tree: str, items, c: Contract, task_header) -> None:
    """The last gate before `commit-tree`, on the tree itself rather than on what was meant to
    go into it: against its parent, the tree may only add the reserved task files — new paths
    in a tasks/ directory, as plain files, each with a header the contract accepts and the
    number the reservation settled on. Anything else and nothing is committed or pushed."""
    expected = {t.path: t for t in items}
    seen = set()
    for status, new_mode, blob, path in tree_changes(root, parent, tree):
        item = expected.get(path)
        if status != "A" or item is None or new_mode != DEFAULT_MODE or not is_task_path(path, c, task_header):
            raise Refusal(f"drzewo commita rezerwacji zmienia coś poza nowymi plikami zadań ({status} {path}) "
                          "— niczego nie wypchnąłem")
        text = blob_text(root, blob)
        problems = header_problems(text, c, task_header)
        if problems or header_id(text, c, task_header) != item.id:
            raise Refusal(f"plik zadania {path} w drzewie commita nie przechodzi sprawdzenia nagłówka "
                          f"({'; '.join(problems) or 'numer inny niż zarezerwowany'}) — niczego nie wypchnąłem")
        seen.add(path)
    if seen != set(expected):
        raise Refusal("drzewo commita rezerwacji nie niesie wszystkich plików zadań — niczego nie wypchnąłem")


def commit_tree(root: Path, tree: str, parent: str, message: str) -> str:
    r = git(root, "commit-tree", tree, "-p", parent, "-F", "-", input=message.encode("utf-8"))
    if r.code:
        raise Failure(f"git commit-tree: {last_line(r.err)}")
    return r.out.strip()


def fetch(root: Path, s: Settings) -> tuple[bool, str]:
    """The main branch by an explicit refspec: a clone in a cloud container may track only the
    session's branch."""
    r = git(root, "-c", "gc.auto=0", "-c", "maintenance.auto=false", "fetch", "--no-tags", "--quiet",
            s.remote, f"+refs/heads/{s.branch}:refs/remotes/{s.remote}/{s.branch}", timeout=s.network_timeout)
    if r.timed_out:
        return False, f"pobranie przekroczyło {s.network_timeout:g} s"
    if r.code:
        return False, f"pobranie się nie udało ({last_line(r.err) or f'kod {r.code}'})"
    return True, ""


def push(root: Path, s: Settings, sha: str) -> tuple[str, str]:
    """('ok' | 'rejected' | 'refused' | 'network', detail). `rejected` — the branch moved: a race,
    worth another attempt; `refused` — the remote refuses on policy (a protected branch, a hook),
    and another attempt would get the same answer."""
    r = git(root, "push", "--porcelain", s.remote, f"{sha}:refs/heads/{s.branch}", timeout=s.network_timeout)
    if r.timed_out:
        return "network", f"push przekroczył {s.network_timeout:g} s"
    if r.code == 0:
        return "ok", ""
    text = r.out + "\n" + r.err
    if "[remote rejected]" in text:
        return "refused", last_line(text)
    if "[rejected]" in text or "non-fast-forward" in text or "fetch first" in text:
        return "rejected", "gałąź na originie ruszyła się po pobraniu"
    return "network", last_line(r.err) or f"kod {r.code}"


def operation_in_progress(root: Path) -> str | None:
    git_dir = Path(git(root, "rev-parse", "--absolute-git-dir").out.strip() or root / ".git")
    for name in OPERATIONS:
        if (git_dir / name).exists():
            return name
    return None


# --- the registry as git sees it ----------------------------------------------------------

def is_task_path(path: str, c: Contract, task_header=None) -> bool:
    """A task file by its path — the rule of the number allocation (id_alloc.is_task_path): in the
    contract's tasks folder or its archive, under no hidden folder (the template's example entity
    lies in one) and under none of `scan_exclude`. `task_header` is kept for the callers' signature."""
    return _foundation("id_alloc", "tasks").is_task_path(path, c.raw, c.exclude)


def number(task_id: str, c: Contract) -> int | None:
    """The number of a sequential identifier — None for a drawn `<entity prefix>-NNNN`, which never
    moves the series on."""
    m = re.fullmatch(rf"{re.escape(c.prefix)}-(\d+)", task_id or "") if c.prefix else None
    return int(m.group(1)) if m else None


def header_id(text: str, c: Contract, task_header) -> str | None:
    found = task_header.header_id(text)
    return found if found and c.id_re.match(found) else None


def free_id(task_id: str, taken, top: int, c: Contract, path: str = "") -> tuple[str, int]:
    """(a free identifier for a task whose `task_id` is taken, the series' new top): the next of the
    series for a sequential one, a new draw in the same prefix for an entity-random one — the
    prefix says where the task was born, and stays. The draw is seeded by the number and the
    task's path, so `--dry-run` names the number the reservation then gives."""
    if number(task_id, c) is None and re.fullmatch(_foundation("task_header", "tasks").ENTITY_RANDOM_SHAPE,
                                                   task_id or ""):
        alloc = _foundation("id_alloc", "tasks")
        try:
            return alloc.redraw(task_id, taken, random.Random(f"{task_id}|{path}")), top
        except alloc.IdError as exc:
            raise Refusal(str(exc)) from None
    return f"{c.prefix}-{top + 1}", top + 1


def taken_numbers(root: Path, c: Contract, s: Settings) -> tuple[dict[str, set[str]], list[str]]:
    """({id: {paths}}, warnings) — every number the allocation's sources hold (id_alloc.taken_ids,
    D1 of the change `mechanizmy-rejestru-dla-instancji`): the working tree with its untracked task
    files (another session on this station may have written a task it has not committed yet), HEAD,
    the remote's main branch as last fetched, and other branches and worktrees as the contract's
    `id_allocation` says. Strict: a mandatory source that exists and cannot be read stops the
    reservation, which pushes the number to the remote's main branch."""
    alloc = _foundation("id_alloc", "tasks")
    try:
        return alloc.taken_ids(root, c.raw, strict=True, origin_ref=f"refs/remotes/{s.remote}/{s.branch}",
                               exclude=s.scan_exclude)
    except alloc.SourceUnreadable as exc:
        raise Failure(f"nie da się przeczytać zajętych numerów — {exc}") from None


def warn(lines, said: set[str]) -> None:
    """The allocation's warnings on standard error, each once — standard output is the reservation's
    answer, whose last line its callers read."""
    for line in lines:
        if line not in said:
            said.add(line)
            print(f"Numery: {line}", file=sys.stderr)


def highest(taken: dict[str, set[str]], c: Contract) -> int:
    return max([n for n in (number(k, c) for k in taken) if n is not None] or [0])


# --- next ---------------------------------------------------------------------------------

def next_id(root: Path, s: Settings, do_fetch: bool = True, entity: str | None = None) -> tuple[str, list[str]]:
    task_header = _foundation("task_header", "tasks")
    c = load_contract(root, s)
    prefix = None
    if c.scheme != "sequential":
        alloc = _foundation("id_alloc", "tasks")
        if not entity:
            raise Refusal("kontrakt zadań ma `id_scheme: entity-random` — numer losuje się w prefiksie "
                          "encji, w której zadanie się rodzi; podaj --entity <folder encji> (albo `company`)")
        layout = _foundation("layout", "tasks").load(root, c.raw)
        if entity == "company":
            company = layout.company_entity()
            if company is None:
                raise Refusal("kontrakt zadań nie nazywa Firmy (`company:`) albo jej folderu nie ma")
            target = company
        else:
            target = Path(entity) if Path(entity).is_absolute() else root / entity
        try:
            prefix = alloc.entity_prefix(root, c.raw, target, layout)
        except alloc.IdError as exc:
            raise Refusal(str(exc)) from None
    notes = []
    if do_fetch:
        ok, why = fetch(root, s)
        if not ok:
            notes.append(f"Originu nie da się pobrać — {why}; numer z widoku lokalnego (ostatnie pobranie, "
                         "HEAD, katalog roboczy), rezerwacja (`claim`) go sprawdzi.")
    taken, warnings = taken_numbers(root, c, s)
    notes.extend(f"Numery: {w}" for w in warnings)
    if prefix is None:
        return f"{c.prefix}-{highest(taken, c) + 1}", notes
    try:
        return alloc.draw(prefix, taken), notes
    except alloc.IdError as exc:
        raise Refusal(str(exc)) from None


# --- claim --------------------------------------------------------------------------------

@dataclass
class Item:
    path: str
    was: str
    id: str
    title: str


@dataclass
class Result:
    code: int
    sentence: str
    tasks: list[Item] = field(default_factory=list)
    attempts: int = 0
    commit: str | None = None
    local: str | None = None
    lines: list[str] = field(default_factory=list)

    def as_json(self) -> dict:
        word = {OK: "ok", LOCAL_LEFT: "no-local-commit", FAILED: "failed"}[self.code]
        return {"result": word, "tasks": [{"path": t.path, "id": t.id, "was": t.was} for t in self.tasks],
                "commit": self.commit, "local": self.local, "attempts": self.attempts,
                "notes": self.lines, "sentence": self.sentence}


def relative(root: Path, path: str | os.PathLike) -> str:
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    p = Path(os.path.realpath(p))
    try:
        return p.relative_to(Path(os.path.realpath(root))).as_posix()
    except ValueError as exc:
        raise Refusal(f"{path} leży poza repozytorium {root.as_posix()}") from exc


def read_text(root: Path, path: str) -> str:
    try:
        return (root / path).read_bytes().decode("utf-8")
    except FileNotFoundError as exc:
        raise Refusal(f"nie ma pliku {path}") from exc
    except UnicodeDecodeError as exc:
        raise Refusal(f"{path} nie jest w UTF-8") from exc


def write_text(root: Path, path: str, text: str) -> None:
    (root / path).write_bytes(text.encode("utf-8"))


def scope_of(path: str, c: Contract, s: Settings) -> str:
    dirs = path.split("/")[:-1]
    if "/".join(dirs) == c.registry or len(dirs) < 2:
        return s.registry_scope
    return dirs[-2]


def number_pattern(old_ids) -> re.Pattern:
    alternatives = "|".join(re.escape(i) for i in sorted(old_ids, key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9_-])({alternatives})(?![0-9A-Za-z_])")


def rewrite(text: str, mapping: dict[str, str]) -> str:
    """Every old number in one pass, so 8→9 and 9→10 never chain into 8→10."""
    if not mapping:
        return text
    return number_pattern(mapping).sub(lambda m: mapping[m.group(1)], text)


def render_message(base: str | None, items: list[Item], scope: str, s: Settings) -> str:
    if base is None:
        if len(items) == 1:
            base = s.message_template.replace("{title}", items[0].title)
        else:
            base = s.message_template_many
        base = base.replace("{scope}", scope)
    ids = ", ".join(t.id for t in items)
    message = base.replace("{id}", ids).replace("{title}", "”, „".join(t.title for t in items))
    message = rewrite(message, {t.was: t.id for t in items if t.was != t.id})
    notes = [s.renumber_note.replace("{old}", t.was).replace("{new}", t.id) for t in items if t.was != t.id]
    subject, sep, rest = message.strip("\n").partition("\n")
    body = rest.strip("\n")
    subject, whole = fit_subject(subject, [t.title for t in items])
    parts = [subject] + (["\n".join(notes)] if notes else []) + ([whole] if whole else []) + ([body] if body else [])
    return "\n\n".join(parts) + "\n"


def fit_subject(subject: str, titles: list[str]) -> tuple[str, str | None]:
    """The subject of the reservation commit within the title limit of the length standard
   : the title of a single reserved task is cut first, the rest of the line only
    if it must be. Returns the subject and, when it was cut, the whole line for the body — a
    reservation commit skips the hooks, so nothing else would hold it to the limit."""
    try:
        length = _foundation("text_length", "context-lint")
        limit = length.read_settings().limit(length.COMMIT_TITLE)
    except Exception:   # noqa: BLE001 — no standard here is no reason to refuse a reservation
        return subject, None
    if len(subject) <= limit:
        return subject, None
    cut = subject
    if len(titles) == 1 and titles[0] and titles[0] in subject:
        spare = len(subject) - len(titles[0])
        cut = subject.replace(titles[0], length.fit(titles[0], max(20, limit - spare)), 1)
    if len(cut) > limit:
        cut = length.fit(cut, limit)
    return cut, subject


def check_message(root: Path, s: Settings, head: str | None, entries: dict[str, tuple[str, str]],
                  message: str, lines: list[str]) -> None:
    """The commit-msg hook's check of the message — a note for the owner of somebody else's
    task — run on a temporary index holding HEAD and the reservation's files, so the check sees
    in `git diff --cached` exactly what the reservation commits."""
    if not s.message_check:
        return
    script = root / s.message_check
    if not script.is_file():
        lines.append(f"Sprawdzenie opisu commita pominięte: brak {s.message_check}.")
        return
    with tempfile.TemporaryDirectory(prefix="task-reserve-check-") as tmp:
        index = Path(tmp) / "index"
        env = {"GIT_INDEX_FILE": str(index)}
        if head:
            git(root, "read-tree", head, env=env)
        git(root, "update-index", "-z", "--index-info", input=index_info(entries), env=env)
        msg = Path(tmp) / "COMMIT_EDITMSG"
        msg.write_bytes(message.encode("utf-8"))
        try:
            r = subprocess.run([sys.executable, str(script), str(msg)], cwd=str(root), env=clean_env(env),
                               capture_output=True, timeout=120, **NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as exc:
            lines.append(f"Sprawdzenie opisu commita nie zadziałało ({exc}) — rezerwacja idzie dalej.")
            return
    err = r.stderr.decode("utf-8", "replace").strip()
    if r.returncode == CHECK_REFUSED:
        lines.extend(ln for ln in err.splitlines() if ln.strip())
        raise Refusal("sprawdzenie opisu commita odmówiło (" + (last_line(err, 120) or "kod 3")
                      + ") — popraw opis według komunikatu wyżej i powtórz")
    if r.returncode:
        lines.append(f"Sprawdzenie opisu commita zakończyło się kodem {r.returncode} — rezerwacja idzie dalej.")


def record_failure(root: Path, s: Settings, items: list[Item], why: str) -> str:
    """A reservation that did not go through is a problem of the system: it leaves an entry in
    the events ledger, where it can be taken up — not only a sentence in a reply."""
    if not s.events_append:
        return ""
    script = root / s.events_append
    if not script.is_file():
        return f"Śladu w dzienniku zdarzeń nie zapisałem: brak {s.events_append}."
    entry = {"typ": "przebieg_synchronizacji", "encja": ".", "system": f"git/{s.remote}"[:120],
             "wynik": "blad", "co": f"rezerwacja numeru {', '.join(t.id for t in items)} nie przeszła: {why}"[:300]}
    if items:
        entry["zadanie"] = items[0].id
        entry["ref"] = items[0].path
    try:
        r = subprocess.run([sys.executable, str(script), "--root", str(root)],
                           input=json.dumps(entry, ensure_ascii=False).encode("utf-8"),
                           capture_output=True, timeout=30, cwd=str(root), env=clean_env(), **NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Śladu w dzienniku zdarzeń nie zapisałem: {exc}."
    if r.returncode:
        return ("Śladu w dzienniku zdarzeń nie zapisałem: "
                + (last_line(r.stderr.decode("utf-8", "replace")) or f"kod {r.returncode}") + ".")
    return ""


def prepare(root: Path, c: Contract, s: Settings, task_header, paths, head: str) -> tuple[list[Item], str]:
    """The named files, each checked to be what a reservation may carry: a new task — absent
    from HEAD, so its only commit is the reservation's — in a tasks/ directory the contract
    allows, with a header the contract accepts. A reservation carries nothing else."""
    items: list[Item] = []
    allowed = allowed_task_dirs(root, c)
    for raw in dict.fromkeys(relative(root, p) for p in paths):
        if not is_task_path(raw, c, task_header):
            raise Refusal(f"{raw} nie jest plikiem zadania (plik .md w katalogu {c.tasks_dir}/ encji albo rejestru)")
        if raw.split("/")[-2] == c.archive_dir:
            raise Refusal(f"{raw} leży w archiwum — rezerwuje się numer nowego zadania")
        if c.registry and not c.registry_open and raw.rsplit("/", 1)[0] == c.registry:
            raise Refusal(f"{raw} leży wprost w rejestrze bez encji ({c.registry}/), a rejestr nie przyjmuje "
                          "nowych zadań (registry_takes_tasks: false w kontrakcie zadań) — zapisz zadanie "
                          f"w {c.tasks_dir}/ najwęższej encji, do której należy: projektu, działu albo Firmy")
        if raw.rsplit("/", 1)[0] not in allowed:
            raise Refusal(f"{raw} leży w katalogu {c.tasks_dir}/, którego kontrakt zadań nie dopuszcza "
                          "(ani rejestr, ani encja)")
        text = read_text(root, raw)
        tid = header_id(text, c, task_header)
        if not tid:
            shapes = (f"{c.prefix}-<liczba> albo " if c.prefix else "") + "<prefiks encji>-NNNN"
            raise Refusal(f"{raw} nie ma w nagłówku numeru w postaci {shapes}")
        problems = header_problems(text, c, task_header)
        if problems:
            raise Refusal(f"nagłówek {raw} łamie kontrakt zadań: {'; '.join(problems)}")
        data = task_header.read(text)
        title = str(data.get("title") or "").strip()
        too_long = title_problem(raw, title)
        if too_long:
            raise Refusal(too_long)
        items.append(Item(path=raw, was=tid, id=tid, title=title or raw.split("/")[-1][:-3]))
    if not items:
        raise Refusal("nie podano pliku zadania")
    scopes = {scope_of(t.path, c, s) for t in items}
    if len(scopes) > 1:
        raise Refusal(f"zadania z różnych scope'ów ({', '.join(sorted(scopes))}) — commit ma jeden scope, "
                      "zarezerwuj je osobno")
    committed = sorted(entries_at(root, head, [t.path for t in items]))
    if committed:
        raise Refusal(f"{', '.join(committed)} jest już w commicie lokalnym — rezerwuje się wyłącznie nowe zadanie, "
                      "przed pierwszym commitem; numer zacommitowanego zadania sprawdza synchronizacja "
                      "(skill sa-sync-git, krok 5c)")
    return items, scopes.pop()


def claim(root: Path | str, paths, message: str | None = None, settings: Settings | None = None,
          dry_run: bool = False, before_push=None) -> Result:
    root = Path(os.path.realpath(root))
    s = settings or load_settings()
    lines: list[str] = []
    items: list[Item] = []
    said: set[str] = set()
    attempt = 0
    try:
        task_header = _foundation("task_header", "tasks")
        c = load_contract(root, s)
        head = rev(root, "HEAD")
        if head is None:
            raise Refusal("repozytorium nie ma jeszcze commita (HEAD)")
        items, scope = prepare(root, c, s, task_header, paths, head)
        files = [t.path for t in items]

        first = {p: (DEFAULT_MODE, hash_text(root, p, read_text(root, p))) for p in files}
        check_message(root, s, head, first, render_message(message, items, scope, s), lines)

        last_why = ""
        network_failures = 0
        # Pushes whose answer was lost — a timeout or a broken connection after the remote may
        # already have taken the commit. The next fetch says whether it did.
        unanswered: list[tuple[str, str, dict, str]] = []
        while attempt < s.max_attempts:
            attempt += 1
            ok, why = fetch(root, s)
            if not ok:
                last_why = why
                network_failures += 1
                pause(s, network_failures)
                continue
            tip = rev(root, f"refs/remotes/{s.remote}/{s.branch}")
            if tip is None:
                raise Refusal(f"origin nie ma gałęzi {s.branch}")
            for sent, base, sent_entries, sent_message in unanswered:
                if git(root, "merge-base", "--is-ancestor", sent, tip).code == 0:
                    lines.append(f"Push z próby bez odpowiedzi jednak przeszedł ({sent[:7]} jest na "
                                 f"{s.remote}/{s.branch}) — bez nowego commita.")
                    return finish(root, s, items, sent_entries, sent, base, sent_message, attempt, lines)

            # Who holds which number — every source of the allocation, read again after each fetch.
            taken, warnings = taken_numbers(root, c, s)
            warn(warnings, said)
            top = highest(taken, c)
            plan: dict[str, str] = {}
            assigned: set[str] = set()
            for t in items:
                holders = taken.get(t.id, set()) - {t.path}
                if holders or t.id in assigned:
                    plan[t.path], top = free_id(t.id, set(taken) | assigned, top, c, t.path)
                assigned.add(plan.get(t.path, t.id))

            # A new task is new on the remote too: a path the remote already holds is another
            # task's, or an earlier reservation of this one — never something to overwrite.
            on_remote = sorted(entries_at(root, tip, files))
            if on_remote:
                raise Refusal(f"ścieżka {', '.join(on_remote)} jest już na {s.remote}/{s.branch} — inne zadanie "
                              "albo wcześniejsza rezerwacja tego; zmień nazwę pliku albo sprawdź origin")

            # The texts after renumbering — the task files are new, so every line is this reservation's.
            mapping = {t.id: plan[t.path] for t in items if t.path in plan}
            texts = {p: rewrite(read_text(root, p), mapping) for p in files}
            entries = {p: (DEFAULT_MODE, hash_text(root, p, texts[p], write=not dry_run)) for p in files}

            if dry_run:
                for t in items:
                    t.id = plan.get(t.path, t.id)
                changed = [t for t in items if t.id != t.was]
                what = (", ".join(f"{t.was} → {t.id} ({t.path})" for t in changed) if changed
                        else ", ".join(f"{t.id} wolny" for t in items))
                return Result(OK, f"Rezerwacja dałaby {', '.join(t.id for t in items)} na {s.remote}/{s.branch} "
                                  f"— {what}; niczego nie zmieniłem.", items, attempt, lines=lines)

            for p in files:
                if texts[p] != read_text(root, p):
                    write_text(root, p, texts[p])
            for t in items:
                if t.path in plan:
                    lines.append(f"Numer {t.id} z {t.path} jest zajęty — plik przenumerowany na {plan[t.path]}.")
                    t.id = plan[t.path]

            tree = build_tree(root, tip, entries)
            final_message = render_message(message, items, scope, s)
            verify_tree(root, tip, tree, items, c, task_header)
            commit = commit_tree(root, tree, tip, final_message)
            if before_push:
                before_push(attempt)
            kind, detail = push(root, s, commit)
            if kind == "ok":
                git(root, "update-ref", f"refs/remotes/{s.remote}/{s.branch}", commit, tip)
                return finish(root, s, items, entries, commit, tip, final_message, attempt, lines)
            last_why = detail
            if kind == "refused":
                raise Failure(f"odmowa serwera przy pushu na {s.branch} ({detail}) — kolejna próba dałaby to samo")
            if kind == "rejected":
                if s.pause:
                    time.sleep(random.uniform(0, s.pause))
                continue
            unanswered.append((commit, tip, entries, final_message))
            network_failures += 1
            pause(s, network_failures)
        if unanswered and fetch(root, s)[0]:
            # One look past the limit, not one more attempt: a lost answer must not be reported
            # as a failed reservation when the commit is standing on the remote.
            tip = rev(root, f"refs/remotes/{s.remote}/{s.branch}")
            for sent, base, sent_entries, sent_message in unanswered:
                if tip and git(root, "merge-base", "--is-ancestor", sent, tip).code == 0:
                    lines.append(f"Push z próby bez odpowiedzi jednak przeszedł ({sent[:7]}).")
                    return finish(root, s, items, sent_entries, sent, base, sent_message, attempt, lines)
        raise Failure(f"limit {s.max_attempts} prób wyczerpany, ostatnia: {last_why}")
    except Refusal as exc:
        return Result(FAILED, f"Nie zarezerwowano: {exc}.", items, attempt, lines=lines)
    except Exception as exc:  # noqa: BLE001 — a failure of the system, Failure or not, leaves a trace
        why = str(exc) if isinstance(exc, Failure) else f"awaria skryptu ({type(exc).__name__}: {exc})"
        note = record_failure(root, s, items, why)
        if note:
            lines.append(note)
        ids = ", ".join(t.id for t in items) or "numeru"
        trace = ("śladu w dzienniku zdarzeń nie zapisałem (powód wyżej)" if note
                 else "ślad w dzienniku zdarzeń" if s.events_append else "bez śladu w dzienniku (nie skonfigurowano)")
        return Result(FAILED, f"Nie zarezerwowano {ids}: {why}. Plik zostaje z numerem tymczasowym — kolizję "
                              f"rozstrzygnie synchronizacja; {trace}.", items, attempt, lines=lines)


def pause(s: Settings, failures: int) -> None:
    if s.pause:
        time.sleep(min(s.pause * 2 ** (failures - 1), 30))


def finish(root: Path, s: Settings, items: list[Item], entries: dict[str, tuple[str, str]], commit: str | None,
           tip: str, message: str, attempt: int, lines: list[str]) -> Result:
    ids = ", ".join(t.id for t in items)
    renumbered = [t for t in items if t.id != t.was]
    where = f"{s.remote}/{s.branch}" + (f" (commit {commit[:7]}, próba {attempt} z {s.max_attempts})" if commit else "")
    head_note = (" — " + "; ".join(f"numer {t.was} był zajęty, plik ma teraz {t.id}" for t in renumbered)
                 if renumbered else "")
    state, detail = integrate(root, entries, commit, tip, message)
    subject = message.partition("\n")[0]
    if state in ("ff", "commit"):
        branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD").out.strip()
        lines.append(f"[{branch} {detail[:7]}] {subject}")
        local = ("gałąź lokalna stoi na tym commicie" if state == "ff"
                 else "gałąź lokalna dostała commit o tej samej łatce")
        return Result(OK, f"Zarezerwowano {ids} na {where}{head_note}; {local}.", items, attempt, commit, state, lines)
    if state == "already":
        return Result(OK, f"Zarezerwowano {ids} na {where}{head_note}; gałąź lokalna już ma te pliki.",
                      items, attempt, commit, state, lines)
    if commit:
        lines.append(f"[{s.remote}/{s.branch} {commit[:7]}] {subject}")
    paths = " ".join(t.path for t in items)
    return Result(LOCAL_LEFT, f"Zarezerwowano {ids} na {where}{head_note}, ale commitu lokalnego nie zrobiłem: "
                              f"{detail} — zacommituj plik sam (`git commit -- {paths}`).",
                  items, attempt, commit, "pominiety", lines)


def integrate(root: Path, entries: dict[str, tuple[str, str]], commit: str | None, tip: str,
              message: str) -> tuple[str, str]:
    """Give the current branch the reservation's patch: the reservation commit itself when the
    branch stood where it was built, else a commit with the identical patch on HEAD — a rebase
    drops it as already upstream, a merge takes both sides cleanly. The index gets the entries
    first, the branch moves second: the other order would leave, for a moment, a deletion
    staged against the new HEAD."""
    op = operation_in_progress(root)
    if op:
        return "skipped", f"w katalogu trwa operacja gita ({op})"
    branch = git(root, "symbolic-ref", "--quiet", "HEAD")
    if branch.code:
        return "skipped", "HEAD jest odłączony"
    ref = branch.out.strip()
    for _ in range(LOCAL_TRIES):
        head = rev(root, "HEAD")
        have = entries_at(root, head, list(entries))
        if all(have.get(p, (None, None))[1] == blob for p, (_, blob) in entries.items()):
            return "already", head or ""
        if commit and head == tip:
            new = commit
        else:
            tree = build_tree(root, head, entries)
            changes = tree_changes(root, head, tree)
            if sorted((st, p) for st, _m, _b, p in changes) != sorted(("A", p) for p in entries):
                return "skipped", "commit lokalny niósłby coś poza dodaniem plików rezerwacji"
            new = commit_tree(root, tree, head, message)
        staged = None
        for _ in range(INDEX_LOCK_TRIES):
            staged = git(root, "update-index", "-z", "--index-info", input=index_info(entries))
            if staged.code == 0 or "index.lock" not in staged.err:
                break
            time.sleep(0.2)
        if staged is None or staged.code:
            return "skipped", f"indeks nie przyjął plików ({last_line(staged.err) if staged else '—'})"
        if git(root, "update-ref", ref, new, head).code == 0:
            return ("ff" if new == commit else "commit"), new
    return "skipped", "gałąź lokalna ruszała się przy każdej próbie"


# --- command line -------------------------------------------------------------------------

def _readable() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        except (AttributeError, ValueError, OSError):
            pass


def toplevel(start: Path) -> Path:
    r = git(start, "rev-parse", "--show-toplevel")
    if r.code:
        raise SystemExit(f"{start} nie jest w repozytorium gita")
    return Path(r.out.strip())


def main(argv: list[str] | None = None) -> int:
    _readable()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    nx = sub.add_parser("next", help="the first free task number over origin, HEAD and the working tree")
    nx.add_argument("--no-fetch", action="store_true", help="count from the last fetch, without the network")
    nx.add_argument("--entity", default=None,
                    help="under `id_scheme: entity-random`: the entity folder the task is born in, or `company`")
    cl = sub.add_parser("claim", help="reserve the numbers of new task files by a push to origin")
    cl.add_argument("paths", nargs="+", help="new task files — the only files a reservation commit carries")
    msg = cl.add_mutually_exclusive_group()
    msg.add_argument("-m", "--message", help="commit message; {id} and {title} are filled in")
    msg.add_argument("-F", "--file", help="commit message from a file")
    cl.add_argument("--dry-run", action="store_true", help="say what the reservation would do, change nothing")
    for p in (nx, cl):
        p.add_argument("--root", default=None, help="repository root (default: the one the working directory is in)")
        p.add_argument("--json", action="store_true", help="one JSON object instead of lines")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve() if args.root else toplevel(Path.cwd())
    try:
        settings = load_settings()
    except Exception as exc:  # noqa: BLE001 — a broken configuration is reported, not raised
        print(f"Konfiguracja rezerwacji nie da się przeczytać: {exc}", file=sys.stderr)
        return FAILED

    if args.cmd == "next":
        try:
            found, notes = next_id(root, settings, do_fetch=not args.no_fetch, entity=args.entity)
        except (Refusal, Failure) as exc:
            print(f"Nie policzyłem numeru: {exc}.", file=sys.stderr)
            return FAILED
        for note in notes:
            print(note, file=sys.stderr)
        print(json.dumps({"id": found, "notes": notes}, ensure_ascii=False) if args.json else found)
        return OK

    message = args.message
    if args.file:
        message = Path(args.file).read_text(encoding="utf-8")
    cwd = Path.cwd()
    paths = [str((cwd / p) if not Path(p).is_absolute() else Path(p)) for p in args.paths]
    res = claim(root, paths, message=message, settings=settings, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(res.as_json(), ensure_ascii=False))
    else:
        for line in res.lines:
            print(line)
        print(res.sentence)
    return res.code


if __name__ == "__main__":
    sys.exit(main())
