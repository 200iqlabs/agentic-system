#!/usr/bin/env python3
"""decision_number — the next free number of the decision register, over its three local copies and the decision files.

    tools/py tools/decision-number/decision_number.py [--series decyzje|reguly-rejestru-decyzji]

A person or the main agent runs it by hand, and the
decisions tool takes the number of a new decision file from it (`tools/decisions/decisions.py new`, through
`number_for`) — one count of decision numbers, not two that drift apart. A session used to take the largest `D<n>` of
the decision register in its own working tree and add one, so two stations handed out the same number and the sync
renumbered one of them afterwards. This script takes the largest number of the series in four places and adds one,
the way the task-number reservation counts (`tools/task-reserve/reserve.py next`):

- the register in the working tree — rows written and not committed yet;
- the register in HEAD;
- the register in the remote's main branch as the last fetch left it (`refs/remotes/origin/<main branch>`, the branch
  from `main_branch` in tools/deployment/deployment.yaml). It fetches nothing: a number another station took after
  that fetch is not seen, and the sync renumbers such a collision;
- the decision files in the working tree — one file per decision in a folder `decisions/`,
  the number in the header line `id: D<n>`: every such folder of the repository, tracked or new and not
  ignored, as git lists them, because one series of numbers covers the company, its departments and projects and the
  register the declaration names is the series register `registry/decisions/_index.md`, generated from those files
 . A file no register shows yet — written, the register not regenerated — still holds its number. Only
  the working tree is read: a file committed or pushed is shown by the register's row in HEAD or on origin,
  regenerated in the same commit. The decisions tool's `new` names one folder instead (`number_for(folder=…)`).

Which file is the register, and how a row carries its number, is not written here: it is the declaration of numbered
registers the sync tool reads (`tools/sync-git/config.yaml`, its counters `decyzje` and `reguly-rejestru-decyzji` —
both series of one register), read with that tool's own module (`tools/sync-git/counters.py`). A register that moves —
projects move into departments — moves for both tools with one line of the declaration.

No network, and nothing written: every git command reads a local ref or object, with lazy fetching off and every
transport protocol refused. In a partial clone (`blob:none`) a copy of the register that is not on this computer yet
is not downloaded; that source is reported as `unsettled`, and the number is given from the others with a warning.
The decision files alone give no number: a register read in no copy says nothing about how far the series went.

Output, plain text: the first line `next: <number>`, then the series and the register, then one line per source with
the largest number it holds, or why it gave none, and a warning line when a source was not read. No row of the
register and no line of a decision file is ever printed.

Exit: 0 with the report — also when a source was not read, which the report says; 1 with the reason on stderr when
the series is not served, the declaration does not name it or names a path outside the repository, or the register
could be read in none of its copies.

A DRAWN IDENTIFIER. A repository whose decisions settings say `id_scheme: entity-random`
(tools/decisions/config.yaml) gives a new decision `<entity prefix>-D<NNNN>`, NNNN drawn from 1000–9999, instead of the
next number of the series:

    tools/py tools/decision-number/decision_number.py --entity <entity folder>

The entity is the folder whose `decisions/` the decision goes to — the company, a department, a project or a collection
entity, or `registry` for a decision of no entity; its prefix comes from tools/tasks/id_alloc.py (`entity_prefix`: the
company's `prefix`, a department's from its marker, a project's and a collection's from its department, `registry` from
the task contract's `foundation_prefix`), so a task and a decision born in one entity carry one prefix. A drawn id is
taken only when none of the same four places holds it — the register's rows in the working tree, HEAD and the last
fetched origin (rows the declaration's `drawn_entry` reads) and the `id:` of every decision file in every `decisions/`
folder of the working tree — and drawn again while one does; another station's id taken after the last fetch is not
seen, and the sync gives the rarer collision a new draw in the same prefix (tools/sync-git/counters.py). The first line
is `next: <prefix>-D<NNNN>`; a source not read is a warning, and the draw is still given — a drawn id needs no count of
how far the series went. Without `--entity` such a repository is refused (the next `D<n>` would be wrong there); with
`--entity` a repository of the sequential series is refused too. `tools/decisions/decisions.py new` draws through
`draw_for`.
"""
from __future__ import annotations

import argparse
import os
import random
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                                   # tools/decision-number → the repository
VENDOR = ROOT / "tools" / "_vendor"
SYNC_GIT = ROOT / "tools" / "sync-git"
DEPLOYMENT = ROOT / "tools" / "deployment"
TASKS = ROOT / "tools" / "tasks"                         # id_alloc.py: an entity's prefix, the range of a draw
DECISIONS_SETTINGS = Path("tools") / "decisions" / "config.yaml"   # `id_scheme`, `schema` — from the root
TASK_CONTRACT = Path("tools") / "tasks" / "schema.yaml"            # when the decisions settings name none

for folder in (SYNC_GIT, VENDOR, DEPLOYMENT):
    sys.path.insert(0, str(folder))

import common      # noqa: E402  — the sync tool's module: where its declaration lies, the YAML reader
import counters    # noqa: E402  — the sync tool's reading of the declaration and of a register's rows
import deployment  # noqa: E402  — the reader of the deployment's shared values: the main branch

# The counters of the declaration this tool serves — both series of the decision register; the first is the default.
SERIES = ("decyzje", "reguly-rejestru-decyzji")
REMOTE = "origin"
MAX_BYTES = 16 * 1024 * 1024                             # a copy of the register larger than this is not read
HEADER_BYTES = 64 * 1024                                 # a decision file's number is in its header; no more is read
MAX_FILES = 20000                                        # a decisions folder with more files is not read
GIT_TIMEOUT = 30
NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
PROTOCOLS = ("file", "git", "ssh", "http", "https", "ext", "ftp", "ftps")
# Given on the command line, so they win over every configuration file of the station.
GIT_OPTIONS = ("--literal-pathspecs", "-c", "protocol.allow=never",
               *(word for p in PROTOCOLS for word in ("-c", f"protocol.{p}.allow=never")),
               "-c", "gc.auto=0", "-c", "maintenance.auto=false", "-c", "core.fsmonitor=false")

READ, ABSENT, UNSETTLED = "read", "absent", "unsettled"


class Refused(Exception):
    """The question cannot be answered — the reason goes to stderr, exit 1."""


def main_branch() -> str:
    """The remote's main branch, asked at the time of use: `main_branch` in tools/deployment/deployment.yaml, through
    that tool's reader — DEPLOYMENT_MAIN_BRANCH overrides it, and without either it is `main`."""
    try:
        return deployment.main_branch()
    except deployment.DeploymentError as exc:
        raise Refused(f"the main branch cannot be read: {exc}") from None


@dataclass
class Source:
    label: str
    status: str = ABSENT
    why: str = ""
    commit: str | None = None
    highest: int | None = None
    numbers: set = field(default_factory=set)
    drawn: set = field(default_factory=set)              # the drawn ids it holds, `<prefix>-D<NNNN>`
    register: bool = True                                # a copy of the register, not the decision files
    empty: str = "no row of this series"                 # what a source read without a number of the series says


def git_env() -> dict:
    """No variable that points git at another repository or index, or brings configuration in; lazy fetching off and
    no transport protocol allowed, so a missing object is an error, never a download."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="x-no-network", GIT_TERMINAL_PROMPT="0",
               GIT_OPTIONAL_LOCKS="0", LC_ALL="C", LANGUAGE="C")
    return env


def git(root: Path, *args: str) -> tuple[int, bytes, str]:
    try:
        r = subprocess.run(["git", *GIT_OPTIONS, *args], cwd=str(root), env=git_env(), capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT, **NO_WINDOW)
    except subprocess.TimeoutExpired:
        return -1, b"", f"git {args[0]} took longer than {GIT_TIMEOUT} s"
    except OSError as exc:
        return -1, b"", f"git cannot be started ({exc})"
    return r.returncode, r.stdout, r.stderr.decode("utf-8", "replace").strip()


def last_line(text: str, limit: int = 160) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    line = lines[-1] if lines else "no message"
    return line if len(line) <= limit else line[: limit - 1] + "…"


# --- the declaration -----------------------------------------------------------------------------------------------

def counter_for(series: str, declaration: Path) -> dict:
    if series not in SERIES:
        raise Refused(f"the series `{series[:64]}` is not served — one of: {', '.join(SERIES)}")
    try:
        cfg = counters.load_config(str(declaration))
    except SystemExit as exc:                            # counters.load_config names a counter without a field
        raise Refused(f"the declaration {declaration.name} cannot be read: {exc}") from None
    except Exception as exc:                             # noqa: BLE001 — a file that is not YAML, or a bad pattern
        raise Refused(f"the declaration {declaration.name} cannot be read: {type(exc).__name__}: {exc}") from None
    found = [c for c in cfg["counters"] if c.get("name") == series]
    if not found:
        raise Refused(f"the declaration of numbered registers names no counter `{series}` — which register holds "
                      "this series is unsettled; the declaration settles it")
    counter = found[0]
    rel = str(counter["registry"])
    pure = PurePosixPath(rel)
    if not rel or "\\" in rel or pure.is_absolute() or ".." in pure.parts or ":" in pure.parts[0]:
        raise Refused(f"the declaration names the register `{rel[:120]}` — not a path inside the repository")
    return counter


def prefix_of(counter: dict) -> str:
    """How a number of the series is written before its digits — `D`, `R`."""
    return counters.fmt(counter, "")


def counter_for_prefix(prefix: str, declaration: Path) -> dict:
    """The served series whose numbers are written with `prefix` — the decisions tool names a series this way."""
    for series in SERIES:
        counter = counter_for(series, declaration)
        if prefix_of(counter) == prefix:
            return counter
    raise Refused(f"no served series is written with the prefix `{prefix[:16]}`")


# --- the sources ---------------------------------------------------------------------------------------------------

def numbers_in(text: str, counter: dict) -> set:
    return set(counters.entries(text, counter))


def drawn_in(text: str, counter: dict) -> set:
    """The drawn ids of the register's rows — what the declaration's `drawn_entry` reads; none without it."""
    return set(counters.drawn_entries(text, counter))


# The entity prefix of a drawn id — a copy of task_header.ENTITY_PREFIX_SHAPE (tools/tasks/task_header.py).
ENTITY_PREFIX = r"[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*"


def id_lines(counter: dict) -> tuple[re.Pattern, re.Pattern]:
    """(a decision file's `id:` line of the series, `id: D<n>`; one of a drawn id, `id: <prefix>-D<NNNN>`)."""
    letter = re.escape(prefix_of(counter))
    return (re.compile(rf"^id:\s*[\"']?{letter}(\d+)[\"']?\s*$", re.M),
            re.compile(rf"^id:\s*[\"']?({ENTITY_PREFIX}-{letter}\d{{4}})[\"']?\s*$", re.M))


def header_of(text: str) -> str:
    """The front matter of a Markdown file — between the first line `---` and the next; none, nothing."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "---":
            return "\n".join(lines[1:i])
    return ""


def in_files(root: Path, folder: str, counter: dict) -> Source:
    src = Source(f"decision files in {folder}", register=False, empty="no decision file of this series")
    path = root / folder
    if not path.exists() and not path.is_symlink():
        src.status, src.empty = READ, "no decisions folder"
        return src
    top = root.resolve()
    real = path.resolve()
    try:
        real.relative_to(top)
    except ValueError:
        src.status, src.why = UNSETTLED, "the decisions folder leads outside the repository"
        return src
    if not real.is_dir():
        src.status, src.why = UNSETTLED, "the decisions folder is not a folder"
        return src
    files = sorted(p for p in real.iterdir() if p.suffix == ".md")
    if len(files) > MAX_FILES:
        src.status, src.why = UNSETTLED, f"the decisions folder holds more than {MAX_FILES} files and was not read"
        return src
    id_line, drawn_line = id_lines(counter)
    numbers, drawn = set(), set()
    for p in files:
        target = p.resolve()
        try:
            target.relative_to(top)
        except ValueError:
            src.status, src.why = UNSETTLED, f"the decision file {p.name[:80]} leads outside the repository"
            return src
        if not target.is_file():
            continue
        with open(target, "rb") as fh:
            head = fh.read(HEADER_BYTES).decode("utf-8", "replace")
        numbers |= {int(n) for n in id_line.findall(header_of(head))}
        drawn |= set(drawn_line.findall(header_of(head)))
    src.status, src.numbers, src.drawn = READ, numbers, drawn
    return src


def in_every_folder(root: Path, counter: dict) -> Source:
    """The decision files of every folder `decisions/` in the working tree — tracked or new and not ignored, as git
    lists them; a file whose name starts with `_` (the series register, an index) is no decision file."""
    src = Source("decision files in every decisions/ folder", register=False, empty="no decision file of this series")
    code, out, err = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if code != 0:
        src.status, src.why = UNSETTLED, f"git could not list the working tree — {last_line(err)}"
        return src
    paths = sorted({p for p in out.decode("utf-8", "surrogateescape").split("\0")
                    if p.endswith(".md") and PurePosixPath(p).parent.name == "decisions"
                    and not PurePosixPath(p).name.startswith("_")})
    if len(paths) > MAX_FILES:
        src.status, src.why = UNSETTLED, f"the decisions folders hold more than {MAX_FILES} files and were not read"
        return src
    top = root.resolve()
    id_line, drawn_line = id_lines(counter)
    numbers, drawn = set(), set()
    for rel in paths:
        target = (root / rel).resolve()
        try:
            target.relative_to(top)
        except ValueError:
            src.status, src.why = UNSETTLED, f"the decision file {rel[:120]} leads outside the repository"
            return src
        if not target.is_file():
            continue
        with open(target, "rb") as fh:
            head = fh.read(HEADER_BYTES).decode("utf-8", "replace")
        numbers |= {int(n) for n in id_line.findall(header_of(head))}
        drawn |= set(drawn_line.findall(header_of(head)))
    src.status, src.numbers, src.drawn = READ, numbers, drawn
    return src


def in_worktree(root: Path, rel: str, counter: dict, limit: int) -> Source:
    src = Source("working tree")
    path = root / rel
    if not path.exists() and not path.is_symlink():
        src.why = "the register is not in the working tree"
        return src
    real = path.resolve()
    try:
        real.relative_to(root.resolve())
    except ValueError:
        src.status, src.why = UNSETTLED, "the register's path leads outside the repository"
        return src
    if not real.is_file():
        src.status, src.why = UNSETTLED, "the register's path is not a file"
        return src
    size = real.stat().st_size
    if size > limit:
        src.status, src.why = UNSETTLED, f"the register is larger than {limit} bytes ({size}) and was not read"
        return src
    text = real.read_bytes().decode("utf-8", "replace")
    src.status, src.numbers, src.drawn = READ, numbers_in(text, counter), drawn_in(text, counter)
    return src


def at_ref(root: Path, label: str, ref: str, rel: str, counter: dict, limit: int, cache: dict) -> Source:
    src = Source(label)
    code, out, err = git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    sha = out.decode("ascii", "replace").strip()
    if code != 0 or not sha:
        if code not in (0, 1):
            src.status, src.why = UNSETTLED, f"git cannot read the ref: {last_line(err)}"
        else:
            src.why = f"no ref {ref} in this clone"
        return src
    src.commit = sha
    code, out, err = git(root, "ls-tree", "-z", "--full-tree", sha, "--", rel)
    if code != 0:
        src.status, src.why = UNSETTLED, f"git cannot list the commit's tree: {last_line(err)}"
        return src
    record = out.split(b"\0")[0].decode("utf-8", "replace")
    if not record:
        src.why = "the register is not in this commit"
        return src
    meta, _, _ = record.partition("\t")
    parts = meta.split()
    if len(parts) != 3 or parts[1] != "blob":
        src.status, src.why = UNSETTLED, "the register's path is not a file in this commit"
        return src
    blob = parts[2]
    if blob not in cache:
        code, out, err = git(root, "cat-file", "-s", blob)
        if code != 0:
            cache[blob] = (UNSETTLED, "the register's copy at this commit is not on this computer, and this tool "
                                      "does not download it (in a partial clone the first git command that reads it "
                                      f"does): {last_line(err)}")
        elif int(out.strip() or b"0") > limit:
            cache[blob] = (UNSETTLED, f"the register is larger than {limit} bytes ({int(out.strip())}) "
                                      "and was not read")
        else:
            code, out, err = git(root, "cat-file", "blob", blob)
            text = out.decode("utf-8", "replace")
            cache[blob] = ((READ, (numbers_in(text, counter), drawn_in(text, counter))) if code == 0 else
                           (UNSETTLED, f"git cannot read the register's copy at this commit: {last_line(err)}"))
    status, value = cache[blob]
    if status == READ:
        src.status, (src.numbers, src.drawn) = READ, value
    else:
        src.status, src.why = UNSETTLED, value
    return src


def sources(root: Path, counter: dict, limit: int = MAX_BYTES, folder: str | None = None) -> list[Source]:
    """The register's three copies and the decision files — of `folder` when the caller names one, of every folder
    `decisions/` in the working tree by default."""
    rel = str(counter["registry"])
    branch = main_branch()
    cache: dict = {}
    found = [in_worktree(root, rel, counter, limit),
             at_ref(root, "HEAD", "HEAD", rel, counter, limit, cache),
             at_ref(root, f"{REMOTE}/{branch}", f"refs/remotes/{REMOTE}/{branch}", rel, counter, limit, cache),
             in_files(root, folder, counter) if folder else in_every_folder(root, counter)]
    for src in found:
        src.highest = max(src.numbers) if src.numbers else None
    return found


def next_of(counter: dict, found: list[Source]) -> str | None:
    """The largest number the sources read hold, plus one — None while no copy of the register was read."""
    if not any(s.status == READ and s.register for s in found):
        return None
    top = max([s.highest for s in found if s.status == READ and s.highest is not None] or [0])
    return counters.fmt(counter, top + 1)


# --- the report ----------------------------------------------------------------------------------------------------

def report(counter: dict, found: list[Source], declaration: str) -> tuple[bool, str]:
    """(answered, text). Not answered: no copy of the register could be read."""
    number = next_of(counter, found)
    lines = []
    if number:
        lines.append(f"next: {number}")
    lines.append(f"series: {counter['name']} — rows of {counter['registry']}, as declared in {declaration}")
    for s in found:
        name = s.label + (f" {s.commit[:12]}" if s.commit else "")
        if s.label.startswith(f"{REMOTE}/") and s.commit:
            name += " (as last fetched; not fetched now)"
        if s.status == READ:
            seen = counters.fmt(counter, s.highest) if s.highest is not None else s.empty
            lines.append(f"{name}: {seen}")
        else:
            lines.append(f"{name}: {s.status} — {s.why}")
    missing = [s.label for s in found if s.status != READ]
    if number and missing:
        lines.append(f"warning: the number counts only the sources read; {', '.join(missing)} may hold a higher one")
    if not number:
        lines.append("the register could be read in none of its copies, so no number is given")
    return bool(number), "\n".join(lines)


def number_for(root: Path, registry: str, prefix: str, folder: str | None = None) -> tuple[str | None, str]:
    """For tools/decisions/decisions.py `new`: the next number of the series written with `prefix`, counted in the
    register the caller names (`registry`, from `root`) and in its decisions folder (`folder`, default every folder
    `decisions/` of the working tree). The
    row pattern still comes from the declaration, so both tools read a row the same way. → (number or None, report)."""
    declaration = Path(common.DEFAULT_CONFIG)
    counter = dict(counter_for_prefix(prefix, declaration), registry=registry)
    found = sources(root, counter, folder=folder)
    _, text = report(counter, found, declaration.name)
    return next_of(counter, found), text


# --- a drawn id: `<entity prefix>-D<NNNN>` -----------------------------------------------------------------

SEQUENTIAL, ENTITY_RANDOM = "sequential", "entity-random"


def _id_alloc():
    """tools/tasks/id_alloc.py — the one answer to an entity's prefix and the range of a draw, shared with tasks."""
    if str(TASKS) not in sys.path:
        sys.path.insert(0, str(TASKS))
    import id_alloc  # noqa: PLC0415 — only a drawn id needs it
    return id_alloc


def _yaml(path: Path) -> dict:
    import yaml  # noqa: PLC0415 — the vendored reader is on the path
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise Refused(f"{path.name} cannot be read: {type(exc).__name__}") from None
    return data if isinstance(data, dict) else {}


def scheme_of(root: Path) -> str:
    """The decisions settings' `id_scheme` — `sequential` when absent; another value is refused, never read as one."""
    value = _yaml(root / DECISIONS_SETTINGS).get("id_scheme")
    if value in (None, ""):
        return SEQUENTIAL
    if value not in (SEQUENTIAL, ENTITY_RANDOM):
        raise Refused(f"`id_scheme: {value}` in {DECISIONS_SETTINGS.as_posix()} is not one of {SEQUENTIAL}, {ENTITY_RANDOM}")
    return str(value)


def entity_prefix_of(root: Path, entity: str, contract: str | None = None) -> str:
    """The prefix a decision born in `entity` (a folder from the root) carries — id_alloc's answer over the task
    contract (`contract` from the root, else the one the decisions settings name, else tools/tasks/schema.yaml)."""
    alloc = _id_alloc()
    rel = contract or _yaml(root / DECISIONS_SETTINGS).get("schema") or TASK_CONTRACT.as_posix()
    terms = _yaml(root / str(rel))
    if not terms:
        raise Refused(f"the task contract {rel} cannot be read — it says where the entities are and their prefixes")
    pure = PurePosixPath(entity.strip().rstrip("/"))
    if not entity.strip() or pure.is_absolute() or ".." in pure.parts:
        raise Refused(f"--entity `{entity[:120]}` is not a folder of the repository, from its root")
    try:
        return alloc.entity_prefix(root, terms, root / pure.as_posix())
    except alloc.IdError as exc:
        raise Refused(str(exc)) from None


def draw(prefix: str, letter: str, taken, rng: random.Random | None = None) -> str:
    """`<prefix>-<letter><NNNN>` that `taken` does not hold, NNNN from id_alloc's range; Refused after its attempts."""
    alloc = _id_alloc()
    rng = rng or alloc.RNG
    for _ in range(alloc.DRAW_ATTEMPTS):
        candidate = f"{prefix}-{letter}{rng.randint(alloc.LOW, alloc.HIGH)}"
        if candidate not in taken:
            return candidate
    held = sum(1 for t in taken if str(t).startswith(f"{prefix}-{letter}"))
    raise Refused(f"no free id under `{prefix}-{letter}` after {alloc.DRAW_ATTEMPTS} draws ({held} of "
                  f"{alloc.HIGH - alloc.LOW + 1} taken) — the prefix is nearly full; give the entity's decisions a second "
                  "prefix by a decision")


def drawn_sources(root: Path, counter: dict, limit: int = MAX_BYTES) -> list[Source]:
    """The register's three copies and the decision files of every folder `decisions/` — a prefix is shared by a
    department and its projects, so a draw is checked against the whole working tree, never one folder."""
    if counter.get("drawn_entry_rx") is None:
        raise Refused(f"the declaration gives the counter `{counter['name']}` no `drawn_entry` — the rows of drawn ids "
                      "cannot be read, so no id can be checked as free")
    rel = str(counter["registry"])
    branch = main_branch()
    cache: dict = {}
    return [in_worktree(root, rel, counter, limit),
            at_ref(root, "HEAD", "HEAD", rel, counter, limit, cache),
            at_ref(root, f"{REMOTE}/{branch}", f"refs/remotes/{REMOTE}/{branch}", rel, counter, limit, cache),
            in_every_folder(root, counter)]


def drawn_report(counter: dict, found: list[Source], declaration: str, drawn: str | None, prefix: str,
                 entity: str) -> str:
    stem = f"{prefix}-{prefix_of(counter)}"
    lines = [f"next: {drawn}"] if drawn else []
    lines.append(f"series: {counter['name']} — drawn under `{stem}` (the entity `{entity}`), checked against the rows "
                 f"of {counter['registry']}, as declared in {declaration}, and every decision file")
    for s in found:
        name = s.label + (f" {s.commit[:12]}" if s.commit else "")
        if s.label.startswith(f"{REMOTE}/") and s.commit:
            name += " (as last fetched; not fetched now)"
        if s.status == READ:
            held = sum(1 for x in s.drawn if x.startswith(stem))
            lines.append(f"{name}: {held} id(s) under {stem}")
        else:
            lines.append(f"{name}: {s.status} — {s.why}")
    missing = [s.label for s in found if s.status not in (READ, ABSENT)]
    if drawn and missing:
        lines.append(f"warning: the draw was checked only against the sources read; {', '.join(missing)} may hold it")
    return "\n".join(lines)


def draw_for(root: Path, registry: str, letter: str, entity: str, contract: str | None = None, taken=(),
             rng: random.Random | None = None) -> tuple[str, str]:
    """For tools/decisions/decisions.py `new` under `id_scheme: entity-random`: a drawn id `<entity prefix>-<letter>NNNN`
    for a decision born in `entity` (a folder from `root`), free in the register the caller names (`registry`, its
    three copies), in every decision file of the working tree and in `taken` (the caller's own reading). → (the id,
    the report). Refused when the entity has no prefix or no id is free."""
    declaration = Path(common.DEFAULT_CONFIG)
    counter = dict(counter_for_prefix(letter, declaration), registry=registry)
    prefix = entity_prefix_of(root, entity, contract)
    found = drawn_sources(root, counter)
    held = set(taken)
    for s in found:
        held |= s.drawn
    drawn = draw(prefix, letter, held, rng)
    return drawn, drawn_report(counter, found, declaration.name, drawn, prefix, entity)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(
        allow_abbrev=False,
        description="The next free number of the decision register — the largest over the register in the working "
                    "tree, HEAD and the last fetched origin/<main branch> (main_branch in tools/deployment/deployment.yaml) "
                    "and the decision files of every decisions/ folder, plus one. Reads "
                    "local refs only; fetches and writes nothing.")
    parser.add_argument("--series", default=SERIES[0], help=f"one of: {', '.join(SERIES)} (default {SERIES[0]})")
    parser.add_argument("--entity", metavar="FOLDER",
                        help="under `id_scheme: entity-random` (tools/decisions/config.yaml): the entity whose decisions/ "
                             "the decision goes to, from the root (`company`, a department, a project, `registry`) — a "
                             "drawn id `<entity prefix>-D<NNNN>` instead of the next number")
    args = parser.parse_args(argv)
    declaration = Path(common.DEFAULT_CONFIG)
    try:
        counter = counter_for(args.series.strip(), declaration)
    except Refused as exc:
        print(f"decision_number: {exc}", file=sys.stderr)
        return 1
    try:
        shown = declaration.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        shown = str(declaration)
    try:
        current = scheme_of(ROOT)
        if args.entity is not None or (current == ENTITY_RANDOM and counter["name"] == SERIES[0]):
            if current != ENTITY_RANDOM:
                raise Refused(f"`id_scheme: {current}` in {DECISIONS_SETTINGS.as_posix()} — a new decision takes the next "
                              "number of the series; --entity draws an id only under `id_scheme: entity-random`")
            if counter["name"] != SERIES[0]:
                raise Refused(f"only the series `{SERIES[0]}` is drawn under an entity's prefix; `{counter['name']}` "
                              "takes no drawn ids")
            if args.entity is None:
                raise Refused(f"`id_scheme: entity-random` in {DECISIONS_SETTINGS.as_posix()} — a new decision's id is "
                              "drawn under its entity's prefix, not the next number: name the entity with --entity "
                              "(`company`, a department, a project, `registry`), or let `decisions.py new` draw it")
            prefix = entity_prefix_of(ROOT, args.entity)
            found = drawn_sources(ROOT, counter)
            drawn = draw(prefix, prefix_of(counter), set().union(*(s.drawn for s in found)))
            print(drawn_report(counter, found, shown, drawn, prefix, args.entity.strip().rstrip("/")))
            return 0
        found = sources(ROOT, counter)
    except Refused as exc:
        print(f"decision_number: {exc}", file=sys.stderr)
        return 1
    answered, text = report(counter, found, shown)
    if not answered:
        print(f"decision_number: {text}", file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
