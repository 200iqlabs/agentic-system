#!/usr/bin/env python3
"""
Where a new task identifier's prefix comes from, and how a free number is drawn.

The task contract's `id_scheme` says how a repository hands out identifiers:

- `sequential` (the default — no key): `<id_prefix>-<number>`, the highest number of the
  repository's one series plus one (regen.py `next_id`);
- `entity-random`: `<entity prefix>-NNNN`, a number from 1000–9999 drawn at random and taken only
  when no task holds it — live or archived, in the working tree or on the tip of the origin's main
  branch as last fetched. A drawn number that is taken is drawn again, up to DRAW_ATTEMPTS times.

The entity prefix names the entity the task was BORN in, and stays when the task moves (an
identifier never changes): the company — `prefix` in its declaration (`<company>/company.yaml`);
a department — `number_prefix` in its marker (`box.yaml`) when the marker has one, else its
`prefix`; a project or a collection entity — its department's; a task in the registry with no
entity (only while the contract lets the registry take tasks) — the contract's `foundation_prefix`.
`number_prefix` exists for a department whose numbers should say something other than what its
skills and roles are called (`prefix` stays the start of their names). An entity without a prefix
is refused with what to fill in, never given a guessed prefix; `number_prefix` is held to the same
shape as every prefix.

What reads identifiers accepts both shapes whatever the scheme (task_header.py holds the shapes).
Which numbers are spoken for is answered here too, once for every tool that hands one out
(`taken_ids`, decision D1 of the change `mechanizmy-rejestru-dla-instancji`): the working tree,
HEAD and the tip of the origin's main branch always (the mandatory sources), every other branch and
the HEAD of every other worktree unless the contract's `id_allocation.branches` is false — through
the task files their commits outside the mandatory sources added or changed — and the task files on
the disk of other worktrees when `id_allocation.worktrees` is true.

This module only answers questions — it writes nothing and prints nothing outside its command line:

    tools/py tools/tasks/id_alloc.py check [--root ROOT] [--schema SCHEMA]
        exit 0 — the contract's scheme can hand out identifiers (sequential: `id_prefix` is not the
        template's `REPO`; entity-random: the company declares its prefix) and no two entities
        declare the same prefix; 1 — what is missing or in conflict, in one line (the onboarding probe
        `org-id-prefix` and the linter's check #15 ask the same); 2 — the contract cannot be read.
    tools/py tools/tasks/id_alloc.py prefixes [--root ROOT] [--schema SCHEMA]
        the entity prefixes the repository declares, one per line: `<prefix>\t<where it is declared>`
        — for a department the marker and the key the prefix came from, `(prefix)` or `(number_prefix)`.
        A declaration that is no valid prefix, and a prefix two entities declare, are named on stderr.
"""

from __future__ import annotations

import argparse
import os
import random
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import layout as layout_mod  # noqa: E402 — the one answer to "where are the entities"
import task_header  # noqa: E402 — the shapes of an identifier

SEQUENTIAL, ENTITY_RANDOM = task_header.ID_SCHEMES
COMPANY_FILE = layout_mod.COMPANY_DECLARATION   # the company's declaration, as the skill validator reads it
PLACEHOLDER_PREFIX = "REPO"            # the template's own `id_prefix`, changed at setup (sequential)
LOW, HIGH = 1000, 9999                 # four digits, no leading zero
DRAW_ATTEMPTS = 200
PREFIX_RE = re.compile(rf"^{task_header.ENTITY_PREFIX_SHAPE}$")
PREFIX_KEY, NUMBER_PREFIX_KEY = "prefix", "number_prefix"   # the marker keys a department's number prefix is read from

# The draws. A module attribute so a test can put a seeded generator in its place.
RNG: random.Random = random.SystemRandom()


class IdError(Exception):
    """No identifier can be handed out — the message says what to fill in."""


def rel(root: Path, path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def scheme(contract: dict) -> str:
    """The contract's scheme; an unknown value is an IdError, not a silent `sequential`."""
    try:
        return task_header.id_scheme(contract)
    except ValueError as exc:
        raise IdError(str(exc)) from None


def _checked(prefix, where: str) -> str | None:
    if prefix in (None, ""):
        return None
    prefix = str(prefix).strip()
    if not PREFIX_RE.fullmatch(prefix):
        raise IdError(f"prefix `{prefix}` in {where} is not a lowercase word (letters and digits, "
                      "words joined by `-`, each starting with a letter) — an identifier "
                      f"`{prefix}-NNNN` would not be read as one")
    return prefix


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise IdError(f"{path.as_posix()} cannot be read ({exc.__class__.__name__})") from None
    return data if isinstance(data, dict) else {}


def department_prefix(root: Path, dept) -> tuple[str | None, str]:
    """The prefix a department's task numbers are drawn under, and the marker key it came from:
    `number_prefix` when the marker has one, else `prefix`. (None, `prefix`) when it has neither;
    IdError when the value is not a lowercase word."""
    marker = rel(root, dept.marker)
    if dept.number_prefix:
        return _checked(dept.number_prefix, f"{marker} (`{NUMBER_PREFIX_KEY}`)"), NUMBER_PREFIX_KEY
    return _checked(dept.prefix, marker), PREFIX_KEY


def company_prefix(root: Path, contract: dict, layout=None) -> str | None:
    """The `prefix` of the company's declaration, None when there is no company or no prefix."""
    lay = layout or layout_mod.load(Path(root), contract)
    company = lay.company_entity()
    if company is None:
        return None
    path = company / COMPANY_FILE
    return _checked(_read_yaml(path).get("prefix"), rel(root, path))


def foundation_prefix(contract: dict) -> str | None:
    return _checked(contract.get("foundation_prefix"), "the task contract (`foundation_prefix`)")


def is_registry(root: Path, contract: dict, entity: Path) -> bool:
    """Whether `entity` names the registry with no entity — its tasks/ directory or the folder above."""
    registry = contract.get("registry_path")
    if not registry:
        return False
    reg = (Path(root) / str(registry)).resolve()
    e = Path(entity).resolve()
    tasks = str(contract.get("entity_dir_name") or "tasks")
    return e == reg or (e / tasks) == reg


def entity_prefix(root: Path, contract: dict, entity: Path, layout=None) -> str:
    """The prefix a task born in `entity` (an entity folder) carries — or IdError saying what to fill in."""
    root = Path(root)
    lay = layout or layout_mod.load(root, contract)
    e = (entity if Path(entity).is_absolute() else root / entity).resolve()
    shown = rel(root, e)
    if is_registry(root, contract, e):
        found = foundation_prefix(contract)
        if found is None:
            raise IdError(f"`{shown}` is the registry with no entity, and the task contract has no "
                          "`foundation_prefix` — add it, or write the task in the entity it belongs to")
        return found
    company = lay.company_entity()
    if company is not None and (e == company.resolve() or company.resolve() in e.parents):
        found = company_prefix(root, contract, lay)
        if found is None:
            raise IdError(f"the company declares no `prefix` — write `prefix: <word>` into "
                          f"{rel(root, company / COMPANY_FILE)} (the setup skill asks for it)")
        if e != company.resolve() and e not in {p.resolve() for p in lay.folder_entities()}:
            raise IdError(f"`{shown}` is not an entity of the company — name the company, one of "
                          "its projects or a collection entity")
        return found
    for dept in lay.departments:
        d = dept.path.resolve()
        if e == d or d in e.parents:
            found, _key = department_prefix(root, dept)
            if found is None:
                raise IdError(f"department `{dept.name}` declares no `prefix` — write `prefix: <word>` "
                              f"into {rel(root, dept.marker)} (`number_prefix: <word>` instead, when its task "
                              "numbers should carry a word other than its skills')")
            if e != d and e.resolve() not in {p.resolve() for p in lay.folder_entities()}:
                raise IdError(f"`{shown}` is not an entity of department `{dept.name}` — name the "
                              "department, one of its projects or a collection entity")
            return found
    raise IdError(f"`{shown}` is not an entity with a prefix — name the company, a department, a "
                  "project or a collection entity (an entity of a flat scope root has no prefix of its own)")


def declared_prefixes(root: Path, contract: dict, layout=None) -> tuple[list[tuple[str, str]], list[str]]:
    """The entity prefixes the repository declares, each with the place that declares it, and the
    declarations that are no valid prefix: `([(prefix, where), …], [problem, …])`. The company's first,
    then each department's (the one its numbers are drawn under, department_prefix(), `where` naming
    the marker key), then the foundation's."""
    lay = layout or layout_mod.load(Path(root), contract)
    found: list[tuple[str, str]] = []
    problems: list[str] = []
    try:
        company = company_prefix(root, contract, lay)
    except IdError as exc:
        company = None
        problems.append(str(exc))
    if company:
        found.append((company, rel(root, lay.company / COMPANY_FILE)))
    for dept in lay.departments:
        try:
            value, key = department_prefix(root, dept)
        except IdError as exc:
            problems.append(str(exc))
            continue
        if value:
            found.append((value, f"{rel(root, dept.marker)} ({key})"))
    try:
        foundation = foundation_prefix(contract)
    except IdError as exc:
        foundation = None
        problems.append(str(exc))
    if foundation:
        found.append((foundation, "task contract (foundation_prefix)"))
    return found, problems


def prefix_conflicts(declared: list[tuple[str, str]]) -> list[str]:
    """One line per prefix that more than one entity declares. Numbers drawn under it stay distinct (the
    draw skips what is taken), but they no longer say which entity the task was born in."""
    places: dict[str, list[str]] = {}
    for value, where in declared:
        places.setdefault(value, []).append(where)
    return [f"prefix `{value}` is declared more than once ({'; '.join(where)}) — task numbers drawn under it "
            "do not say which entity they were born in; give a department its own `number_prefix`"
            for value, where in places.items() if len(where) > 1]


def known_prefixes(root: Path, contract: dict, layout=None) -> list[str]:
    """Every entity prefix the repository declares — the company's, each department's (the one its
    numbers are drawn under, department_prefix()) and the foundation's — for a tool that finds
    identifiers among other words. A prefix that is not a valid one is left out here
    (entity_prefix() refuses it where a number is handed out)."""
    found, _problems = declared_prefixes(root, contract, layout)
    return list(dict.fromkeys(value for value, _where in found))


def draw(prefix: str, taken, rng: random.Random | None = None, attempts: int = DRAW_ATTEMPTS) -> str:
    """`<prefix>-NNNN` that `taken` does not hold, NNNN drawn from LOW–HIGH; IdError after `attempts`."""
    rng = rng or RNG
    for _ in range(attempts):
        candidate = f"{prefix}-{rng.randint(LOW, HIGH)}"
        if candidate not in taken:
            return candidate
    held = sum(1 for t in taken if str(t).startswith(prefix + "-"))
    raise IdError(f"no free number under `{prefix}-` after {attempts} draws ({held} of "
                  f"{HIGH - LOW + 1} taken) — the prefix is nearly full; give the entity's tasks a "
                  "second prefix by a decision")


def redraw(task_id: str, taken, rng: random.Random | None = None) -> str:
    """A new number for a colliding entity-random identifier — in the same prefix, so it still
    says where the task was born."""
    prefix = str(task_id).rsplit("-", 1)[0]
    return draw(prefix, taken, rng)


def is_entity_random(task_id: str) -> bool:
    return bool(re.fullmatch(task_header.ENTITY_RANDOM_SHAPE, str(task_id or "")))


def setup_gap(root: Path, contract: dict, layout=None) -> str | None:
    """What keeps the contract's scheme from handing out identifiers, in one sentence — None when
    nothing does. Asked by the onboarding probe and the linter's check #15. Two entities declaring
    the same prefix count under either scheme: it is a conflict of the declarations, which the
    `entity-random` scheme then draws numbers under."""
    current = scheme(contract)
    if current == SEQUENTIAL:
        if str(contract.get("id_prefix") or "").strip() in ("", PLACEHOLDER_PREFIX):
            return (f"`id_prefix` is still the template default `{PLACEHOLDER_PREFIX}` — set the "
                    "repository's own prefix (setup step 2), or switch to `id_scheme: entity-random`")
        return _conflict_gap(root, contract, layout)
    try:
        found = company_prefix(root, contract, layout)
    except IdError as exc:
        return str(exc)
    lay = layout or layout_mod.load(Path(root), contract)
    for dept in lay.departments:
        if dept.number_prefix:   # a number prefix nobody could draw under is the marker's mistake, named here
            try:
                department_prefix(root, dept)
            except IdError as exc:
                return str(exc)
    if found is None:
        where = (rel(root, lay.company / COMPANY_FILE) if lay.company is not None
                 else "the company's declaration (no `company:` in the task contract yet)")
        return (f"`id_scheme: entity-random` and the company declares no `prefix` — write "
                f"`prefix: <word>` into {where}; new task identifiers are `<prefix>-NNNN`")
    return _conflict_gap(root, contract, lay)


def _conflict_gap(root: Path, contract: dict, layout) -> str | None:
    declared, _problems = declared_prefixes(root, contract, layout)
    conflicts = prefix_conflicts(declared)
    return conflicts[0] if conflicts else None


# --- the numbers spoken for (D1) -------------------------------------------------------------------
#
# One reader for every tool that hands out a number: the generator (`--next-id`, and through it the
# successor of a recurring task, the knowledge task and the seed), the reservation (`next`, every
# `claim` attempt) and the renumbering of the synchronisation. A task file is told by its path, not
# by the entity layout, so a task of an entity that exists only on another branch or on the origin
# still holds its number; the number comes from the header alone.

# Other revisions read at most — other branches and the HEADs of other worktrees, the newest by commit
# date first; the rest are named in a warning. The mandatory sources are outside it, and so are the
# HEADs of other worktrees under `id_allocation.worktrees`. A count, not seconds: the same state of
# the repository gives the same numbers in a plan and in its execution.
REVISION_CEILING = 500
# Other worktrees whose task files on disk are read under `id_allocation.worktrees` — the ones whose
# index changed last; the rest are named in a warning (their HEADs are still read). Task 2.1 of the
# change `mechanizmy-rejestru-dla-instancji`, measured 27.11.2026 on a Windows 11 station of this
# repository with 85 other worktrees (95,208 task files on their disks, about 1,480 in each of the
# newest, none untracked), several sessions at work: reading them all took 61.1 s on the first
# pass and 29.6 s on the second (mean 0.72 s and 0.35 s a worktree, slowest 1.5 s); the rule is
# "all of them in 2 s or a ceiling", and 4 worktrees, the newest by index, fit in 2 s on each of
# three passes (1.79 s, 1.77 s, 1.72 s).
WORKTREE_CEILING = 4
GREP_BATCH = 50          # revisions per `git grep` (the mandatory ones — two at most)
# A git call that takes longer is ended and named in a warning (in `strict`, for a mandatory
# source, an error) — a safety net above the measured time of a read, below the 120 s and 300 s
# the callers give the whole command (the hand-off of an OS task, the scheduler's reservation).
GIT_TIMEOUT = 60.0
HEADER_LINE_RE = re.compile(r"^(?:---|id:)")
# Variables through which git points a process at one repository and one index (a hook sets them),
# or widens where it looks for one: the reader looks at the repository at its root and nowhere else.
_GIT_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                  "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX", "GIT_NAMESPACE",
                  "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM")
_NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
# `git grep` listens to personal settings (line numbers, columns, fixed patterns, colours, full names);
# each of them pinned here, so what a station has configured never changes which numbers are read.
_GREP = ("-c", "grep.lineNumber=false", "-c", "grep.column=false", "-c", "grep.fullName=false",
         "-c", "grep.patternType=extended", "-c", "color.grep=never", "-c", "submodule.recurse=false",
         "grep", "-z", "-n", "-I", "--no-textconv", "-E", "-e", "^(---|id:)")
# The same for `git log`, which lists the task files the commits outside the mandatory sources added
# or changed: renames off (a renamed file is a file added), merges diffed against each parent
# (`log.diffMerges` would otherwise turn `-m` into a combined diff), the root commit shown, full
# object names whatever `core.abbrev` says.
_LOG = ("-c", "diff.renames=false", "-c", "log.showSignature=false", "-c", "color.ui=never",
        "-c", "log.diffMerges=separate", "-c", "log.showRoot=true",
        "log", "--stdin", "--raw", "-z", "--no-renames", "--no-abbrev", "--diff-filter=AM",
        "--format=%x00%H", "-m", "--no-textconv")
_FILE_MODES = (b"100644", b"100755")


class SourceUnreadable(Exception):
    """A mandatory source that exists cannot be read — raised by `taken_ids(strict=True)` alone (the
    reservation, which pushes the number to the origin's main branch)."""


@dataclass
class Taken:
    """What `collect()` read: the numbers with the files holding them, the warnings, and which
    sources were read — for a caller that says where its numbers came from (the seed)."""
    ids: dict[str, set[str]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    git: bool = False            # the root is a git repository
    head: bool = False           # HEAD was read
    origin: bool = False         # the tip of the origin's main branch was read
    revisions: int = 0           # other revisions read
    worktrees: int = 0           # other worktrees whose task files on disk were read
    branches: bool = True        # `id_allocation.branches`
    worktree_files: bool = False  # `id_allocation.worktrees`


@dataclass
class _Run:
    code: int
    out: bytes
    err: str
    timed_out: bool = False

    def why(self) -> str:
        if self.timed_out:
            return self.err
        line = next((ln for ln in self.err.splitlines() if ln.strip()), "")
        return line or f"exit code {self.code}"


@dataclass
class _Worktree:
    path: Path
    head: str | None
    shown: str


def allocation(contract: dict) -> tuple[bool, bool]:
    """(`id_allocation.branches`, `id_allocation.worktrees`) — true and false without the key. The
    shape is task_header.contract_problems' to judge; here anything but `false` keeps branches on
    and anything but `true` keeps worktree files off."""
    value = contract.get("id_allocation") if isinstance(contract, dict) else None
    value = value if isinstance(value, dict) else {}
    return value.get("branches") is not False, value.get("worktrees") is True


def task_dir_names(contract: dict) -> tuple[str, str]:
    """(the tasks folder's name, its archive's name) — `tasks` and `_archive` when the contract says none."""
    return str(contract.get("entity_dir_name") or "tasks"), str(contract.get("archive_dir") or "_archive")


def is_task_path(path: str, contract: dict, exclude=()) -> bool:
    """Whether a repository path (`/`-separated) is a task file by its name: a task file
    (task_header.is_task_file) in a folder named like the contract's tasks folder, or in that
    folder's archive, under no folder whose name starts with a dot (the template's example entity
    and other worktrees lie in one) and under none of the prefixes in `exclude`. The rule does not
    ask the entity layout, which reads the disk of this worktree: a task of an entity that exists
    only on another branch counts too."""
    if any(path.startswith(prefix) for prefix in exclude):
        return False
    parts = path.split("/")
    if any(part.startswith(".") for part in parts[:-1]):
        return False
    if not task_header.is_task_file(parts[-1]):
        return False
    tasks_dir, archive_dir = task_dir_names(contract)
    dirs = parts[:-1]
    if dirs and dirs[-1] == archive_dir:
        dirs = dirs[:-1]
    return bool(dirs) and dirs[-1] == tasks_dir


def header_number(lines, id_rx: re.Pattern) -> str | None:
    """The number of a task file from its lines starting with `---` or `id:`, in file order, each
    `(line number, text)` — one reading for a revision (what `git grep` gives) and for the disk. The
    first line must be the delimiter `---`; the first `id:` line before the next delimiter counts,
    its value read with task_header.ID_LINE_RE and kept only in a shape of the contract. A header
    with no closing delimiter holds no number, as task_header.header_id reads it."""
    opened, found = False, None
    for number, text in lines:
        text = text.rstrip("\r\n")
        if not opened:
            if number != 1 or text.rstrip() != "---":
                return None
            opened = True
            continue
        if text.rstrip() == "---":
            return found if found and id_rx.match(found) else None
        if found is None and text.startswith("id:"):
            match = task_header.ID_LINE_RE.match(text)
            if match:
                found = match.group(1)
    return None


def text_number(text: str, id_rx: re.Pattern) -> str | None:
    """header_number() of a file's text, split at `\\n` as git numbers its lines."""
    return header_number(((n, line) for n, line in enumerate(text.split("\n"), 1) if HEADER_LINE_RE.match(line)),
                         id_rx)


def _git(root: Path, *args: str, input: bytes | None = None) -> _Run:
    env = {k: v for k, v in os.environ.items() if k not in _GIT_REPO_VARS}
    env.update(LC_ALL="C", LANGUAGE="C", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0",
               GIT_CEILING_DIRECTORIES=str(Path(root).parent))
    kwargs = dict(cwd=str(root), capture_output=True, env=env, timeout=GIT_TIMEOUT, **_NO_WINDOW)
    if input is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = input
    try:
        done = subprocess.run(["git", "-c", "core.quotePath=false", *args], **kwargs)
    except subprocess.TimeoutExpired:
        return _Run(-1, b"", f"git {args[0]} timed out after {GIT_TIMEOUT:g} s", True)
    except OSError as exc:
        return _Run(-1, b"", f"git cannot be started ({exc})")
    return _Run(done.returncode, done.stdout, done.stderr.decode("utf-8", "replace").strip())


def _split0(raw: bytes) -> list[str]:
    return [p for p in raw.decode("utf-8", "replace").split("\0") if p]


def _short(ref: str) -> str:
    for prefix in ("refs/heads/", "refs/remotes/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def _names(names) -> str:
    return ", ".join(f"`{n}`" for n in sorted(names))


def _glob_name(name: str) -> str:
    return re.sub(r"([*?\[\\])", r"[\1]", name)


class _Reader:
    """The reading of one repository's sources with one contract: the path rule, the header rule."""

    def __init__(self, root: Path, contract: dict, exclude: tuple):
        self.root = root
        self.contract = contract
        self.exclude = exclude
        prefix = str(contract.get("id_prefix") or "").strip() or None
        self.id_rx = task_header.id_re(prefix)
        tasks_dir, archive_dir = task_dir_names(contract)
        self.tasks_dir, self.archive_dir = tasks_dir, archive_dir
        self.pathspec = (f":(glob)**/{_glob_name(tasks_dir)}/*.md",
                         f":(glob)**/{_glob_name(tasks_dir)}/{_glob_name(archive_dir)}/*.md",
                         ":(exclude,glob).*/**", ":(exclude,glob)**/.*/**")

    def is_task(self, path: str) -> bool:
        return is_task_path(path, self.contract, self.exclude)

    def file_number(self, path: Path, shown: str, warnings: list[str]) -> str | None:
        try:
            text = path.read_bytes().decode("utf-8", "replace")
        except FileNotFoundError:
            return None   # gone between the listing and the reading — another session moved it
        except OSError as exc:
            warnings.append(f"{shown} cannot be read ({exc.strerror or exc}) — its number is not counted")
            return None
        return text_number(text, self.id_rx)

    def grep(self, shas: list[str]) -> tuple[dict[str, dict[str, str | None]], dict[str, str]]:
        """({sha: {task path: its number or None}}, {sha: why it could not be read}) — `git grep` over the
        revisions in batches; a batch that fails is read again one revision at a time, so the one that
        cannot be read is named and the others still count."""
        found: dict[str, dict[str, str | None]] = {}
        failed: dict[str, str] = {}
        for start in range(0, len(shas), GREP_BATCH):
            batch = shas[start:start + GREP_BATCH]
            run = self._grep_run(batch)
            if run.code in (0, 1):
                self._parse(run.out, found)
                continue
            for sha in batch if len(batch) > 1 else ():
                single = self._grep_run([sha])
                if single.code in (0, 1):
                    self._parse(single.out, found)
                else:
                    failed[sha] = single.why()
            if len(batch) == 1:
                failed[batch[0]] = run.why()
        for sha in shas:
            if sha not in failed:
                found.setdefault(sha, {})
        return found, failed

    def _grep_run(self, shas: list[str]) -> _Run:
        return _git(self.root, *_GREP, *shas, "--", *self.pathspec)

    def _parse(self, out: bytes, found: dict[str, dict[str, str | None]]) -> None:
        # A record is `<sha>:<path>\0<line>\0<text>\n`; the lines of one file come in order.
        lines: dict[tuple[str, str], list[tuple[int, str]]] = {}
        i, end = 0, len(out)
        while i < end:
            a = out.find(b"\0", i)
            b = out.find(b"\0", a + 1) if a != -1 else -1
            if b == -1:
                break
            c = out.find(b"\n", b + 1)
            c = end if c == -1 else c
            sha, _, path = out[i:a].decode("utf-8", "replace").partition(":")
            try:
                number = int(out[a + 1:b])
            except ValueError:
                number = 0
            lines.setdefault((sha, path), []).append((number, out[b + 1:c].decode("utf-8", "replace")))
            i = c + 1
        for (sha, path), held in lines.items():
            if self.is_task(path):
                found.setdefault(sha, {})[path] = header_number(held, self.id_rx)

    def changed(self, positives: list[str], negatives: list[str]) -> tuple[dict[str, set[str]], dict[str, str]]:
        """({blob: {task path}}, {revision: why it could not be read}) — the task files that the
        commits reachable from `positives` and from none of `negatives` added or changed, merges
        diffed against each parent: one `git log` over all of them. A walk that fails is done again
        on each half of its revisions, down to the one that cannot be read, which is named while the
        others still count; a walk that ran out of time is not done again — every revision in it is
        named, since a smaller walk over the same history would only take the time once more."""
        found: dict[str, set[str]] = {}
        failed: dict[str, str] = {}
        pending = [list(positives)] if positives else []
        while pending:
            group = pending.pop()
            run = self._log_run(group, negatives)
            if run.code == 0:
                self._parse_raw(run.out, found)
            elif len(group) == 1 or run.timed_out:
                failed.update((sha, run.why()) for sha in group)
            else:
                half = len(group) // 2
                pending += [group[half:], group[:half]]
        return found, failed

    def _log_run(self, positives: list[str], negatives: list[str]) -> _Run:
        listed = "".join(f"{sha}\n" for sha in positives) + "".join(f"^{sha}\n" for sha in negatives)
        return _git(self.root, *_LOG, "--", *self.pathspec, input=listed.encode("ascii"))

    def _parse_raw(self, out: bytes, found: dict[str, set[str]]) -> None:
        # `--raw -z` gives `:<mode> <mode> <blob> <blob> <status>\0<path>\0` per file; the commit
        # names (`\0<sha>\0`) between them are skipped. A file kept as a file, its new blob.
        tokens = out.split(b"\0")
        i = 0
        while i < len(tokens):
            entry = tokens[i].lstrip(b"\n")
            if entry.startswith(b":") and not entry.startswith(b"::") and i + 1 < len(tokens):
                fields = entry[1:].split()
                path = tokens[i + 1].decode("utf-8", "replace")
                i += 2
                if (len(fields) >= 5 and fields[1] in _FILE_MODES and fields[4][:1] in (b"A", b"M")
                        and self.is_task(path)):
                    found.setdefault(fields[3].decode("ascii", "replace"), set()).add(path)
                continue
            i += 1

    def blob_numbers(self, blobs) -> tuple[dict[str, str | None], list[str]]:
        """({blob: its number or None}, [blobs that cannot be read]) — one `git cat-file --batch` over
        all of them, each text read with the header rule of the disk (text_number())."""
        blobs = sorted(blobs)
        if not blobs:
            return {}, []
        run = _git(self.root, "cat-file", "--batch", input="".join(f"{b}\n" for b in blobs).encode("ascii"))
        if run.code:
            return {}, blobs
        out, i, numbers, missing = run.out, 0, {}, []
        for blob in blobs:
            nl = out.find(b"\n", i)
            if nl == -1:
                missing.append(blob)
                continue
            head = out[i:nl].split()
            if len(head) != 3:
                missing.append(blob)   # `<blob> missing`
                i = nl + 1
                continue
            size = int(head[2])
            text = out[nl + 1:nl + 1 + size].decode("utf-8", "replace")
            i = nl + 1 + size + 1
            numbers[blob] = text_number(text, self.id_rx) if head[1] == b"blob" else None
        return numbers, missing

    def tree_task_paths(self, commit: str) -> list[str] | None:
        """The task paths of a commit's tree, or None when the tree cannot be read."""
        run = _git(self.root, "ls-tree", "-r", "-z", "--name-only", "--full-tree", commit)
        if run.code:
            return None
        return [path for path in _split0(run.out) if self.is_task(path)]

    def task_folders(self, paths) -> list[str]:
        """The tasks folders the given task paths lie in — an archive's file names its tasks folder."""
        folders = set()
        for path in paths:
            parent = path.rsplit("/", 1)[0] if "/" in path else ""
            if parent.rsplit("/", 1)[-1] == self.archive_dir and "/" in parent:
                parent = parent.rsplit("/", 1)[0]
            elif parent == self.archive_dir:
                continue
            if parent.rsplit("/", 1)[-1] == self.tasks_dir:
                folders.add(parent)
        return sorted(folders)

    def worktree_files(self, worktree: Path, folders, warnings: list[str]) -> dict[str, set[str]]:
        """{number: {path}} of the task files on the disk of another worktree, in the given tasks
        folders and their archives — the paths from this repository's root. No walk of its tree:
        a listing of each folder, the header read with the same rule."""
        found: dict[str, set[str]] = {}
        for folder in folders:
            for where in (folder, f"{folder}/{self.archive_dir}"):
                try:
                    with os.scandir(worktree / where) as entries:
                        names = sorted(e.name for e in entries if e.name.endswith(".md") and e.is_file())
                except OSError:
                    continue
                for name in names:
                    rel = f"{where}/{name}"
                    if not self.is_task(rel):
                        continue
                    path = worktree / rel
                    try:
                        shown = Path(os.path.relpath(path, self.root)).as_posix()
                    except ValueError:   # another drive
                        shown = path.as_posix()
                    number = self.file_number(path, shown, warnings)
                    if number:
                        found.setdefault(number, set()).add(shown)
        return found


def _add(ids: dict[str, set[str]], number: str | None, path: str) -> None:
    if number:
        ids.setdefault(number, set()).add(path)


def _resolve(root: Path, ref: str) -> tuple[str, str | None]:
    """('ok', commit) | ('absent', None) — no such ref | ('broken', None) — the ref is there, its commit is not."""
    run = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if run.code == 0 and run.out.strip():
        return "ok", run.out.decode("ascii", "replace").strip()
    plain = _git(root, "rev-parse", "--verify", "--quiet", ref)
    return ("broken", None) if plain.code == 0 and plain.out.strip() else ("absent", None)


def _worktrees(root: Path) -> tuple[list[_Worktree], str | None]:
    """The other worktrees git lists — each with its HEAD — or ([], why they could not be listed)."""
    run = _git(root, "worktree", "list", "--porcelain", "-z")
    if run.code:
        return [], run.why()
    here = os.path.normcase(os.path.realpath(root))
    found: list[_Worktree] = []
    for record in run.out.decode("utf-8", "replace").split("\0\0"):
        fields = [f for f in record.split("\0") if f]
        path = next((f[len("worktree "):] for f in fields if f.startswith("worktree ")), None)
        if path is None or "bare" in fields:
            continue
        head = next((f[len("HEAD "):] for f in fields if f.startswith("HEAD ")), None)
        if os.path.normcase(os.path.realpath(path)) == here:
            continue
        found.append(_Worktree(Path(path), head if head and set(head) != {"0"} else None, Path(path).as_posix()))
    return found, None


def _commits(root: Path, shas) -> dict[str, tuple[str, int] | None]:
    """{sha: (the commit it names, its commit date) or None when there is none} — one `cat-file --batch`
    over all of them. Not `for-each-ref` with a date: on a ref to an object that is gone it ends the
    whole listing (and on Windows, measured 27.11.2026, it then hangs)."""
    shas = list(dict.fromkeys(shas))
    if not shas:
        return {}
    run = _git(root, "cat-file", "--batch", input="".join(f"{s}^{{commit}}\n" for s in shas).encode("ascii"))
    out, i, found = run.out, 0, {}
    for sha in shas:
        nl = out.find(b"\n", i)
        if run.code or nl == -1:
            found[sha] = None
            continue
        head = out[i:nl].split()
        if len(head) != 3 or head[1] != b"commit":
            found[sha] = None   # `<sha>^{commit} missing`
            i = nl + 1
            continue
        size = int(head[2])
        body = out[nl + 1:nl + 1 + size]
        i = nl + 1 + size + 1
        stamp = 0
        for line in body.split(b"\n"):
            if not line:
                break
            if line.startswith(b"committer "):
                parts = line.split()
                try:
                    stamp = int(parts[-2])
                except (IndexError, ValueError):
                    stamp = 0
        found[sha] = (head[0].decode("ascii"), stamp)
    return found


def _index_time(worktree: Path) -> float:
    """When the worktree's index last changed — the order in which other worktrees are read."""
    dotgit = worktree / ".git"
    try:
        if dotgit.is_dir():
            return (dotgit / "index").stat().st_mtime
        text = dotgit.read_text(encoding="utf-8", errors="replace").strip()
        gitdir = Path(text[len("gitdir:"):].strip()) if text.startswith("gitdir:") else None
        if gitdir is None:
            return 0.0
        if not gitdir.is_absolute():
            gitdir = worktree / gitdir
        return (gitdir / "index").stat().st_mtime
    except OSError:
        return 0.0


def _remote_of(root: Path, origin_ref: str) -> tuple[bool, str | None]:
    """(whether the remote of a `refs/remotes/<remote>/<branch>` exists, its name as written in the ref)."""
    if not origin_ref.startswith("refs/remotes/"):
        return True, None
    remotes = _split0(_git(root, "remote").out.replace(b"\n", b"\0"))
    rest = origin_ref[len("refs/remotes/"):]
    for name in sorted(remotes, key=len, reverse=True):
        if rest.startswith(name + "/"):
            return True, name
    return False, rest.split("/", 1)[0]


def collect(root, contract: dict, *, worktree: bool = True, origin_ref: str | None, exclude=(),
            strict: bool = False) -> Taken:
    """taken_ids() with what it read: the numbers, the warnings and the sources (Taken)."""
    root = Path(root).resolve()
    branches, files = allocation(contract)
    taken = Taken(branches=branches, worktree_files=files)
    reader = _Reader(root, contract, tuple(exclude))
    ids, warnings = taken.ids, taken.warnings

    def mandatory_trouble(message: str) -> None:
        if strict:
            raise SourceUnreadable(message)
        warnings.append(message)

    top = _git(root, "rev-parse", "--show-toplevel")
    if top.code:
        warnings.append(f"{root.as_posix()} is no git repository ({top.why()}) — no task file of git's "
                        "is read, only what the caller read itself")
        return taken
    taken.git = True

    # The working tree: tracked and untracked files, not ignored — another session may have written a
    # task it has not committed yet.
    if worktree:
        listed = _git(root, "ls-files", "-z", "-c", "-o", "--exclude-standard")
        if listed.code:
            mandatory_trouble(f"the working tree cannot be listed ({listed.why()})")
        else:
            for rel in sorted(set(_split0(listed.out))):
                if reader.is_task(rel):
                    _add(ids, reader.file_number(root / rel, rel, warnings), rel)

    # The mandatory revisions: HEAD and the tip of the origin's main branch.
    mandatory: dict[str, str] = {}
    head_sha = origin_sha = None
    state, head_sha = _resolve(root, "HEAD")
    if state == "absent":
        warnings.append("HEAD names no commit yet — no commit of this worktree is read")
    elif state == "broken":
        mandatory_trouble("HEAD points at a commit that is not in the repository")
    else:
        mandatory[head_sha] = "HEAD"
    if origin_ref:
        short = _short(origin_ref)
        exists, remote = _remote_of(root, origin_ref)
        if not exists:
            warnings.append(f"no remote `{remote}` — the tip of the origin's main branch (`{short}`) is not read")
        else:
            state, origin_sha = _resolve(root, origin_ref)
            if state == "absent":
                warnings.append(f"no `{short}` to read — the origin's main branch was never fetched here")
            elif state == "broken":
                mandatory_trouble(f"`{short}` points at a commit that is not in the repository")
            else:
                mandatory.setdefault(origin_sha, short)
    read, failed = reader.grep(list(mandatory))
    for sha, why in failed.items():
        mandatory_trouble(f"`{mandatory[sha]}` ({sha[:12]}) cannot be read ({why})")
    for sha, paths in read.items():
        for path, number in paths.items():
            _add(ids, number, path)
    taken.head = head_sha in read
    taken.origin = origin_sha in read

    if not branches and not files:
        return taken

    # The other revisions: every local and remote branch, the HEAD of every other worktree.
    others, why = _worktrees(root)
    if why:
        warnings.append(f"other worktrees cannot be listed ({why}) — their HEADs are not read")
    names: dict[str, set[str]] = {}
    if branches:
        refs = _git(root, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/remotes")
        if refs.code:
            warnings.append(f"the branches cannot be listed ({refs.why()}) — no other branch is read")
        for line in refs.out.decode("utf-8", "replace").splitlines():
            sha, _, ref = line.partition(" ")
            if sha and ref and not ref.endswith("/HEAD"):
                names.setdefault(sha, set()).add(_short(ref))
    head_of = {}
    for other in others:
        if other.head:
            head_of.setdefault(other.head, set()).add(f"HEAD of {other.shown}")
            if branches:
                names.setdefault(other.head, set()).add(f"HEAD of {other.shown}")
    commits = _commits(root, [*names, *head_of])
    by_commit: dict[str, set[str]] = {}
    dates: dict[str, int] = {}
    for sha, labels in names.items():
        commit = commits.get(sha)
        if commit is None:
            warnings.append(f"{_names(labels)} cannot be read (no commit {sha[:12]} in the repository) — "
                            "the numbers there are not counted")
            continue
        if commit[0] in mandatory:
            continue
        by_commit.setdefault(commit[0], set()).update(labels)
        dates[commit[0]] = commit[1]
    ordered = sorted(by_commit, key=lambda c: (-dates[c], sorted(by_commit[c])[0], c))
    chosen, skipped = ordered[:REVISION_CEILING], ordered[REVISION_CEILING:]
    if skipped:
        warnings.append(f"{len(skipped)} other revision(s) past the ceiling of {REVISION_CEILING} are not read: "
                        + _names(label for c in skipped for label in by_commit[c]))
    # Under `id_allocation.worktrees` the HEAD of every other worktree is read whatever the ceiling; its
    # tree gives the tasks folders whose files on that worktree's disk are read.
    worktree_heads: dict[str, str] = {}
    if files:
        for other in others:
            commit = commits.get(other.head) if other.head else None
            if commit is not None:
                worktree_heads[other.shown] = commit[0]
    # Not each revision's tree, but the commits outside the mandatory revisions that were read: a
    # file a branch left unchanged since it forked brings no number when it is merged — the version
    # of HEAD or the origin replaces it — so only the files those commits added or changed hold one,
    # and merges count for the files they settled. A number too many is harmless.
    to_read = [c for c in dict.fromkeys([*chosen, *worktree_heads.values()]) if c not in mandatory]
    paths_of, failed = reader.changed(to_read, [sha for sha in mandatory if sha in read])
    for why in dict.fromkeys(failed.values()):
        labels = {label for commit, reason in failed.items() if reason == why
                  for label in (by_commit.get(commit) or head_of.get(commit) or {commit[:12]})}
        shown = _names(labels) if len(labels) <= 10 else f"{len(labels)} other revisions"
        warnings.append(f"{shown} cannot be read ({why}) — the numbers there are not counted")
    numbers, unreadable = reader.blob_numbers(paths_of)
    if unreadable:
        lost = {path for blob in unreadable for path in paths_of[blob]}
        shown = _names(lost) if len(lost) <= 10 else f"{len(lost)} task files"
        warnings.append(f"the texts of {shown} in other revisions cannot be read — their numbers are not counted")
    for blob, paths in paths_of.items():
        for path in paths:
            _add(ids, numbers.get(blob), path)
    taken.revisions = sum(1 for c in chosen if c not in failed)
    if not files:
        return taken

    # The task files on the disk of other worktrees, in the tasks folders their HEAD knows — the
    # worktree whose index changed last first, up to the ceiling.
    ordered_worktrees = sorted(others, key=lambda w: (-_index_time(w.path), w.shown))
    past = ordered_worktrees[WORKTREE_CEILING:]
    if past:
        warnings.append(f"{len(past)} other worktree(s) past the ceiling of {WORKTREE_CEILING} — the task files "
                        "on their disk are not read (their HEADs are): " + ", ".join(w.shown for w in past))
    for other in ordered_worktrees[:WORKTREE_CEILING]:
        if not other.path.is_dir():
            warnings.append(f"worktree {other.shown}, which git lists, is not on disk — its task files are not read")
            continue
        commit = worktree_heads.get(other.shown)
        known = reader.tree_task_paths(commit) if commit is not None else None
        if known is None:
            warnings.append(f"the HEAD of worktree {other.shown} cannot be read — its task files are not read")
            continue
        for number, paths in reader.worktree_files(other.path, reader.task_folders(known), warnings).items():
            ids.setdefault(number, set()).update(paths)
        taken.worktrees += 1
    return taken


def taken_ids(root, contract: dict, *, worktree: bool = True, origin_ref: str | None, exclude=(),
              strict: bool = False) -> tuple[dict[str, set[str]], list[str]]:
    """Every number spoken for in the repository at `root` — `{number: {paths}}`, the paths POSIX from
    the root — and the warnings about the sources that could not be read, for the caller to print on
    standard error.

    The mandatory sources, always read: the working tree (`worktree` — tracked and untracked files,
    not ignored; a caller that reads it itself passes False), HEAD and `origin_ref`, the full name of
    the ref of the origin's main branch (`refs/remotes/<remote>/<branch>`). Then, unless the
    contract's `id_allocation.branches` is false, every other local and remote branch and the HEAD of
    every other worktree, up to REVISION_CEILING, the newest first; and, when
    `id_allocation.worktrees` is true, the HEAD of every other worktree and the task files on its disk
    in the tasks folders that HEAD knows. A task file is a path is_task_path() takes (`exclude` — the
    reservation's `scan_exclude` prefixes); its number is the header's (header_number()).

    The mandatory revisions are read whole (`git grep`). The other revisions are read through their
    commits that HEAD and `origin_ref` do not hold (one `git log`, merges diffed against each parent,
    the files' texts by one `git cat-file --batch`): a task file a branch has not changed since it
    forked brings no number when it is merged — the mandatory side's version replaces it — so a
    number that can come back and collide is held only by a file such a commit added or changed; a
    number too many (a file changed again or removed later on the branch) is harmless.

    No git, no remote, no tip of the origin's branch, a source past the ceiling or one that cannot be
    read: a warning naming it, and the numbers of what could be read. `strict` (the reservation): a
    mandatory source that exists and cannot be read raises SourceUnreadable instead."""
    found = collect(root, contract, worktree=worktree, origin_ref=origin_ref, exclude=exclude, strict=strict)
    return found.ids, found.warnings


# --- command line ----------------------------------------------------------------------------------


def _root(value: str | None) -> Path:
    if value:
        return Path(value).resolve()
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             encoding="utf-8", check=True)
        return Path(out.stdout.strip()).resolve()
    except (OSError, subprocess.CalledProcessError):
        return Path.cwd().resolve()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The id scheme of the task contract: is it ready, which prefixes.")
    ap.add_argument("command", choices=["check", "prefixes"])
    ap.add_argument("--root", default=None, help="repository root (default: git toplevel, else cwd)")
    ap.add_argument("--schema", default=None, help="task contract (default: tools/tasks/schema.yaml in the root)")
    args = ap.parse_args(argv)
    root = _root(args.root)
    schema = Path(args.schema) if args.schema else root / "tools" / "tasks" / "schema.yaml"
    if not schema.is_absolute():
        schema = root / schema
    try:
        contract = yaml.safe_load(schema.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        print(f"the task contract {schema.as_posix()} cannot be read ({exc.__class__.__name__})", file=sys.stderr)
        return 2
    try:
        current = scheme(contract)
    except IdError as exc:
        print(str(exc))
        return 1
    if args.command == "prefixes":
        lay = layout_mod.load(root, contract)
        declared, problems = declared_prefixes(root, contract, lay)
        for problem in problems:
            print(f"[!] {problem}", file=sys.stderr)
        for value, where in declared:
            print(f"{value}\t{where}")
        for conflict in prefix_conflicts(declared):
            print(f"[!] {conflict}", file=sys.stderr)
        return 0
    gap = setup_gap(root, contract)
    if gap:
        print(gap)
        return 1
    if current == SEQUENTIAL:
        print(f"id_scheme: sequential — new identifiers are `{contract.get('id_prefix')}-<number>`")
    else:
        print(f"id_scheme: entity-random — new identifiers are `<entity prefix>-NNNN`, the company's "
              f"`{company_prefix(root, contract)}-NNNN`")
    return 0


if __name__ == "__main__":
    sys.exit(main())
