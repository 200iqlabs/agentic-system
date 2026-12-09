#!/usr/bin/env python3
"""
Task registry generator.

Scans every tasks/ directory the contract allows — the registry's, where the contract
has one, and one per entity in either layout layout.py describes (flat scope roots,
departments with their projects and collections) — parses task headers and rewrites:
  - the AUTO region of the task index, the file the contract's `index_path` names (all live
    tasks + the ID → path table a session in another repository resolves identifiers with;
    the group views and the list of tasks awaiting archiving only where the contract still
    carries their labels; the ⚪ tasks with no dates only in the table of the
    ID → path, where the contract has the label `index_undated_line`)
  - the AUTO region of status.md in each entity that owns tasks: a full row for every
    task in progress or blocked, one line counting the rest

Live task = status in (todo, open, blocked). Tasks with status: done stay in place
until they are archived at session close but drop out of the open lists; the index footer
counts them, and a contract with the `archive_heading` labels lists them in a section of
their own (this repository's does not: `tools/tasks/index_query.py --status done` lists them).

Validation errors go to stderr and exclude the offending task from the index.
Exit code is 0 unless --strict is passed, so the pre-commit hook never blocks a commit.

Usage:
    tools/py <path-to>/regen.py [--strict] [--check] [--next-id] [--stage]
                              [--verify [--ref REF]] [--root ROOT] [--schema SCHEMA]

    --root     Repository root the scan is anchored to.
               Default: `git rev-parse --show-toplevel`, else the working directory.
    --schema   Task contract to enforce. Default: the schema.yaml next to this script.
    --next-id  Print the next free identifier and exit, writing nothing. Under
               `id_scheme: entity-random` it needs --entity, the entity the task is born in.
    --entity   With --next-id: the entity folder (from the root, or absolute) or `company`.
    --stage    For the pre-commit hook: regenerate from the git index — what the commit
               will hold — and stage the result; the working tree is regenerated too,
               and nothing of it is staged.
    --verify   After the fact: whether the generated files of a commit (--ref, default
               HEAD) match a regeneration from what that commit holds. Writes nothing;
               prints the stale files, exit 1 when there is one.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout as layout_mod  # noqa: E402 — the one answer to "where are the entities"
import task_header  # noqa: E402 — the one answer to "what does this header say, and is it valid"

SEQUENTIAL = task_header.ID_SCHEMES[0]


def id_alloc():
    """tools/tasks/id_alloc.py — where a new identifier's prefix comes from, and the draw.
    Imported when a number is drawn, not at import: a run under `id_scheme: sequential` needs
    nothing beyond this file, layout.py and task_header.py, which is all some callers copy."""
    import id_alloc as module  # noqa: PLC0415
    return module


AUTO_START = "<!-- AUTO:START -->"
AUTO_END = "<!-- AUTO:END -->"

DEFAULT_SCHEMA = Path(__file__).resolve().parent / "schema.yaml"

STATUS_ICON = {"todo": "⚪", "open": "🟡", "blocked": "🔴", "done": "🟢"}

# The statuses whose tasks get a full row on an entity's board. The board is read first and
# in full on every entry into the entity (Index Protocol), so a row for every live task made
# each read cost more with every task anybody wrote down, picked up or not; the others are
# counted in one line under the table, and browsed in the task view. Chosen by state, never
# by date: a section that depended on the day of the run would change with nothing changed
# in the tasks — a board committed alone would carry an edit nobody made, and --verify would
# answer differently from one day to the next. A contract's `board_row_statuses` (D5) names
# other live states — a repository with few tasks per entity may give every live task a row;
# configure() binds BOARD_ROW_STATUSES to it, or to this default.
DEFAULT_BOARD_ROW_STATUSES = ("open", "blocked")

# The line under a board's table counting the live tasks with no row. Required — with its
# count — only where some live state has no row; a contract giving every live state a row
# never writes it.
REST_LINE_LABEL = "status_rest_line"

# Every label the renderers ask for. Listed so a missing one fails at configure()
# with a name, instead of a KeyError halfway through rewriting somebody's index.
LABEL_KEYS = (
    "index_heading", "index_table_header", "index_table_divider", "index_empty",
    "status_heading", "status_table_header", "status_table_divider", "status_empty",
    "id_map_heading", "id_map_table_header", "id_map_table_divider", "id_map_empty",
    "index_footer",
)

def today_file() -> Path:
    """The daily report saved with `regen_today.py --write`: ephemeral and git-ignored, kept in the
    `.state/` folder beside this tool, in no folder of the registry. Where the tool lies
    outside the repository root it is run for (a test, a root named by hand), `tools/tasks/`."""
    here = Path(__file__).resolve().parent
    try:
        folder = here.relative_to(REPO_ROOT)
    except ValueError:
        folder = Path("tools") / "tasks"
    return REPO_ROOT / folder / ".state" / "_today.md"


# Two sections of the registry index exist only in a contract that carries all the labels of
# the section: the group views and the list of tasks awaiting archiving. Both repeat what the
# task headers and the footer already say, and the index is read by scripts and by agents —
# this repository's contract leaves them out; a contract written for the
# previous generator keeps them. A section with some of its labels is a broken contract.
OPTIONAL_SECTION_LABELS = {
    "groups": ("groups_heading", "group_line_due"),
    "archive": ("archive_heading", "archive_line_closed"),
}

# The report generator's labels. Validated here, beside the board labels, because both
# are read from the same contract and a repository that updates the tools without
# updating its schema would otherwise learn about a missing key from a KeyError in the
# middle of building somebody's morning report.
REPORT_LABEL_KEYS = (
    "title", "subtitle", "everyone",
    "overdue_heading", "overdue_empty", "today_heading", "today_empty",
    "inplay_heading", "inplay_empty",
    "blocked_heading", "blocked_empty", "blocked_waiting_on", "blocked_unnamed",
    "silence_heading", "silence_empty", "silence_line",
    "task_due", "task_no_due", "task_start", "footer",
)

# The report's optional parts (D6). A section exists only in a contract that carries all its
# labels — the section of tasks touched from outside — and a contract with some of them is a
# broken contract. The line of a blocked task stands alone: without it the blocked section
# reads only the boards' 🔴 rows, and a repository that chooses so keeps a row for every
# blocked task.
OPTIONAL_REPORT_SECTIONS = {
    "external": ("external_heading", "external_empty", "external_line"),
}
BLOCKED_TASK_LABEL = "blocked_task_line"

# A line of the index that comes with a different content of its table: a contract that carries
# this label leaves the ⚪ tasks with neither `start` nor `due` out of the table of live tasks and
# counts them in the line (21.10.2026). The ID → path table keeps every live task. Without
# the label the table holds every live task, as in the template.
UNDATED_LABEL = "index_undated_line"

# The text after the title's link in the index row of a task with an `executor` — the system the
# owner gave the work to. Optional: a contract without it shows no executor. Never a cell of its
# own and never in the owner's cell: the rows of tasks without the field stay byte-identical, and a
# parser that counts the columns or keeps a row by its owner label (the `task-status` mod) still
# reads the row as the owner's. A board shows no executor: the task on it is the owner's.
EXECUTOR_LABEL = "index_executor_mark"

# Placeholders each label is rendered with. A contract written for the previous model
# still carries `{sprint}` in its footer and `| Due | Sprint |` in its index header; the
# first raises KeyError halfway through rewriting the index, the second renders the right
# number of columns under the wrong headings — silently, which is worse. Checked at
# configure() so the operator is told which key to fix, before anything is written.
LABEL_PLACEHOLDERS = {
    "index_footer": {"live", "done", "date"},
    "status_rest_line": {"count"},
    "index_undated_line": {"count"},
    EXECUTOR_LABEL: {"executor"},
}

# Placeholders a label cannot do without. The count is the whole of what the line says; a
# contract that leaves it out would write a line telling the reader that tasks are missing
# without saying how many. The board's line (REST_LINE_LABEL) has the same rule, checked
# only where the line can be written.
LABEL_REQUIRED_PLACEHOLDERS = {
    "index_undated_line": {"count"},
}

# Everything below is bound by configure(), never at import time. The repo root is
# not derived from this file's own location: the generator lives in a template
# directory that is itself a subtree of the consuming repo, so counting parent
# directories would anchor the scan inside the template instead of the repo.
REPO_ROOT: Path
REGISTRY_DIR: Path
INDEX_FILE: Path
SCHEMA: dict
REQUIRED_FIELDS: tuple
OWNERS: tuple
STATUSES: tuple
PRIORITIES: tuple
LIVE_STATUSES: tuple
FORBIDDEN_FIELDS: dict
PRIORITY_RANK: dict
OWNER_LABEL: dict
ALLOWED_TASK_DIRS: tuple
LAYOUT: "layout_mod.Layout"
GROUP_FIELD: str
LABELS: dict
ID_PREFIX: str
ID_RE: re.Pattern
ID_SCHEME: str
ARCHIVE_DIR: str
BOARD_ROW_STATUSES: tuple

errors: list[str] = []

# Set by main() from --report-for: the files whose problems are printed. None prints every
# problem. The pre-commit hook passes the task files of the commit being made, so its
# author sees what that commit broke — and not what somebody else's file has been carrying.
REPORT_FOR: tuple[Path, ...] | None = None
reported = 0


class ContractExit(SystemExit):
    """configure() refusing a contract whose shape the tools do not know, before anything is
    written. A SystemExit carrying its reason, so a caller that does not catch it stops the way
    it stops on any contract configure() refuses today — the reason printed, exit code 1 — and
    never silently; this generator's own main, and every tool that catches it by name, print
    the reason and exit with code 2."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def default_root() -> Path:
    """Repo root per git, falling back to the working directory outside a repo."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        return Path(out.stdout.strip()).resolve()
    except (OSError, subprocess.CalledProcessError):
        return Path.cwd().resolve()


def configure(root=None, schema_path=None) -> None:
    """Bind the repo root and the task contract. Call once, before anything else."""
    global REPO_ROOT, REGISTRY_DIR, INDEX_FILE, SCHEMA, SCHEMA_PATH
    global REQUIRED_FIELDS, OWNERS, STATUSES, PRIORITIES, LIVE_STATUSES
    global FORBIDDEN_FIELDS, PRIORITY_RANK, OWNER_LABEL
    global ALLOWED_TASK_DIRS, LAYOUT, GROUP_FIELD, LABELS, _task_dirs_cache
    global ID_PREFIX, ID_RE, ID_SCHEME, ARCHIVE_DIR, _taken_cache, BOARD_ROW_STATUSES

    REPO_ROOT = Path(root).resolve() if root else default_root()
    SCHEMA_PATH = Path(schema_path or DEFAULT_SCHEMA).resolve()
    # The contract as every tool reads it (task_header.load_contract): the shape of the keys a
    # repository may set is checked there, once for all of them; the labels are checked below.
    # Its field validators are set up for this root — the snapshot's in the pass over a commit.
    try:
        SCHEMA = task_header.load_contract(SCHEMA_PATH, REPO_ROOT)
    except task_header.ContractError as exc:
        raise ContractExit(f"[!] the task contract {SCHEMA_PATH} cannot be used: {exc}") from None

    REGISTRY_DIR = REPO_ROOT / SCHEMA["registry_path"]
    INDEX_FILE = REPO_ROOT / SCHEMA["index_path"] if SCHEMA.get("index_path") else REGISTRY_DIR / "_index.md"

    REQUIRED_FIELDS = tuple(SCHEMA["required_fields"])
    OWNERS = tuple(SCHEMA["owners"])
    STATUSES = tuple(SCHEMA["statuses"])
    PRIORITIES = tuple(SCHEMA["priorities"])
    LIVE_STATUSES = tuple(SCHEMA["live_statuses"])
    # The live states with a row on a board: the contract's (its shape checked in load_contract)
    # or the default.
    BOARD_ROW_STATUSES = tuple(SCHEMA.get("board_row_statuses") or DEFAULT_BOARD_ROW_STATUSES)
    FORBIDDEN_FIELDS = dict(SCHEMA["forbidden_fields"])
    PRIORITY_RANK = {p: i for i, p in enumerate(PRIORITIES)}
    OWNER_LABEL = dict(SCHEMA.get("owner_labels") or {})
    GROUP_FIELD = SCHEMA.get("group_field", "group")
    # Both shapes are valid whatever the scheme (task_header.py); the scheme only says how a
    # NEW identifier is handed out. `id_prefix` is the sequential series' prefix — a repository
    # on `entity-random` may keep one for the identifiers it already has.
    try:
        ID_SCHEME = task_header.id_scheme(SCHEMA)
    except ValueError as exc:
        raise SystemExit(f"schema: {exc}") from None
    ID_PREFIX = SCHEMA.get("id_prefix") or ""
    if ID_SCHEME == SEQUENTIAL and not ID_PREFIX:
        raise SystemExit("schema: `id_prefix` is missing — `id_scheme: sequential` numbers tasks under it")
    ID_RE = task_header.id_re(ID_PREFIX)
    _taken_cache = None
    ARCHIVE_DIR = SCHEMA["archive_dir"]
    # Text written into repository files. Missing keys are a broken contract, not a
    # cosmetic gap: a silent default would write English into somebody's board.
    LABELS = dict(SCHEMA["labels"])
    report_labels = SCHEMA.get("report_labels") or {}
    stale = []
    for key, allowed in LABEL_PLACEHOLDERS.items():
        used = set(re.findall(r"\{(\w+)\}", str(LABELS.get(key, ""))))
        for name in sorted(used - allowed):
            stale.append(f"labels.{key}: `{{{name}}}` is not a placeholder this generator fills")
    for key, required in LABEL_REQUIRED_PLACEHOLDERS.items():
        if key not in LABELS:
            continue  # reported below, with every other missing label
        used = set(re.findall(r"\{(\w+)\}", str(LABELS[key])))
        for name in sorted(required - used):
            stale.append(f"labels.{key}: `{{{name}}}` is missing — the line would not say how many")
    if stale:
        raise SystemExit(
            "[!] the task contract is written for an older generator:\n    "
            + "\n    ".join(stale)
            + "\n    Fix the contract; the generator will not guess what was meant."
        )
    missing_report = [k for k in REPORT_LABEL_KEYS if k not in report_labels]
    if missing_report:
        raise SystemExit(
            "[!] missing report label(s) in the task contract: " + ", ".join(missing_report)
        )
    for section, keys in OPTIONAL_REPORT_SECTIONS.items():
        lacking = [k for k in keys if k not in report_labels]
        if lacking and len(lacking) != len(keys):
            raise ContractExit(
                f"[!] the task contract's `{section}` section of the report needs all of "
                f"report_labels {', '.join(keys)} or none; missing: {', '.join(lacking)}")
    missing = [k for k in LABEL_KEYS if k not in LABELS]
    if missing:
        raise SystemExit(f"schema: labels missing keys {missing}")
    rowless = [s for s in LIVE_STATUSES if s not in BOARD_ROW_STATUSES]
    if rowless:
        if REST_LINE_LABEL not in LABELS:
            raise ContractExit(
                f"[!] the task contract has no labels.{REST_LINE_LABEL} — a board counts its live "
                f"tasks with no row ({', '.join(rowless)}) in that line; add it with `{{count}}`, "
                "or give every live state a row in `board_row_statuses`")
        if "{count}" not in str(LABELS[REST_LINE_LABEL]):
            raise ContractExit(
                f"[!] the task contract's labels.{REST_LINE_LABEL}: `{{count}}` is missing — the line "
                "would not say how many tasks have no row on the board")
    for section, keys in OPTIONAL_SECTION_LABELS.items():
        lacking = [k for k in keys if k not in LABELS]
        if lacking and len(lacking) != len(keys):
            raise SystemExit(f"schema: the `{section}` section of the index needs all of {list(keys)}; missing {lacking}")
    if any(bad in str(LABELS.get(EXECUTOR_LABEL, "")) for bad in ("|", "](")):
        raise SystemExit(f"schema: labels.{EXECUTOR_LABEL} must hold neither `|` nor `](` — it is written "
                         "inside the title's cell, and either would break the row for its readers")
    # The mark is filled with an executor's name, so the name lands in the same cell: a value the
    # header accepts (it is listed) must not bring in what the mark itself may not hold.
    for name in SCHEMA.get("executors") or []:
        if any(bad in str(name) for bad in ("|", "](")):
            raise SystemExit(f"schema: executors: `{name}` must hold neither `|` nor `](` — it is written "
                             f"inside the title's cell through labels.{EXECUTOR_LABEL}, and either would break "
                             "the row for its readers")

    # Where a tasks/ directory is allowed to live: the registry, and one per entity.
    # The entities come from layout.py and nowhere else — the linter, the graph and the
    # daily report ask the same module, so they cannot disagree about what exists.
    LAYOUT = layout_mod.load(REPO_ROOT, SCHEMA)
    ALLOWED_TASK_DIRS = (REGISTRY_DIR,) + tuple(LAYOUT.task_dirs(SCHEMA["entity_dir_name"]))

    _task_dirs_cache = None


def error(msg: str, *subjects: Path) -> None:
    """Record a problem, and print it unless --report-for leaves its files out.

    `subjects` are the files or directories the problem is about. Every problem is
    recorded either way: the exit code and the view count them all.
    """
    global reported
    errors.append(msg)
    if REPORT_FOR is not None and not any(concerns(s) for s in subjects):
        return
    reported += 1
    print(f"  [!] {msg}", file=sys.stderr)


def concerns(subject: Path) -> bool:
    """Whether a problem about `subject` concerns a file named in --report-for — the file
    itself, or the tasks/ directory it sits in (a directory the contract does not allow
    keeps every task in it out of the index)."""
    subject = subject.resolve()
    return any(subject == wanted or subject in wanted.parents for wanted in REPORT_FOR or ())


def rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def parse_frontmatter(filepath: Path, rejected: list | None = None) -> dict | None:
    """The task's header, or None — with the reason reported, and added to `rejected` as
    (path, reason) when a list is given — when it has none."""
    data = task_header.read_file(filepath)
    if isinstance(data, str):
        error(f"{rel(filepath)}: {data}", filepath)
        if rejected is not None:
            rejected.append((filepath, data))
        return None
    return data


def validate(filepath: Path, data: dict, rejected: list | None = None) -> bool:
    """Report every problem found, then answer whether the task may enter the index. With a
    `rejected` list, each problem is also added to it as (path, problem) — one pair per problem.

    The rules are not written here: task_header.problems() holds them for the linter too,
    so what the generator refuses and what the linter flags cannot drift apart.
    """
    found = task_header.problems(data, SCHEMA, rel(filepath))
    for _, message in found:
        error(f"{rel(filepath)}: {message}", filepath)
        if rejected is not None:
            rejected.append((filepath, message))
    return not found


_task_dirs_cache: list[Path] | None = None


def search_bases() -> list[Path]:
    """Top-level directories holding the registry or any entity.

    A misplaced `tasks/` is looked for here, and so is every `status.md` that may carry
    an AUTO region. Derived from the contract rather than named: a repository whose
    knowledge sits under `departments/` and `company/` has nothing under `context/`
    for a hardcoded walk to find.
    """
    return LAYOUT.search_bases(extra=(REGISTRY_DIR,))


def find_task_dirs() -> list[Path]:
    """Every allowed tasks/ directory that exists, with misplaced ones reported.

    Cached: called from both the collector and the status.md pass, and a misplaced
    directory must be reported once, not once per caller.
    """
    global _task_dirs_cache
    if _task_dirs_cache is not None:
        return _task_dirs_cache
    for msg in LAYOUT.problems:
        error(msg)
    entity_dir = SCHEMA["entity_dir_name"]
    allowed = {p.resolve() for p in ALLOWED_TASK_DIRS}
    found: dict[Path, Path] = {}
    for base in search_bases():
        if not base.is_dir():
            continue
        for path in base.rglob(entity_dir):
            if not path.is_dir() or ARCHIVE_DIR in path.parts:
                continue
            if any(part.startswith(".") for part in path.relative_to(base).parts):
                continue
            if path.resolve() not in allowed:
                error(f"{rel(path)}: {entity_dir}/ directory somewhere the contract does not allow", path)
                continue
            found.setdefault(path.resolve(), path)
    _task_dirs_cache = sorted(found.values(), key=lambda p: p.as_posix())
    return _task_dirs_cache


def entity_of(tasks_dir: Path) -> tuple[str, Path | None]:
    """(display name, status.md path). The registry's tasks have no entity and no
    status.md; the company's (`company` in the contract) are an entity's like any other.

    The display name is the folder name alone, also for a project inside a department:
    names are unique across the repository (the linter holds that), so the department
    would add length to every row without adding information.
    """
    if tasks_dir.resolve() == REGISTRY_DIR.resolve():
        return "—", None
    parent = tasks_dir.parent
    return parent.name, parent / "status.md"


def is_task_file(f: Path) -> bool:
    """Whether `f` is a task — decided by task_header, which the linter asks as well."""
    return task_header.is_task_file(f.name)


def scan_ids() -> dict[str, list[Path]]:
    """Every id in the repository → the files carrying it, archived tasks included.

    Reads the id line straight out of the header (task_header.header_id) instead of going
    through parse_frontmatter(): an archived task is validated by nothing else, and a stale
    header in `_archive/` should not fill the console with complaints about work closed
    last quarter. What we need from it is one thing — that its number is spoken for.
    """
    found: dict[str, list[Path]] = {}
    for tasks_dir in find_task_dirs():
        candidates = list(tasks_dir.glob("*.md")) + list((tasks_dir / ARCHIVE_DIR).glob("*.md"))
        for f in sorted(candidates):
            if not is_task_file(f):
                continue
            text, _ = task_header.read_text(f)
            task_id = task_header.header_id(text) if text is not None else None
            if task_id:
                found.setdefault(task_id, []).append(f)
    return found


def check_id_uniqueness(ids: dict[str, list[Path]]) -> None:
    """An id is a promise that survives leaving the repository, so a second file
    claiming it is an error even when the first one is already archived: archiving
    does not return a number to the pool."""
    for task_id, paths in sorted(ids.items()):
        if len(paths) > 1:
            error(f"id `{task_id}` used by {len(paths)} files: " + ", ".join(rel(p) for p in paths),
                  *paths)


def next_id(ids: dict[str, list[Path]] | None = None, entity: Path | str | None = None, rng=None) -> str:
    """The next free identifier, in the contract's `id_scheme`.

    `sequential`: the highest number ever handed out in the series, plus one — derived by
    scanning rather than stored in a counter file. A counter would be a merge-conflict magnet:
    several sessions work in this repository at once, and each new task would touch the same
    line. Only identifiers of the series count: a drawn `org-4821` does not move it on.

    `entity-random`: `<prefix of entity>-NNNN` drawn until no task holds it. `entity` is the
    entity folder the task is born in (`company` names the company); without it, or for an entity
    with no prefix, id_alloc.IdError says what is missing. `rng`, a `random.Random`, makes the
    draw repeatable (seed.py: `plan` names what `apply` makes); without it the draw is id_alloc's
    own.

    In both schemes the numbers counted are `ids` (the working tree's, archives included, by
    default; a caller planning several tasks in one run adds the ones it planned) together with
    the numbers spoken for elsewhere (taken_elsewhere()).
    """
    if ids is None:
        ids = scan_ids()
    taken = set(ids) | taken_elsewhere()
    if ID_SCHEME == SEQUENTIAL:
        highest = 0
        for task_id in taken:
            number = task_header.sequential_number(task_id, ID_PREFIX)
            if number is not None:
                highest = max(highest, number)
        return f"{ID_PREFIX}-{highest + 1}"
    alloc = id_alloc()
    if entity is None:
        raise alloc.IdError("`id_scheme: entity-random` draws the number under the prefix of the "
                               "entity the task is born in — name it: --entity <entity folder> "
                               "(or `company`)")
    if str(entity) == "company":
        company = LAYOUT.company_entity()
        if company is None:
            raise alloc.IdError("the task contract names no company entity (`company:`), or its "
                                   "folder does not exist")
        entity = company
    entity = Path(entity)
    if not entity.is_absolute():
        entity = REPO_ROOT / entity
    prefix = alloc.entity_prefix(REPO_ROOT, SCHEMA, entity, LAYOUT)
    return alloc.draw(prefix, taken, rng)


# The numbers id_alloc.taken_ids() found outside this working tree's task folders, read once per
# configure(); and the warnings this process has printed — each once, on standard error, never on
# standard output (a caller reads the number from there).
_taken_cache: set[str] | None = None
_said: set[str] = set()


def _warn(lines) -> None:
    for line in lines:
        if line not in _said:
            _said.add(line)
            print(f"[!] numbers: {line}", file=sys.stderr)


def taken_elsewhere() -> set[str]:
    """The numbers spoken for outside this working tree's task folders: HEAD, the tip of the
    origin's main branch as last fetched (nothing is fetched here — the number is checked
    locally), other branches and other worktrees as the contract's `id_allocation` says
    (id_alloc.taken_ids, D1 of the change `mechanizmy-rejestru-dla-instancji`). Read once per
    configure(). A copy of the generator without id_alloc.py beside it (a hook's) gets none —
    the working tree alone, and a warning."""
    if _taken_cache is None:
        taken_ids(do_fetch=False, include_worktree=False)
    return set(_taken_cache or ())


def taken_ids(do_fetch: bool, schema_path=None, include_worktree: bool = True) -> tuple[dict, str]:
    """Every identifier spoken for — the working tree's, archives included, as `--next-id` counts
    them, plus those id_alloc.taken_ids() finds elsewhere (after a fetch of the origin's main
    branch when `do_fetch`) — and one line saying where they came from. The remote, the branch and
    the excluded folders are the reservation tool's settings (tools/task-reserve/). Fills the cache
    taken_elsewhere() reads, so a seed's numbers are counted against what this call read."""
    global _taken_cache
    ids = scan_ids() if include_worktree else {}
    _taken_cache = set()
    try:
        alloc = id_alloc()
    except ImportError:
        why = "tools/tasks/id_alloc.py is not beside the generator"
        _warn([f"{why} — the number comes from the working tree only; HEAD, other branches and the "
               "origin are not read"])
        return ids, f"numbers: working tree only — {why}"
    contract = SCHEMA
    if schema_path is not None and Path(schema_path).resolve() != SCHEMA_PATH:
        contract = task_header.load_contract(schema_path, REPO_ROOT)
    reserve_dir = Path(__file__).resolve().parent.parent / "task-reserve"
    sys.path.insert(0, str(reserve_dir))
    try:
        import reserve  # noqa: PLC0415 — the remote, its branch and the excluded folders live there, once
        settings = reserve.load_settings()
        remote = f"{settings.remote}/{settings.branch}"
        has_remote = reserve.git(REPO_ROOT, "remote", "get-url", settings.remote).code == 0
        fetched = ""
        if do_fetch and has_remote:
            ok, why = reserve.fetch(REPO_ROOT, settings)
            fetched = "fetched" if ok else f"fetch failed: {why}"
        found = alloc.collect(REPO_ROOT, contract, worktree=False, origin_ref=f"refs/remotes/{remote}",
                              exclude=settings.scan_exclude)
    except Exception as exc:  # noqa: BLE001 — best effort: the other sources only widen the count
        why = f"the numbers outside the working tree could not be read ({exc})"
        _warn([why])
        return ids, f"numbers: working tree only — {why}"
    finally:
        if str(reserve_dir) in sys.path:
            sys.path.remove(str(reserve_dir))
    _taken_cache = set(found.ids)
    _warn(found.warnings)
    for task_id in found.ids:
        ids.setdefault(task_id, [])
    return ids, sources_note(found, remote, settings.remote, has_remote, fetched)


def sources_note(found, remote: str, remote_name: str, has_remote: bool, fetched: str) -> str:
    """One line saying where the numbers came from: the mandatory sources, the state of the fetch,
    how many other revisions and worktrees were read."""
    if not found.git:
        return f"numbers: working tree only — {REPO_ROOT.as_posix()} is no git repository"
    read = ["working tree"] + (["HEAD"] if found.head else [])
    if found.origin:
        line = f"numbers: {', '.join(read)} and {remote} ({fetched or 'last fetch, not refreshed'})"
    else:
        line = f"numbers: {' and '.join(read)}"
        if not has_remote:
            line += f" — no remote `{remote_name}`"
        else:
            line += f" — no `{remote}` to read" + (f" ({fetched})" if fetched else "")
    if not found.branches:
        line += "; other branches off (`id_allocation.branches: false`)"
    else:
        line += f"; {found.revisions} other revision(s)"
    if found.worktree_files:
        line += f"; the task files of {found.worktrees} other worktree(s)"
    return line


def candidate_count() -> int:
    """How many files look like tasks, before any of them is validated."""
    return sum(
        1
        for tasks_dir in find_task_dirs()
        for f in tasks_dir.glob("*.md")
        if is_task_file(f)
    )


def collect_tasks(rejected: list | None = None) -> list[dict]:
    """Every task file the header rules accept, as its header plus `path`, `entity`,
    `status_file` and `tasks_dir`. `rejected`, when given, receives (path, problem) for every
    problem of a file the rules refuse — one pair per problem, a file with no header once —
    for the public reads (index_query.py and regen_today.py `--json`); without it nothing
    changes for the callers."""
    tasks = []
    for tasks_dir in find_task_dirs():
        entity, status_file = entity_of(tasks_dir)
        for f in sorted(tasks_dir.glob("*.md")):
            if not is_task_file(f):
                continue
            data = parse_frontmatter(f, rejected)
            if data is None:
                continue
            if not validate(f, data, rejected):
                continue
            tasks.append(
                {
                    "path": f,
                    "entity": entity,
                    "status_file": status_file,
                    "tasks_dir": tasks_dir,
                    **data,
                }
            )
    return tasks


def sort_key(task: dict) -> tuple:
    due = str(task.get("due") or "9999-99-99")
    return (due, PRIORITY_RANK.get(task.get("priority"), 99), task["entity"].lower())


def link_from(source: Path, task: Path) -> str:
    return os.path.relpath(task, source.parent).replace(os.sep, "/")


def link_text(title: str) -> str:
    """Escape brackets: a title like `[O1] Druga warstwa` would break the link syntax."""
    return str(title).replace("[", "\\[").replace("]", "\\]")


def has_section(name: str) -> bool:
    """Whether the contract asks for an optional section of the index (OPTIONAL_SECTION_LABELS)."""
    return all(k in LABELS for k in OPTIONAL_SECTION_LABELS[name])


def index_title(t: dict, href: str) -> str:
    """The title cell of an index row: the link, and after it the executor's mark when the task
    has an executor and the contract a mark (EXECUTOR_LABEL)."""
    cell = f"[{link_text(t['title'])}]({href})"
    if t.get("executor") and EXECUTOR_LABEL in LABELS:
        cell += " " + LABELS[EXECUTOR_LABEL].format(executor=t["executor"])
    return cell


def is_undated_todo(t: dict) -> bool:
    """A ⚪ task nobody picked up: `todo`, with neither `start` nor `due`."""
    return t.get("status") == "todo" and not t.get("start") and not t.get("due")


def render_index(tasks: list[dict]) -> str:
    live = [t for t in tasks if t.get("status") in LIVE_STATUSES]
    done = [t for t in tasks if t.get("status") == "done"]
    leaves_out = UNDATED_LABEL in LABELS
    hidden = [t for t in live if leaves_out and is_undated_todo(t)]
    shown = [t for t in live if not (leaves_out and is_undated_todo(t))]

    lines = [f"## {LABELS['index_heading']}", ""]
    if shown:
        lines.append(LABELS["index_table_header"])
        lines.append(LABELS["index_table_divider"])
        for t in sorted(shown, key=sort_key):
            href = link_from(INDEX_FILE, t["path"])
            lines.append(
                f"| `{t['id']}` | {t['entity']} | {index_title(t, href)} "
                f"| {OWNER_LABEL.get(t['owner'], t['owner'])} "
                f"| {STATUS_ICON[t['status']]} | {t['priority']} "
                f"| {t.get('start') or '—'} | {t.get('due') or '—'} |"
            )
    else:
        lines.append(LABELS["index_empty"])
    if hidden:
        lines.append("")
        lines.append(LABELS[UNDATED_LABEL].format(count=len(hidden)))
    lines.append("")

    groups: dict[str, list[dict]] = {}
    for t in live:
        if t.get(GROUP_FIELD) and has_section("groups"):
            groups.setdefault(str(t[GROUP_FIELD]), []).append(t)
    if groups:
        lines.append(f"## {LABELS['groups_heading']}")
        lines.append("")
        for name in sorted(groups):
            lines.append(f"### {name}")
            lines.append("")
            for t in sorted(groups[name], key=sort_key):
                href = link_from(INDEX_FILE, t["path"])
                lines.append(
                    f"- {STATUS_ICON[t['status']]} `{t['id']}` "
                    f"[{link_text(t['title'])}]({href}) — {t['entity']}, "
                    f"{OWNER_LABEL.get(t['owner'], t['owner'])}, "
                    f"{LABELS['group_line_due']} {t.get('due') or '—'}"
                )
            lines.append("")

    if done and has_section("archive"):
        lines.append(f"## {LABELS['archive_heading']}")
        lines.append("")
        for t in sorted(done, key=lambda x: str(x.get("closed") or "")):
            href = link_from(INDEX_FILE, t["path"])
            lines.append(
                f"- `{t['id']}` [{link_text(t['title'])}]({href}) — {t['entity']}, "
                f"{LABELS['archive_line_closed']} {t.get('closed')}"
            )
        lines.append("")

    # The lookup table. Its reader is a session working in a different repository, which
    # was handed an identifier and nothing else: it cannot guess the entity, and must not
    # go hunting through tasks/ directories by content. Paths are relative to the repo
    # root with POSIX separators, because that reader is not necessarily on this OS.
    lines.append(f"## {LABELS['id_map_heading']}")
    lines.append("")
    if live:
        lines.append(LABELS["id_map_table_header"])
        lines.append(LABELS["id_map_table_divider"])
        for t in sorted(live, key=lambda x: int(str(x["id"]).rsplit("-", 1)[1])):
            lines.append(f"| `{t['id']}` | `{rel(t['path'])}` |")
    else:
        lines.append(LABELS["id_map_empty"])
    lines.append("")

    lines.append(LABELS["index_footer"].format(live=len(live), done=len(done), date=run_date()))
    return "\n".join(lines)


_run_date: str | None = None


def run_date() -> str:
    """Today's date, taken once per run: --stage renders the index twice, and two renders
    straddling midnight UTC would leave the working tree differing from the commit."""
    global _run_date
    if _run_date is None:
        _run_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return _run_date


def render_status_section(tasks: list[dict]) -> str:
    """An entity's board: a full row for a task in progress or blocked, a count of the rest.

    Which tasks get a row is BOARD_ROW_STATUSES; the count's text is the contract's
    `status_rest_line`. A board with no row has the count alone, and a board with no live
    task at all the contract's empty state."""
    live = [t for t in tasks if t.get("status") in LIVE_STATUSES]
    if not live:
        return LABELS["status_empty"]
    rows = [t for t in live if t.get("status") in BOARD_ROW_STATUSES]
    lines = []
    if rows:
        lines = [LABELS["status_table_header"], LABELS["status_table_divider"]]
    for t in sorted(rows, key=sort_key):
        href = link_from(t["status_file"], t["path"])
        # The start date belongs here as much as in the cross-entity index: it says since
        # when a task has been in play, and an open task with no start is one nobody has
        # dated — both are questions the window model exists to answer.
        lines.append(
            f"| `{t['id']}` | {STATUS_ICON[t['status']]} | [{link_text(t['title'])}]({href}) "
            f"| {OWNER_LABEL.get(t['owner'], t['owner'])} "
            f"| {t.get('start') or '—'} | {t.get('due') or '—'} |"
        )
    rest = len(live) - len(rows)
    if rest:
        if lines:
            lines.append("")
        lines.append(LABELS["status_rest_line"].format(count=rest))
    return "\n".join(lines)


def manual_part(text: str) -> list[str]:
    """Lines outside the AUTO region — the hand-written part of a file.

    Used by the daily report to read 🔴 rows from status.md: the generated section
    holds tasks, and a task is never the same thing as waiting on an outside party.
    """
    out, inside = [], False
    for line in text.splitlines():
        if AUTO_START in line:
            inside = True
            continue
        if AUTO_END in line:
            inside = False
            continue
        if not inside:
            out.append(line)
    return out


def write_auto_region(target: Path, body: str, heading: str | None = None) -> bool:
    """Replace the AUTO region, appending the section when the file has no markers."""
    if not target.exists():
        error(f"{rel(target)}: file does not exist — AUTO section not written", target)
        return False
    content = target.read_text(encoding="utf-8")
    block = f"{AUTO_START}\n{body}\n{AUTO_END}"
    pattern = re.compile(re.escape(AUTO_START) + r".*?" + re.escape(AUTO_END), re.DOTALL)
    if pattern.search(content):
        new_content = pattern.sub(lambda _: block, content)
    elif heading:
        new_content = content.rstrip("\n") + f"\n\n{heading}\n\n{block}\n"
    else:
        error(f"{rel(target)}: no AUTO:START/AUTO:END markers", target)
        return False
    if new_content == content:
        return False
    target.write_text(new_content, encoding="utf-8")
    return True


def regenerate(tasks: list[dict]) -> list[str]:
    """Rewrite the registry index and every board from `tasks`; the paths rewritten."""
    changed = []
    if write_index(tasks):
        changed.append(rel(INDEX_FILE))

    by_status_file: dict[Path, list[dict]] = {}
    for t in tasks:
        if t["status_file"] is not None:
            by_status_file.setdefault(t["status_file"], []).append(t)
    # Entities that own a tasks/ directory get a section even when it is empty, and every
    # status.md that already carries an AUTO region gets rewritten even when its tasks/
    # directory is gone. Deriving the set from the tasks alone would leave the last
    # deleted task frozen in the file forever.
    for tasks_dir in find_task_dirs():
        _, status_file = entity_of(tasks_dir)
        if status_file is not None:
            by_status_file.setdefault(status_file, [])
    for base in search_bases():
        for status_file in base.rglob("status.md") if base.is_dir() else ():
            if AUTO_START in status_file.read_text(encoding="utf-8"):
                by_status_file.setdefault(status_file, [])
    for status_file, entity_tasks in sorted(by_status_file.items()):
        if write_auto_region(status_file, render_status_section(entity_tasks),
                             heading=LABELS["status_heading"]):
            changed.append(rel(status_file))
    return changed


# Versions of the registry index, besides the file itself, that a difference in the footer
# date alone is measured against — HEAD's, under --stage.
INDEX_BASELINES: list[str] = []

AUTO_BODY = re.compile(re.escape(AUTO_START) + r"\n(.*?)\n" + re.escape(AUTO_END), re.DOTALL)
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def write_index(tasks: list[dict]) -> bool:
    """Rewrite the registry index — unless the footer's date is all that would change.

    The footer carries the date of the run, so without this every run on a later day
    rewrote an index nothing had changed in: a commit of one board carried an index
    change nobody made, and a generated file regenerated from a commit never came back to
    HEAD's version. The date now moves only together with the index's content."""
    body = render_index(tasks)
    current = INDEX_FILE.read_text(encoding="utf-8") if INDEX_FILE.exists() else ""
    for version in (current, *INDEX_BASELINES):
        found = AUTO_BODY.search(version.replace("\r\n", "\n"))
        if found and footer_date_only(found.group(1), body):
            body = found.group(1)
            break
    return write_auto_region(INDEX_FILE, body)


def footer_date_only(old: str, new: str) -> bool:
    """Whether two renderings of the index differ in the footer's date at most."""
    old_lines, new_lines = old.split("\n"), new.split("\n")
    return (len(old_lines) == len(new_lines) and old_lines[:-1] == new_lines[:-1]
            and ISO_DATE.sub("", old_lines[-1]) == ISO_DATE.sub("", new_lines[-1]))


def wrong_contract(tasks: list[dict], schema_path) -> bool:
    """Whether every task failed validation at once — reported here when it did.

    That is not a repository in a bad state — it is this tool pointed at the wrong
    `--schema`, and the damage is silent: without this, the run would rewrite the index to
    "no live tasks" and every entity's AUTO section to empty, then exit 0. Reported once,
    before anything is written, and the caller exits non-zero even without --strict: the
    operator ran it wrong.
    """
    candidates = candidate_count()
    if not candidates or tasks:
        return False
    print(
        f"[!] {candidates} task file(s) found, none valid under "
        f"{Path(schema_path or DEFAULT_SCHEMA)} — nothing written.\n"
        "    This is almost always the wrong contract. The generator ships a neutral\n"
        "    default beside itself; a repository in use passes its own:\n"
        "      tools/py <path>/regen.py --schema tools/tasks/schema.yaml",
        file=sys.stderr,
    )
    return True


def set_report_for(paths: list[str] | None) -> None:
    """Bind --report-for to the current root. An empty list prints no problem at all."""
    global REPORT_FOR, reported
    reported = 0
    REPORT_FOR = None if paths is None else tuple((REPO_ROOT / p).resolve() for p in paths)


def read_paths(source: str) -> list[str]:
    """The paths of --report-for-file: one per line, from a file or from standard input (`-`),
    read as UTF-8 bytes so a Polish letter survives any console code page; a trailing \\r (a
    line written on Windows) and blank lines are dropped."""
    data = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
    return [line.rstrip("\r") for line in data.decode("utf-8").split("\n") if line.strip()]


def print_paths(paths: list[str]) -> None:
    # A machine contract, read line by line: a bare \n on every platform, like git's own
    # --porcelain. Text-mode stdout on Windows writes \r\n, and bash strips that pair from
    # the end of the output only — every path but the last then carried a \r, which is how
    # the registry index once fell out of every commit on Windows without a word.
    # A stand-in without reconfigure() (a test's StringIO) never translates anyway.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")
    for path in paths:
        print(path)


def finish(strict: bool) -> int:
    """The closing line about problems, and the exit code they call for."""
    if not errors:
        return 0
    if REPORT_FOR is None:
        print(f"[!] {len(errors)} validation error(s) — see stderr", file=sys.stderr)
    elif reported:
        print(f"[!] {reported} problem(s) in the files named above — a task whose header "
              "has one is left out of the index and every board", file=sys.stderr)
    return 1 if strict else 0


# --- --stage: what the commit holds, not what the working tree holds ----------------------
#
# The working tree is shared: other sessions keep their work in progress there — a task
# file not yet added, a line in a board not yet staged, a whole new entity. Regenerated from
# the working tree and staged with `git add`, the index and the boards carried all of it
# into somebody else's commit: a row for a task the commit does not contain (a dead link in
# every other clone), a board line nobody meant to commit, a board file nobody added. So the
# staged versions are regenerated from a snapshot of the git index — exactly what the commit
# will hold, whether it is a plain commit or one naming its paths (git runs the hook on a
# temporary index then, and GIT_INDEX_FILE points at it) — and staged from that snapshot,
# never from the working tree. The working tree is regenerated as well, so it keeps showing
# the whole picture, work in progress included; none of it is staged.

class GitError(Exception):
    pass


def git(*args: str, input: bytes | None = None, cwd: Path | None = None,
        env: dict | None = None) -> bytes:
    """Run git (in the repository root by default); its stdout, or GitError with git's words."""
    proc = subprocess.run(["git", *args], cwd=cwd or REPO_ROOT, input=input, capture_output=True,
                          env=env)
    if proc.returncode != 0:
        said = proc.stderr.decode("utf-8", "replace").strip()
        raise GitError(said or f"git {args[0]} exited with {proc.returncode}")
    return proc.stdout


def index_entries() -> dict[str, tuple[str, str]]:
    """Path → (mode, object id) for every entry of the index at stage 0."""
    entries = {}
    for record in git("ls-files", "--stage", "-z").split(b"\0"):
        if not record:
            continue
        meta, path = record.split(b"\t", 1)
        mode, sha, stage = meta.decode("ascii").split()
        if stage == "0":
            entries[path.decode("utf-8", "surrogateescape")] = (mode, sha)
    return entries


def read_by_generator(paths) -> list[str]:
    """The repository paths the snapshot needs: what the generator reads — task files
    (archived ones included, their ids are spoken for), boards, department markers, the
    company's declaration, the registry — and every `.gitattributes`, which `git add` reads from the snapshot when it
    stages the result. The layout needs no more than these to find every entity that has a
    board or a task. And the modules of the contract's field validators: the pass over a commit
    judges its task headers with the validator the commit holds, not with the working tree's."""
    bases = {b.relative_to(REPO_ROOT).parts[0] for b in search_bases()}
    registry = REGISTRY_DIR.relative_to(REPO_ROOT).parts
    index = rel(INDEX_FILE)
    names = ("status.md", LAYOUT.marker, layout_mod.COMPANY_DECLARATION)
    entity_dir = SCHEMA["entity_dir_name"]
    modules = {v.module for v in task_header.validators(SCHEMA).values()}
    wanted = []
    for path in paths:
        parts = path.split("/")
        if path == index or path in modules or parts[-1] == ".gitattributes" or (
                parts[0] in bases and (parts[-1] in names or entity_dir in parts[:-1]
                                       or tuple(parts[:len(registry)]) == registry)):
            wanted.append(path)
    return wanted


def write_snapshot(snapshot: Path, paths: list[str], entries: dict[str, tuple[str, str]]) -> list[str]:
    """Write these index entries under `snapshot`, read from the object store in one pass;
    the paths written.

    Objects rather than `git checkout-index`: that refuses an entry with the skip-worktree
    bit, or one outside a sparse checkout, and one such entry anywhere would stop the whole
    run. The generator reads line endings either way, so no checkout filter is needed."""
    if not paths:
        return []
    shas = [entries[p][1] for p in paths]
    out = git("cat-file", "--batch", input="".join(f"{s}\n" for s in shas).encode("ascii"))
    pos = 0
    written = []
    for path in paths:
        end = out.index(b"\n", pos)
        header = out[pos:end].split()
        pos = end + 1
        if len(header) < 3:  # "<id> missing" — nothing to read, nothing to regenerate from
            continue
        size = int(header[2])
        target = snapshot / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(out[pos:pos + size])
        if entries[path][0] == "100755":
            target.chmod(0o755)
        pos += size + 1
        written.append(path)
    return written


# --- the kept snapshot: the index's files, written once and brought up to date -------------
#
# Both generators of the pre-commit hook (this one and the board blocks, tools/events/
# project.py) read what the commit holds from a snapshot of the index. Written afresh, that
# is some 2,400 files created and deleted twice per commit — on Windows, with the virus
# scanner opening each, seconds of the hook's time (cut 8 of example-department-8775). So the
# snapshot is kept in the git directory between commits, with a record of the index entry
# each file was written from, and every run rewrites only the entries that changed since.
#
# The record is the only thing trusted. It is taken away before the copy is touched and
# written back only after a run that ended in order, with the files the generator rewrote
# forgotten (removed, so the next run writes them from the index again): a run that dies
# halfway leaves no record, and the next one starts from an empty copy. A copy somebody else
# holds — a second run at once, in this worktree — is not waited for: that run gets a
# snapshot of its own in the temporary directory, as before.

SNAPSHOT_KEPT = "index-snapshot"
SNAPSHOT_RECORD_VERSION = 1
SNAPSHOT_LOCK_STALE = 600  # seconds; a lock older than this belongs to a run that died


class Snapshot:
    """The index's files under `root`, for one run: kept in the git directory, or temporary."""

    def __init__(self, root: Path, home: Path | None, record: dict | None):
        self.root = root
        self._home = home
        self._record = record
        self._settled = False

    def forget(self, paths) -> None:
        """Say which files the run rewrote — they leave the copy — and that it ended in order."""
        if self._home is not None and self._record is not None:
            for path in paths:
                self._record.pop(path, None)
                try:
                    _remove_file(self.root, path)
                except OSError:
                    self._record = None  # a file the record cannot vouch for: start afresh
                    break
        self._settled = True

    def close(self) -> None:
        if self._home is None:
            shutil.rmtree(self.root, ignore_errors=True)
            return
        try:
            if self._settled and self._record is not None:
                record = self._home / "files.json"
                part = record.with_name("files.json.part")
                part.write_text(json.dumps({"version": SNAPSHOT_RECORD_VERSION,
                                            "files": self._record}), encoding="utf-8")
                os.replace(part, record)
        except OSError:
            pass  # no record: the next run starts afresh
        finally:
            _release(self._home)


def open_snapshot(paths: list[str], entries: dict[str, tuple[str, str]], prefix: str) -> Snapshot:
    """A snapshot holding at least these index entries, as write_snapshot() would write them.

    The kept copy when it can be had, a temporary one when not; the kept copy may also hold
    other entries of the index, each exactly as the index has it — the board blocks read
    more of the index than this generator does, and the files this one does not read change
    nothing it writes. GitError or OSError when the temporary one cannot be written either."""
    home = _take_kept()
    if home is not None:
        try:
            record = _bring_up(home, paths, entries)
            return Snapshot(home / "tree", home, record)
        except (GitError, OSError, ValueError):
            # The copy is touched only once its record is gone, so whatever is left of it is
            # never trusted; a file the virus scanner still holds must not cost the run its
            # temporary snapshot.
            try:
                _empty(home)
            except OSError:
                pass
            _release(home)
    root = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        write_snapshot(root, paths, entries)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return Snapshot(root, None, None)


def _take_kept() -> Path | None:
    """The kept copy's folder, locked for this run; None when it cannot be had."""
    try:
        home = Path(git("rev-parse", "--git-path", SNAPSHOT_KEPT).decode("utf-8").strip())
        if not home.is_absolute():
            home = REPO_ROOT / home
        home.mkdir(parents=True, exist_ok=True)
        lock = home / "lock"
        try:
            lock.mkdir()
        except FileExistsError:
            if time.time() - lock.stat().st_mtime < SNAPSHOT_LOCK_STALE:
                return None
            lock.rmdir()
            lock.mkdir()
        return home
    except (GitError, OSError, UnicodeDecodeError):
        return None


def _release(home: Path) -> None:
    try:
        (home / "lock").rmdir()
    except OSError:
        pass


def _empty(home: Path) -> None:
    """Take the record away, then the files: a copy without a record is never trusted."""
    for name in ("files.json", "files.json.part"):
        try:
            (home / name).unlink()
        except FileNotFoundError:
            pass
    shutil.rmtree(home / "tree", ignore_errors=True)
    if (home / "tree").exists():
        raise OSError(f"{home / 'tree'}: the kept snapshot could not be emptied")


def _bring_up(home: Path, paths: list[str], entries: dict[str, tuple[str, str]]) -> dict:
    """Bring the kept copy up to the index for `paths`; the record of what it now holds."""
    tree = home / "tree"
    record = None
    try:
        data = json.loads((home / "files.json").read_text(encoding="utf-8"))
        if data.get("version") == SNAPSHOT_RECORD_VERSION and isinstance(data.get("files"), dict):
            record = {p: tuple(v) for p, v in data["files"].items()}
    except (OSError, ValueError, TypeError, AttributeError):
        record = None
    if record is None:
        _empty(home)
        record = {}
    else:
        (home / "files.json").unlink()
    # Whatever the index no longer holds as the copy has it leaves the copy first, so a file
    # that became a folder (or the other way round) finds its place free.
    for path, entry in list(record.items()):
        if entries.get(path) != entry:
            del record[path]
            _remove_file(tree, path)
    tree.mkdir(parents=True, exist_ok=True)
    for path in write_snapshot(tree, [p for p in paths if p not in record], entries):
        record[path] = entries[path]
    return record


def _remove_file(tree: Path, path: str) -> None:
    """Remove one file of the copy, and the folders it leaves empty."""
    target = tree / path
    try:
        target.unlink()
    except FileNotFoundError:
        pass
    parent = target.parent
    while parent != tree and tree in parent.parents:
        try:
            parent.rmdir()
        except OSError:  # not empty, or gone already
            break
        parent = parent.parent


def stage_files(snapshot: Path, paths: list[str], entries: dict[str, tuple[str, str]]) -> list[str]:
    """Stage the regenerated `paths` as `git add` would; the paths that made it.

    The object is made by `git add`, the snapshot standing in for the working tree — git's
    own filters, `.gitattributes`, and its rule that a file whose indexed version already
    ends its lines with CRLF is not normalised, which an object put together by hand broke.
    It runs on a scratch index holding only these entries, without their bits: `git add`
    straight into the commit's index silently skips an entry marked assume-unchanged (which
    `core.ignoreStat` puts on every file it adds) and refuses one outside a sparse checkout.
    The objects then go into the commit's index, and the bits the entries had are put back.
    A refusal is said, with git's own words — a swallowed failure is how the registry index
    once fell out of every commit on Windows and nothing said so."""
    if not paths:
        return []
    try:
        git_dir = git("rev-parse", "--absolute-git-dir").decode("utf-8").strip()
        bits = {}
        for record in git("--literal-pathspecs", "ls-files", "-v", "-z", "--", *paths).split(b"\0"):
            if record:
                bits[record[2:].decode("utf-8", "surrogateescape")] = chr(record[0])
    except GitError as refused:
        print(f"[!] the regenerated registry could not be staged — it is NOT in this commit "
              f"(the commit proceeds). git: {refused}", file=sys.stderr)
        return []

    staged = []
    with tempfile.TemporaryDirectory(prefix="regen-index-", ignore_cleanup_errors=True) as tmp:
        scratch = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        quiet = ("-c", "core.safecrlf=false", "-c", "core.fsmonitor=false",
                 "-c", "core.ignoreStat=false", "-c", "core.sparseCheckout=false")
        known = "".join(f"{entries[p][0]} {entries[p][1]}\t{p}\0" for p in paths if p in entries)
        try:
            # The same settings for every command on the scratch index: with core.ignoreStat
            # its own entries would come out marked assume-unchanged, and `git add` skip them.
            git(*quiet, "update-index", "-z", "--index-info", env=scratch,
                input=known.encode("utf-8", "surrogateescape"))
            git(*quiet, f"--git-dir={git_dir}", f"--work-tree={snapshot}", "--literal-pathspecs",
                "add", "--", *paths, cwd=snapshot, env=scratch)
            made = {}
            for record in git("ls-files", "--stage", "-z", env=scratch).split(b"\0"):
                if record:
                    meta, path = record.split(b"\t", 1)
                    mode, sha, _ = meta.decode("ascii").split()
                    made[path.decode("utf-8", "surrogateescape")] = (mode, sha)
            staged = [p for p in paths if p in made]
            git("update-index", "-z", "--index-info", input="".join(
                f"{made[p][0]} {made[p][1]}\t{p}\0" for p in staged).encode("utf-8", "surrogateescape"))
        except (GitError, OSError) as refused:
            print(f"[!] {', '.join(paths)} regenerated but could not be staged — NOT in this "
                  f"commit (the commit proceeds). git: {refused}", file=sys.stderr)
            return []
    for flag, has in (("--assume-unchanged", str.islower), ("--skip-worktree", lambda t: t in "Ss")):
        marked = [p for p in staged if has(bits.get(p, "H"))]
        if marked:
            try:
                git("update-index", flag, "--", *marked)
            except GitError as refused:
                print(f"[!] {', '.join(marked)}: staged, but its {flag[2:]} bit could not be "
                      f"put back. git: {refused}", file=sys.stderr)
    return staged


def allowed_task_dirs() -> set[str]:
    """The allowed tasks/ directories of the current root, as repository paths."""
    return {d.relative_to(REPO_ROOT).as_posix() for d in ALLOWED_TASK_DIRS}


def missing_from_commit(snapshot: Path, committed_dirs: set[str], commit_tasks: list[str],
                        indexed: dict[str, tuple[str, str]]) -> None:
    """Name what a task of this commit needs and the commit does not hold, though the
    working tree does (the layout is the working tree's by now): its entity's board, left
    unstaged, stays without the task; its department's marker, left unstaged — absent, or
    without the change that declares the task's collection — keeps the task out of the
    committed index, and the generator's own message about that points at the contract,
    not at the file."""
    working_dirs = allowed_task_dirs()
    registry = REGISTRY_DIR.relative_to(REPO_ROOT).as_posix()
    for path in commit_tasks:
        tasks_dir, name = path.rsplit("/", 1) if "/" in path else ("", path)
        if (tasks_dir == registry or tasks_dir not in working_dirs
                or not task_header.is_task_file(name)):
            continue
        if tasks_dir in committed_dirs:
            board = tasks_dir.rsplit("/", 1)[0] + "/status.md"
            if board not in indexed and (REPO_ROOT / board).is_file():
                print(f"  [!] {board}: not in this commit, so the board does not show {path}"
                      " — add it to the commit", file=sys.stderr)
            continue
        for department in LAYOUT.holders():
            if department.path not in (REPO_ROOT / path).parents:
                continue
            marker = department.marker.relative_to(REPO_ROOT).as_posix()
            if marker not in indexed:
                print(f"  [!] {marker}: not in this commit, so {path} is left out of the "
                      "committed index — add it to the commit", file=sys.stderr)
            elif same_text(REPO_ROOT / marker, snapshot / marker) is False:
                print(f"  [!] {marker}: its unstaged change is not in this commit, so {path} "
                      "is left out of the committed index — add it to the commit", file=sys.stderr)


def same_text(a: Path, b: Path) -> bool | None:
    """Whether two files hold the same text, line endings aside; None when one is unreadable."""
    try:
        return (a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n"))
    except OSError:
        return None


def absolute_git_env() -> None:
    """Git hands a hook GIT_INDEX_FILE as a path relative to where it runs the hook, and
    `git add` in stage_files() runs in the snapshot, where a relative path points at nothing."""
    for name in ("GIT_INDEX_FILE", "GIT_DIR", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"):
        value = os.environ.get(name)
        if value and not os.path.isabs(value):
            os.environ[name] = os.path.abspath(value)


def stage(args) -> int:
    """--stage: regenerate from the index and stage the result, then the working tree."""
    global REPORT_FOR, reported
    root = REPO_ROOT
    absolute_git_env()
    try:
        entries = index_entries()
    except GitError as refused:
        print(f"[!] --stage reads the git index, and git refused: {refused}", file=sys.stderr)
        return 1
    wanted = read_by_generator(entries)
    commit_tasks = [p for p in (args.report_for or ()) if p in entries]
    try:
        head_index = git("cat-file", "blob", f"HEAD:{rel(INDEX_FILE)}").decode("utf-8", "replace")
        INDEX_BASELINES[:] = [head_index]
    except GitError:  # no HEAD yet, or no index in it
        INDEX_BASELINES[:] = []

    try:
        kept = open_snapshot(wanted, entries, prefix="regen-stage-")
    except (GitError, OSError, ValueError) as refused:
        print(f"[!] could not read the index out for regeneration — nothing staged. "
              f"{refused}", file=sys.stderr)
        return 1
    try:
        snapshot = kept.root
        configure(snapshot, args.schema)
        set_report_for(args.report_for)
        tasks = collect_tasks()
        if wrong_contract(tasks, args.schema):
            kept.forget([])
            return 1
        check_id_uniqueness(scan_ids())
        rewritten = regenerate(tasks)
        committed_dirs = allowed_task_dirs()
        # `git` runs in the repository, not in the snapshot.
        configure(root, args.schema)
        staged = stage_files(snapshot, rewritten, entries)
        missing_from_commit(snapshot, committed_dirs, commit_tasks, entries)
        kept.forget(rewritten)
    finally:
        kept.close()

    # The problems worth printing were printed by the pass above — the one about the commit.
    # The working tree is regenerated for the eye, silently, and under the same guard. Its
    # field validators are the working tree's, which may hold somebody's uncommitted change: one
    # that will not load leaves the working tree as it is, in one sentence, and changes nothing
    # of what the pass above staged or of the exit code.
    committed = list(errors), REPORT_FOR, reported
    set_report_for([])
    try:
        tasks = collect_tasks()
        if tasks or not candidate_count():
            regenerate(tasks)
    except task_header.ContractError as exc:
        print(f"[!] the working tree is left unregenerated — its task contract cannot be used: {exc}",
              file=sys.stderr)
    finally:
        errors[:], REPORT_FOR, reported = committed

    print_paths(staged)
    return finish(args.strict)


# --- --verify: did the regeneration run for what a commit holds? -------------------------
#
# The hook that regenerates the registry can fail to run and say nothing anybody reads: a
# station where it was never installed, a commit made with --no-verify, a rebase (git runs no
# pre-commit hook for the commits it replays), a generator that failed and let the commit
# through with a warning. What is left is a commit whose generated files show the state from
# before it — and every reader of a board plans on that. So the check is made after the fact,
# on the commit itself: the generated files it holds are regenerated from what it holds, in a
# snapshot, and compared. Nothing in the repository or the working tree is written.

def tree_entries(ref: str) -> dict[str, tuple[str, str]]:
    """Path → (mode, object id) for every file of a commit's tree — the same shape as
    index_entries(), so a snapshot is written from either the same way."""
    entries = {}
    for record in git("ls-tree", "-r", "-z", "--full-tree", ref).split(b"\0"):
        if not record:
            continue
        meta, path = record.split(b"\t", 1)
        mode, kind, sha = meta.decode("ascii").split()
        if kind == "blob":
            entries[path.decode("utf-8", "surrogateescape")] = (mode, sha)
    return entries


def verify(ref: str, schema_path) -> list[str]:
    """The generated files of `ref` that a regeneration from `ref` would rewrite — empty
    when the registry index and every board's AUTO section match the tasks it holds.

    The footer's date alone is no difference (write_index measures it against the version
    `ref` carries). Raises GitError when the commit cannot be read, ValueError when the
    contract refuses every task of it (wrong_contract), and task_header.ContractError when a
    field validator of the contract will not load from the commit or fails on it — so a caller
    never mistakes "could not tell" for "in step"."""
    root = REPO_ROOT
    entries = tree_entries(ref)
    wanted = read_by_generator(entries)
    index_rel = rel(INDEX_FILE)
    INDEX_BASELINES[:] = []
    if index_rel in entries:
        INDEX_BASELINES[:] = [git("cat-file", "blob", f"{ref}:{index_rel}").decode("utf-8", "replace")]
    with tempfile.TemporaryDirectory(prefix="regen-verify-", ignore_cleanup_errors=True) as tmp:
        snapshot = Path(tmp)
        write_snapshot(snapshot, wanted, entries)
        try:
            configure(snapshot, schema_path)
            set_report_for([])
            tasks = collect_tasks()
            with open(os.devnull, "w", encoding="utf-8") as quiet:
                stderr, sys.stderr = sys.stderr, quiet
                try:
                    refused = wrong_contract(tasks, schema_path)
                finally:
                    sys.stderr = stderr
            if refused:
                raise ValueError(f"no task of {ref} is valid under the contract — wrong --schema?")
            return regenerate(tasks)
        finally:
            configure(root, schema_path)
            errors.clear()


def verify_main(args) -> int:
    """--verify: print the stale generated files of the commit, one per line; exit 1 when
    there is one, 0 when there is none, 2 when the commit could not be checked."""
    try:
        stale = verify(args.ref, args.schema)
    except (GitError, OSError, ValueError, task_header.ContractError) as failed:
        # ContractError: a field validator of the commit that will not load — one the commit
        # does not hold names its path — or that fails on a header of it.
        print(f"[!] --verify could not check {args.ref}: {failed}", file=sys.stderr)
        return 2
    print_paths(stale)
    return 1 if stale else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Regenerate the task registry index.")
    parser.add_argument("--strict", action="store_true", help="exit 1 when validation reports an error")
    parser.add_argument("--check", action="store_true", help="report only, write nothing")
    parser.add_argument(
        "--porcelain",
        action="store_true",
        help="print only the paths of rewritten files, one per line",
    )
    parser.add_argument(
        "--stage",
        action="store_true",
        help="for the pre-commit hook: regenerate from the git index and stage the result, "
             "regenerate the working tree without staging it, print the staged paths one "
             "per line",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="check, writing nothing, whether the generated files of a commit (--ref) match "
             "a regeneration from what it holds; print the stale ones one per line, exit 1 "
             "when there is one, 2 when the commit could not be checked",
    )
    parser.add_argument("--ref", default="HEAD",
                        help="the commit --verify checks (default: HEAD)")
    parser.add_argument(
        "--next-id",
        action="store_true",
        help="print the next free task identifier and exit (for the skill that creates tasks)",
    )
    parser.add_argument("--entity", default=None,
                        help="with --next-id under `id_scheme: entity-random`: the entity folder the "
                             "task is born in (from the root, or absolute), or `company`")
    parser.add_argument("--root", default=None,
                        help="repository root (default: git toplevel, else cwd)")
    parser.add_argument("--schema", default=None,
                        help="path to schema.yaml (default: the one next to this script)")
    parser.add_argument(
        "--report-for",
        nargs="+",
        metavar="PATH",
        default=None,
        help="print only the problems concerning these repository-relative paths — the "
             "pre-commit hook passes the task files of the commit (everything is still "
             "checked, and still counted by --strict)",
    )
    parser.add_argument(
        "--report-for-file",
        metavar="FILE",
        default=None,
        help="the same as --report-for, the paths read one per line from FILE (`-`: standard "
             "input) — the pre-commit hook passes them this way, since a commit of tens of "
             "thousands of paths outgrows any command line ('Argument list too long')",
    )
    args = parser.parse_args()
    if args.report_for_file:
        args.report_for = [*(args.report_for or ()), *read_paths(args.report_for_file)]
    # A contract the tools cannot use stops the run with code 2 before anything is written —
    # its shape (configure) or a field validator at the first header it judges (problems).
    try:
        return run_args(args)
    except ContractExit as exc:
        print(exc.reason, file=sys.stderr)
        return 2
    except task_header.ContractError as exc:
        print(f"[!] the task contract cannot be used — nothing written: {exc}", file=sys.stderr)
        return 2


def run_args(args) -> int:
    """main() past its arguments: the run, the contract errors left to main()."""
    configure(args.root, args.schema)
    set_report_for(args.report_for)

    if args.next_id:
        try:
            print(next_id(entity=args.entity))
        except Exception as exc:  # noqa: BLE001 — id_alloc.IdError, imported only under entity-random
            if type(exc).__name__ != "IdError":
                raise
            print(f"[!] no identifier: {exc}", file=sys.stderr)
            return 2
        return 0

    if args.stage:
        return stage(args)

    if args.verify:
        return verify_main(args)

    tasks = collect_tasks()
    if wrong_contract(tasks, args.schema):
        return 1

    check_id_uniqueness(scan_ids())

    if args.check:
        live = sum(1 for t in tasks if t.get("status") in LIVE_STATUSES)
        print(f"[=] {live} live tasks, {len(errors)} errors (check — nothing written)")
        return 1 if errors and args.strict else 0

    changed = regenerate(tasks)

    live = sum(1 for t in tasks if t.get("status") in LIVE_STATUSES)
    if args.porcelain:
        print_paths(changed)
    elif changed:
        print(f"[+] Task registry: {live} live, {len(changed)} file(s) updated")
        for path in changed:
            print(f"    {path}")
    else:
        print(f"[=] Task registry unchanged ({live} live)")

    return finish(args.strict)


if __name__ == "__main__":
    sys.exit(main())
