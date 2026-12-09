#!/usr/bin/env python3
"""Close what a commit closed — without anybody running a command.

A session is rarely closed by a ritual: people remember it at the end of a chat, and mostly
they do not. What the ritual did by hand that a script can do, this tool does at the moment
that happens in every working session — the commit.

After a commit, for every entity the commit touched, it:

  1. writes the successor of each recurring task closed there (successor.py decides — never
     before the previous occurrence is done, one after a late closing); where the task
     contract names successors plainly (`successor: {name: plain}`), only after step 6, in a
     commit of its own (`commit_successors`);
  2. moves every task with `status: done` and a `closed` date into `tasks/_archive/` — as
     `<name>-<id>.md` when the archive holds its name already, said in the report, and left
     in place, alone, when it holds that one too (`archive_target`);
  3. repoints the links the move broke (relink.py — only what the file system proves) —
     outside the entity only after the entity's commit, right before their own commits,
     so a file another session starts writing meanwhile is left to it;
  4. adds a closed (🟢) row to the entity's board for each task closed recently, unless the
     board already names the task — a row the agent wrote wins;
  5. ages the oldest closed rows out of the board into `status_archive.md` once the board
     holds more than the threshold the linter warns at;
  6. commits exactly the paths it wrote, in a commit of its own, one per entity, with a
     message naming the effect. The commit runs the repository's pre-commit hook, so the
     generated index and the boards' AUTO sections follow the move in the same commit.

With `scope_source: table` in its settings an entity's scope — and the scope of a file
outside entities whose links the pass repoints — comes from the repository's table of commit
scopes (tools/commit-scope/commit_scope.py) instead of the folder name and `path_scopes`; a
path the table cannot give a scope keeps the old way, and the report says so once.

It never touches a file with uncommitted changes — another session may be writing it — so
a task whose file, or an entity whose board, is not clean is left for the next commit that
touches the entity, and said so. The one exception is a board that differs from HEAD only
between its AUTO markers, with nothing staged: every session that regenerates the registry
rewrites that region on disk from its own state, so a clean board would rarely come, and the
region is generated text, not work in progress. Such a board counts as clean, and the pass
builds what it writes from HEAD's text of it, which keeps the other sessions' generated state
out of its commit. It judges nothing: whether an archived task carries
knowledge worth carrying into the knowledge layer is a judgement, so the tool prints the
question for the agent that made the commit, and `knowledge-task` opens the task when the
answer is yes. It never pushes.

Commands:
    close.py commit [--dry-run]               the post-commit pass: entities HEAD touched
    close.py entity <path>... [--dry-run]     the same pass for named entities (leftovers)
    close.py pending [--json]                 what waits to be closed;
                                              also a recurring series closed lately with
                                              no live occurrence (`broken_series`)
    close.py knowledge-task --source ID... --why TEXT
                                              open the task of carrying an archived task's
                                              knowledge into the knowledge layer
Common options: --root, --schema (the task contract), --config (this tool's settings).

A pass that cannot finish an entity — its commit refused, a git call refused, another
session's index lock held past the wait — puts back every path it touched, on disk and in the
index, except the text somebody else wrote into a path meanwhile, and then compares each of
them with HEAD. `commit` and `entity` exit 1 when an entity was not closed and everything was
put back, and 3 when something is left: the report names the paths and the command that
repairs them.

The pass stands down — exit 0, nothing written — when CLOSE_PASS_ACTIVE is set (it is the
pass's own commit), when CLOSE_PASS_OFF is set or `enabled: false`, while a rebase, merge,
cherry-pick or revert is in progress, on a merge commit, and on a detached HEAD.
"""

from __future__ import annotations

import argparse
import functools
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import board_rows  # noqa: E402 — the one reading of a closed row under the contract's `status_columns`
import regen  # noqa: E402
import relink  # noqa: E402
import successor  # noqa: E402
import task_header  # noqa: E402

DEFAULT_CONFIG = HERE / "close.yaml"
TEXT_LENGTH = HERE.parent / "context-lint" / "text_length.py"
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}

AUTO_OPEN = re.compile(r"<!--\s*AUTO[\w-]*:START\s*-->")
AUTO_CLOSE = re.compile(r"<!--\s*AUTO[\w-]*:END\s*-->")
AUTO_SPAN = re.compile(AUTO_OPEN.pattern + r".*?" + AUTO_CLOSE.pattern, re.DOTALL)
DIVIDER = re.compile(r"^\|(\s*:?-{2,}:?\s*\|)+\s*$")
ISO_IN_TEXT = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DM_IN_TEXT = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{2})(?![\d.]|\.\d)")
MONTH_HEADING = re.compile(r"^##\s+(\d{4})-(\d{2})\s*$")
LAST_UPDATED = re.compile(r"(Last updated\W{0,6}\s*)(\d{4}-\d{2}-\d{2})", re.IGNORECASE)
FRONT_UPDATED = re.compile(r"^(updated:\s*)(\d{4}-\d{2}-\d{2})", re.MULTILINE)
LINK_TARGET = re.compile(r"\]\(([^)\s]+)\)")
GREEN = "🟢"
COMMIT_SCOPE = HERE.parent / "commit-scope" / "commit_scope.py"

# Labels added after the settings file became a deployment's own (`close.yaml` is kept at an
# update of the tools): a deployment whose file lacks one gets this text, so a new message
# never stops the pass with a KeyError.
DEFAULT_LABELS = {
    "successor_commit_message": "docs({scope}): next occurrence opened ({ids}) after archiving the previous one ({sha})",
    "report_successor_commit": "  {scope}: next occurrence opened ({ids}) → commit {sha}",
    "report_successor_held": "  {scope}: ERROR — the next occurrence held back: these files still link to the closed task's name and would lead to the new one — repoint them first ({files}), then open it: {command}",
    "report_successor_failed": "  {scope}: ERROR — the next occurrence was not opened after the archive commit {sha}: {reason}; nothing of it is left; open it by hand: {command}",
    "report_scope_table": "  {entity}: the table of commit scopes gives it no scope ({reason}) — the folder name `{scope}` is used; add its row",
    "pending_series": "- {name}: a recurring series closed with no live occurrence: {ids} — open the next one: {command}",
}

EXIT_NOT_CLOSED = 1     # an entity not closed, everything it touched put back
EXIT_CONTRACT = 2       # the task contract cannot be used (a field validator failed); the pass stopped
EXIT_LEFT = 3           # an entity not closed, and something it touched still differs from HEAD


# --- settings ------------------------------------------------------------------------

@dataclass
class Ctx:
    root: Path
    config: dict
    labels: dict
    today: date
    schema_path: Path | None
    rows_kept: int
    out: list[str] = field(default_factory=list)
    noted: set = field(default_factory=set)     # paths whose scope fallback was reported

    def label(self, key: str, **values) -> str:
        text = self.labels[key] if key in self.labels else DEFAULT_LABELS[key]
        return str(text).format(**values)


@functools.lru_cache(maxsize=1)
def length_standard():
    """(module, settings) of the length standard of the texts the system writes,
    or (None, None) where there is none. A title the pass composes is fitted to the
    standard whatever its variant: a short title is never wrong, and the full text goes to the
    body of the commit, not away."""
    try:
        spec = importlib.util.spec_from_file_location("close_text_length", TEXT_LENGTH)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module, module.read_settings(str(TEXT_LENGTH.with_name("text_length.yaml")))
    except Exception:   # noqa: BLE001 — no standard here is no reason to stop the pass
        return None, None


# The note the pass writes for the owner of each successor it opens, unless the settings' labels
# `successor_owner_note` / `successor_owner_note_due` word it otherwise.
SUCCESSOR_NOTE = ("{id}: Cel: {title}. Zmiana: poprzednie wystąpienie tego powtarzalnego zadania zamknięto, "
                  "więc powstało następne{due}. Od Ciebie: nic teraz, zajmij się nim, gdy przyjdzie pora.")
SUCCESSOR_NOTE_DUE = ", z terminem {due}"


@functools.lru_cache(maxsize=1)
def owner_note_rules():
    """(module, longest text) of the note for a task's owner that a commit hook asks of a commit changing
    somebody else's task — (None, 300): no hook in this repository asks for one, so the pass writes no note."""
    return None, 300


def successor_owner_notes(ctx: "Ctx", successors: list[tuple[str, str]]) -> list[str]:
    """One `Owner-note` line per successor the pass opened (its id and text), worded by
    SUCCESSOR_NOTE or the label that replaces it; none where the commit hook's tool is not here.
    Written for every successor, the pass's own person's too: the hook takes a note for any task
    the commit changes, and the channel delivers it only to an owner other than the author. The
    title loses its code marks and its bare ids go into parentheses, the two things the hook
    refuses in a note; a title too long for the limit is cut."""
    module, limit = owner_note_rules()
    if module is None:
        return []
    template = ctx.labels.get("successor_owner_note") or SUCCESSOR_NOTE
    due_template = ctx.labels.get("successor_owner_note_due") or SUCCESSOR_NOTE_DUE
    lines: list[str] = []
    for task_id, text in successors:
        data = task_header.read(text)
        data = data if isinstance(data, dict) else {}
        title = str(data.get("title") or task_id).replace("`", "").strip().rstrip(".")
        due = task_header.as_date(data.get("due"))
        due_text = due_template.format(due=f"{due.day}.{due.month:02d}.{due.year}") if due else ""

        def value_for(words: str) -> str:
            return module.parenthesised(template.format(id=task_id, title=words, due=due_text))

        value = value_for(title)
        over = len(value.partition(":")[2].strip()) - limit
        if over > 0:
            value = value_for(title[: max(len(title) - over - 1, 12)].rstrip() + "…")
        lines.append(f"{module.KEY}: {value}")
    return lines


def commit_message(ctx: "Ctx", key: str, **values) -> list[str]:
    """The `-m` arguments of a commit worded by the label `key`: a title that fits the standard,
    then — when it had to be cut — the whole text as the first paragraph of the body."""
    message = ctx.label(key, **values)
    module, settings = length_standard()
    if module is None or len(message) <= settings.limit(module.COMMIT_TITLE):
        return [message]
    return [module.fit(message, settings.limit(module.COMMIT_TITLE), parts=(ctx.label("summary_join"),)), message]


def load_config(path: Path | None) -> dict:
    base = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8")) or {}
    if path and Path(path).resolve() != DEFAULT_CONFIG.resolve():
        own = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        labels = dict(base.get("labels") or {})
        labels.update(own.get("labels") or {})
        base.update(own)
        base["labels"] = labels
    return base


def rows_kept(root: Path, config: dict) -> int:
    """The linter's threshold, read from the linter's config — one home for the number."""
    rel = config.get("lint_config")
    if rel and (root / rel).is_file():
        lint = yaml.safe_load((root / rel).read_text(encoding="utf-8")) or {}
        value = (lint.get("thresholds") or {}).get("status_closed_rows_kept")
        if isinstance(value, int) and value > 0:
            return value
    return int(config.get("rows_kept_default", 15))


def make_ctx(args) -> Ctx:
    root = Path(args.root).resolve() if args.root else Path(git_out(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    config_path = Path(args.config) if args.config else None
    if config_path and not config_path.is_absolute():
        config_path = root / config_path
    schema_path = Path(args.schema) if args.schema else None
    if schema_path and not schema_path.is_absolute():
        schema_path = root / schema_path
    config = load_config(config_path)
    regen.configure(root, schema_path)
    today = date.fromisoformat(args.today) if getattr(args, "today", None) else date.today()
    return Ctx(root=root, config=config, labels=dict(config.get("labels") or {}), today=today,
               schema_path=schema_path, rows_kept=rows_kept(root, config))


# --- git ---------------------------------------------------------------------------------

def git_env(extra: dict | None = None) -> dict:
    """The environment for git calls. A hook may inherit GIT_INDEX_FILE pointing at the
    temporary index of the commit that ran it; every call here means the real one."""
    env = {k: v for k, v in os.environ.items() if k != "GIT_INDEX_FILE"}
    env.update(extra or {})
    return env


def git(root: Path, *args, extra_env: dict | None = None, check: bool = True,
        stdin: str | None = None) -> subprocess.CompletedProcess:
    done = subprocess.run(["git", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args],
                          cwd=root, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", input=stdin, env=git_env(extra_env), **NO_WINDOW)
    if check and done.returncode != 0:
        raise GitError(" ".join(args[:2]), (done.stderr or done.stdout).strip())
    return done


def git_out(root: Path, *args) -> str:
    return git(root, *args).stdout


class GitError(Exception):
    def __init__(self, what: str, detail: str):
        super().__init__(f"git {what}: {detail.splitlines()[-1] if detail else 'failed'}")


def in_progress(root: Path) -> str | None:
    """The name of a git operation in progress, or None."""
    for name in ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD",
                 "REVERT_HEAD", "sequencer"):
        path = git(root, "rev-parse", "--git-path", name).stdout.strip()
        if not path:
            continue
        full = Path(path) if os.path.isabs(path) else root / path
        if full.exists():
            return name
    return None


def wait_for_index(ctx: Ctx, deadline: float | None = None) -> None:
    """Wait, a bounded time, while somebody else holds the index lock. Several sessions commit
    in one working tree, and a commit holds the lock for as long as its pre-commit hook runs:
    a pass starting meanwhile fails on its first `git mv`, and putting back what it staged
    fails the same way. The bound is `index_lock_wait_seconds` from now, or the deadline
    given. Past it the next git call fails and says why. Never raises: putting back calls it
    while another error is on its way out."""
    done = git(ctx.root, "rev-parse", "--git-path", "index.lock", check=False)
    path = done.stdout.strip()
    if done.returncode != 0 or not path:
        return
    lock = Path(path) if os.path.isabs(path) else ctx.root / path
    if deadline is None:
        deadline = time.monotonic() + float(ctx.config.get("index_lock_wait_seconds") or 0)
    while lock.exists() and time.monotonic() < deadline:
        time.sleep(0.2)


def git_when_free(ctx: Ctx, deadline: float, *args) -> subprocess.CompletedProcess:
    """A git call that takes the index lock, made while putting back: it waits while another
    session holds the lock, and is made again while the refusal is that lock and the
    deadline has not passed. Never raises — the caller compares the result with HEAD."""
    while True:
        wait_for_index(ctx, deadline)
        done = git(ctx.root, *args, check=False)
        if (done.returncode == 0 or "index.lock" not in (done.stderr or "")
                or time.monotonic() >= deadline):
            return done
        time.sleep(0.2)


def unclean(root: Path, rels: list[str]) -> set[str]:
    """Of these paths, the ones whose working tree or index differ from HEAD, or that are
    not in HEAD at all."""
    if not rels:
        return set()
    out = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", *rels).stdout
    found, tokens, i = set(), [t for t in out.split("\0") if t], 0
    while i < len(tokens):
        entry = tokens[i]
        found.add(entry[3:])
        if entry[:1] in ("R", "C"):
            i += 1
            found.add(tokens[i])
        i += 1
    return found


def without_generated(text: str) -> str | None:
    """The text with what stands between its AUTO:START and AUTO:END markers (the ones regen.py
    writes) cut out, or None unless it holds exactly one well-formed pair of them."""
    start, end = regen.AUTO_START, regen.AUTO_END
    if text.count(start) != 1 or text.count(end) != 1:
        return None
    inner_from, inner_to = text.index(start) + len(start), text.index(end)
    return text[:inner_from] + text[inner_to:] if inner_from <= inner_to else None


def generated_base(root: Path, path: str) -> str | None:
    """HEAD's text of `path` when the file differs from it only between its AUTO markers, else
    None: a generated region is nobody's work in progress — any session that regenerates the
    registry rewrites it on disk from the disk state, other sessions' uncommitted tasks
    included, and the pre-commit hook recomputes it from what a commit holds anyway. Returns
    the text compared, so the caller builds on exactly what was judged. Nothing staged for
    the path, the path in HEAD and on disk, and exactly one marker pair in each text — any
    doubt is None."""
    if git(root, "diff", "--cached", "--quiet", "HEAD", "--", path, check=False).returncode != 0:
        return None
    shown = git(root, "show", f"HEAD:{path}", check=False)
    if shown.returncode != 0:
        return None
    try:
        disk = (root / path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    head_rest = without_generated(shown.stdout)
    return shown.stdout if head_rest is not None and head_rest == without_generated(disk) else None


def generated_only(root: Path, path: str) -> bool:
    """Whether `path` differs from HEAD only between its AUTO markers (see `generated_base`)."""
    return generated_base(root, path) is not None


# --- entities ----------------------------------------------------------------------------

def rel(ctx: Ctx, path: Path) -> str:
    return path.resolve().relative_to(ctx.root).as_posix()


def entity_dirs(ctx: Ctx) -> list[Path]:
    out = list(regen.LAYOUT.folder_entities())
    example = regen.SCHEMA.get("template_example_entity")
    if example:
        out = [e for e in out if not rel(ctx, e).startswith(str(example).rstrip("/"))]
    return out


def touched_entities(ctx: Ctx, paths: list[str]) -> list[Path]:
    """The deepest entity holding each path, and the registry for its own task files.

    The registry counts as touched by a task file only: its generated index rides in every
    commit that changes a task anywhere, and would otherwise put the organisation-wide
    tasks in the scope of every such commit."""
    ents = sorted(((rel(ctx, e), e) for e in entity_dirs(ctx)), key=lambda x: -len(x[0]))
    registry = regen.REGISTRY_DIR
    registry_rel = rel(ctx, registry)
    found: dict[str, Path] = {}
    for p in paths:
        for erel, e in ents:
            if p.startswith(erel + "/"):
                found.setdefault(erel, e)
                break
        else:
            rest = p[len(registry_rel) + 1:] if p.startswith(registry_rel + "/") else None
            if rest is None:
                continue
            if rest.startswith(regen.ARCHIVE_DIR + "/"):
                rest = rest[len(regen.ARCHIVE_DIR) + 1:]
            if "/" not in rest and task_header.is_task_file(rest):
                found.setdefault(registry_rel, registry)
    return [found[k] for k in sorted(found)]


def tasks_dir_of(ctx: Ctx, entity: Path) -> Path:
    if entity.resolve() == regen.REGISTRY_DIR.resolve():
        return entity
    return entity / regen.SCHEMA["entity_dir_name"]


def scope_of(ctx: Ctx, entity: Path) -> str:
    """An entity's commit scope is its folder name, literally; the registry has its own. With
    `scope_source: table` the repository's table of commit scopes gives it (`table_scope`)."""
    if entity.resolve() == regen.REGISTRY_DIR.resolve():
        return str(ctx.config.get("registry_scope") or "tasks")
    if ctx.config.get("scope_source") == "table":
        return table_scope(ctx, rel(ctx, entity) + "/status.md", entity.name, rel(ctx, entity))
    return entity.name


@functools.lru_cache(maxsize=4)
def scope_rules(root: str):
    """(module, rules, None) — the table of commit scopes tools/commit-scope/commit_scope.py reads — or
    (None, None, reason) when it cannot be read. Read once per run."""
    try:
        spec = importlib.util.spec_from_file_location("close_commit_scope", COMMIT_SCOPE)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    except Exception as exc:   # noqa: BLE001 — a missing tool is a reason to say, not to stop
        return None, None, f"{COMMIT_SCOPE.name} cannot be loaded: {exc}"
    texts = {}
    for rel_path in (module.FOUNDATION_REL, module.RULES_REL):
        try:
            texts[rel_path] = (Path(root) / rel_path).read_text(encoding="utf-8")
        except OSError as exc:
            return None, None, f"cannot read {rel_path}: {exc.strerror or exc}"
    try:
        return module, module.parse_rules(texts[module.RULES_REL], texts[module.FOUNDATION_REL]), None
    except module.RulesError as exc:
        return None, None, str(exc)


def table_scope(ctx: Ctx, path: str, fallback: str, shown: str) -> str:
    """The scope the table of commit scopes gives `path`; `fallback`, said once in the report,
    when the table cannot be read or gives none (no row, two rows equally narrow)."""
    module, rules, reason = scope_rules(str(ctx.root))
    if rules is not None:
        found = module.resolve(rules, path)
        if found.row is not None:
            return found.row.scope
        reason = found.reason
    if shown not in ctx.noted:
        ctx.noted.add(shown)
        ctx.out.append(ctx.label("report_scope_table", entity=shown, scope=fallback, reason=reason))
    return fallback


def closed_tasks(ctx: Ctx, entity: Path) -> list[tuple[Path, dict]]:
    d = tasks_dir_of(ctx, entity)
    out = []
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.md")):
        if not task_header.is_task_file(f.name):
            continue
        data = task_header.read_file(f)
        if not isinstance(data, dict) or str(data.get("status") or "").strip() != "done":
            continue
        if task_header.as_date(data.get("closed")) is None:
            continue
        out.append((f, data))
    return out


# --- the board ---------------------------------------------------------------------------

@dataclass
class Table:
    header: int                     # line index of the header row
    rows: list[int]                 # line indexes of the body rows

    @property
    def body_start(self) -> int:
        return self.header + 2


def cells(line: str) -> list[str]:
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    parts, buf, i = [], "", 0
    while i < len(inner):
        ch = inner[i]
        if ch == "\\" and i + 1 < len(inner) and inner[i + 1] == "|":
            buf += "\\|"
            i += 2
            continue
        if ch == "|":
            parts.append(buf.strip())
            buf = ""
        else:
            buf += ch
        i += 1
    parts.append(buf.strip())
    return parts


def hand_tables(lines: list[str]) -> list[Table]:
    """Tables outside the generated sections, each a header, a divider and its rows."""
    tables, inside, i = [], False, 0
    while i < len(lines):
        line = lines[i]
        if AUTO_OPEN.search(line):
            inside = True
        elif AUTO_CLOSE.search(line):
            inside = False
        elif (not inside and line.lstrip().startswith("|") and i + 1 < len(lines)
              and DIVIDER.match(lines[i + 1].strip())):
            j = i + 2
            rows = []
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append(j)
                j += 1
            tables.append(Table(i, rows))
            i = j
            continue
        i += 1
    return tables


def status_columns() -> dict | None:
    """The contract's `status_columns` (D6), or None: with it a closed row is read by
    board_rows (`green_row`, `green_row_day`) and written into the cells it names."""
    return (regen.SCHEMA or {}).get("status_columns")


def is_green(line: str) -> bool:
    columns = status_columns()
    if columns:
        return board_rows.green_row(line, columns) is not None
    c = cells(line)
    return bool(c) and c[0].startswith(GREEN)


def closed_table(ctx: Ctx, lines: list[str]) -> Table | None:
    tables = hand_tables(lines)
    for t in tables:
        if any(is_green(lines[r]) for r in t.rows):
            return t
    state = {s.casefold() for s in ctx.config.get("state_headers") or []}
    at = (status_columns() or {}).get("state", 0)
    headed = [t for t in tables
              if at < len(cells(lines[t.header])) and cells(lines[t.header])[at].casefold() in state]
    return headed[-1] if headed else None


def green_count(lines: list[str]) -> int:
    return sum(1 for t in hand_tables(lines) for r in t.rows if is_green(lines[r]))


def mentions(lines: list[str], task_id: str, file_name: str | None) -> bool:
    """Whether a hand-written row already names the task — by its id or by a link to it. With
    `file_name` None by its id alone: under plain naming every occurrence of a series has one
    name, and a row of an earlier one links to it too."""
    id_word = re.compile(rf"(?<![\w-]){re.escape(task_id)}(?![\w-])")
    # A link to the file, or its path in backticks — the shape a `ref` column of some boards holds.
    forms = ([f"/{file_name})", f"({file_name})", f"/{file_name}`", f"`{file_name}`"]
             if file_name else [])
    for t in hand_tables(lines):
        for r in t.rows:
            if id_word.search(lines[r]) or any(f in lines[r] for f in forms):
                return True
    return False


def linked_closed(board_dir: Path, ref: str) -> date | None:
    """`closed` of the task a row refers to, the path taken from the board's folder — or None.
    A reference into `_archive/` whose file is not there yet is read where the task still lies
    (a row this pass adds links to where the task goes)."""
    if "://" in ref:
        return None
    path = board_dir / ref
    if not path.is_file() and "/_archive/" in f"/{ref}":
        path = board_dir / ref.replace("_archive/", "", 1)
    if not path.is_file():
        return None
    data = task_header.read_file(path)
    return task_header.as_date(data.get("closed")) if isinstance(data, dict) else None


def row_date(ctx: Ctx, line: str, board_dir: Path, header: list[str] | None = None) -> date | None:
    """The day a closed row speaks of. Under the contract's `status_columns` the one rule of
    board_rows (`green_row_day`): `closed` of the task it refers to, the date column, the state
    cell — never a date in the topic. Without the key as before: an ISO date in it, the `closed`
    of the archived task it links to, a day and month written in its text — in that order."""
    columns = status_columns()
    if columns:
        return board_rows.green_row_day(line, columns, header or [], ctx.config.get("date_columns") or [],
                                        lambda ref: linked_closed(board_dir, ref))
    m = ISO_IN_TEXT.search(line)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            pass
    for target in LINK_TARGET.findall(line):
        if "/_archive/" in target and target.endswith(".md"):
            data = task_header.read_file(board_dir / target)
            if isinstance(data, dict):
                d = task_header.as_date(data.get("closed"))
                if d:
                    return d
    m = DM_IN_TEXT.search(cells(line)[1] if len(cells(line)) > 1 else line)
    if m:
        day, month = int(m[1]), int(m[2])
        for year in (ctx.today.year, ctx.today.year - 1):
            try:
                d = date(year, month, day)
            except ValueError:
                return None
            if d <= ctx.today:
                return d
    return None


def new_row(ctx: Ctx, header: list[str], task: dict, link: str) -> str:
    """A closed row for the board: a headline and a link. A title that would take the row over
    the length standard is cut in the row — the whole one stays in the task it links to."""
    title = " ".join(str(task.get("title") or "").split())
    row = closed_row(ctx, header, task, link, title)
    module, settings = length_standard()
    if module is not None:
        limit = settings.limit(module.CLOSED_ROW)
        for _ in range(5):
            if len(row) <= limit or len(title) <= 20:
                break
            title = module.fit(title, max(20, len(title) - (len(row) - limit) - 1))
            row = closed_row(ctx, header, task, link, title)
    return row


def closed_row(ctx: Ctx, header: list[str], task: dict, link: str, title: str) -> str:
    closed = task_header.as_date(task.get("closed"))
    title = title.replace("|", "\\|")
    values = {"title": title, "id": str(task.get("id") or ""), "closed": closed.isoformat(),
              "closed_dm": closed.strftime("%d.%m")}
    headline = ctx.label("row_headline", **values)
    link_md = f"[{ctx.label('row_link_text')}]({link})"
    date_cols = {c.casefold() for c in ctx.config.get("date_columns") or []}
    link_cols = {c.casefold() for c in ctx.config.get("link_columns") or []}
    # The mark and the headline go into the cells the contract names (`status_columns`), or into
    # cells 0 and 1 as before; the rest of the row is filled by its header either way.
    columns = status_columns()
    state, topic = (columns["state"], columns["topic"]) if columns else (0, 1)
    if max(state, topic) >= len(header):
        state, topic = 0, 1
    has_link_col = any(h.casefold() in link_cols for i, h in enumerate(header) if i not in (state, topic))
    out = []
    for i, name in enumerate(header):
        key = name.casefold()
        if i == state:
            out.append(GREEN)
        elif i == topic:
            out.append(headline if has_link_col else f"{headline} · {link_md}")
        elif key in date_cols:
            out.append(closed.isoformat())
        elif key in link_cols:
            out.append(link_md)
        else:
            out.append(ctx.label("empty_cell"))
    if len(header) < 2:
        out.append(f"{headline} · {link_md}")
    return "| " + " | ".join(out) + " |"


def touch_updated(text: str, today: date) -> str:
    text = LAST_UPDATED.sub(lambda m: m[1] + today.isoformat(), text, count=1)
    return FRONT_UPDATED.sub(lambda m: m[1] + today.isoformat(), text, count=1)


def age_rows(ctx: Ctx, lines: list[str], board_dir: Path) -> tuple[list[str], list[tuple[str, date | None]], list[str]]:
    """Take the surplus closed rows off the board: (lines left, rows taken with their days,
    the closed table's header and divider). The oldest go — by their days when every
    closed row has one, otherwise the bottom rows, the board being written newest first."""
    surplus = green_count(lines) - ctx.rows_kept
    table = closed_table(ctx, lines)
    if surplus <= 0 or table is None:
        return lines, [], []
    greens = [r for r in table.rows if is_green(lines[r])]
    head = cells(lines[table.header])
    dated = {r: row_date(ctx, lines[r], board_dir, head) for r in greens}
    if all(dated.values()):
        order = sorted(greens, key=lambda r: (dated[r], -r))
    else:
        order = list(reversed(greens))
    taken = sorted(order[:surplus])
    moved = [(lines[r], dated[r]) for r in taken]
    header = [lines[table.header], lines[table.header + 1]]
    gone = set(taken)
    left = [l for i, l in enumerate(lines) if i not in gone]
    return left, moved, header


def archive_text(ctx: Ctx, existing: str | None, entity_name: str, header: list[str],
                 moved: list[tuple[str, date | None]]) -> str:
    """The status archive with the moved rows filed under their months, newest first —
    months in `## YYYY-MM` sections, rows newest first inside each."""
    if existing is None:
        existing = "\n".join([ctx.label("archive_title", entity=entity_name), "",
                              ctx.label("archive_intro"), "",
                              ctx.label("archive_updated", date=ctx.today.isoformat()), ""])
    lines = existing.split("\n")
    by_month: dict[tuple[int, int], list[tuple[str, date]]] = {}
    for row, d in moved:
        d = d or ctx.today
        by_month.setdefault((d.year, d.month), []).append((row, d))
    for month in sorted(by_month, reverse=True):
        rows = [r for r, _ in sorted(by_month[month], key=lambda x: x[1], reverse=True)]
        sections = [(i, (int(m[1]), int(m[2]))) for i, l in enumerate(lines)
                    for m in [MONTH_HEADING.match(l)] if m]
        here = next((i for i, mo in sections if mo == month), None)
        if here is None:
            block = [f"## {month[0]:04d}-{month[1]:02d}", "", *header, *rows, ""]
            before = next((i for i, mo in sections if mo < month), None)
            if before is None:
                while lines and lines[-1] == "":
                    lines.pop()
                lines += ["", *block]
            else:
                lines[before:before] = block
            continue
        end = next((i for i, _ in sections if i > here), len(lines))
        table = next((i for i in range(here + 1, end - 1)
                      if lines[i].lstrip().startswith("|") and DIVIDER.match(lines[i + 1].strip())),
                     None)
        if table is None:
            lines[here + 1:here + 1] = ["", *header, *rows]
        else:
            lines[table + 2:table + 2] = rows
    text = "\n".join(lines)
    if not text.endswith("\n"):
        text += "\n"
    return touch_updated(text, ctx.today)


# --- one entity ----------------------------------------------------------------------------

@dataclass
class Plan:
    entity: Path
    scope: str
    tasks: list[tuple[Path, dict]] = field(default_factory=list)
    recurring: list[Path] = field(default_factory=list)        # tasks carrying `repeat`
    successor_notes: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    board: Path | None = None
    board_text: str | None = None
    archive: Path | None = None
    archive_text: str | None = None
    rows_added: int = 0
    rows_aged: int = 0
    kept: list[str] = field(default_factory=list)   # left in place when the commit failed
    targets: dict[Path, Path] = field(default_factory=dict)   # task file → where it goes
    renamed: list[tuple[str, str]] = field(default_factory=list)   # (id, name in the archive)
    plain_ready: list[Path] = field(default_factory=list)   # recurring tasks checked for a plain successor
    unrepointed: set[str] = field(default_factory=set)      # files still linking to a recurring task's name

    def empty(self) -> bool:
        return not self.tasks and not self.rows_aged


def id_name(f: Path, data: dict) -> str | None:
    """The name a task takes in the archive when its own is taken there: `<stem>-<id>.md`,
    the id lowercased like the slug before it — None for a task with no id."""
    tid = re.sub(r"[^a-z0-9]+", "-", str(data.get("id") or "").lower()).strip("-")
    return f"{f.stem}-{tid}{f.suffix}" if tid else None


def archive_target(f: Path, data: dict, tracked: set[str], chosen: set[str]) -> Path | None:
    """Where a closed task goes: `_archive/<its name>` beside it — or, when the archive holds
    that name already, `_archive/<stem>-<id>.md` (`id_name`); None when both are taken.

    20.11: a task that comes back by title — the weekly decision on folding lessons into a
    skill — had the name of a task archived weeks before, `git mv` refused the move
    ("destination exists"), and the pass put the whole entity back at every commit there, so
    the tasks closed beside it stayed in place too. A name is taken when a file stands at it,
    git tracks one there, or this pass sends another task there (`chosen`, casefolded: two
    names one letter case apart are one file where the file system ignores case). The task
    is found by its id, never by its name, and its links follow it under the new one
    (`relink.followed`)."""
    target_dir = f.parent / regen.ARCHIVE_DIR
    for name in (f.name, id_name(f, data)):
        if name and not (os.path.lexists(target_dir / name) or name in tracked
                         or name.casefold() in chosen):
            return target_dir / name
    return None


def archived_names(ctx: Ctx, tasks_dir: Path) -> set[str]:
    """The names git tracks in a tasks folder's archive — a file the index holds there may be
    missing from the disk, and `git mv` refuses that destination too."""
    folder = rel(ctx, tasks_dir / regen.ARCHIVE_DIR)
    listed = git(ctx.root, "ls-files", "-z", "--", folder, check=False).stdout.split("\0")
    return {p[len(folder) + 1:] for p in listed if p.startswith(folder + "/") and "/" not in p[len(folder) + 1:]}


def plan_moves(ctx: Ctx, plan: Plan) -> dict[str, str]:
    """{where each task was: where the pass moved it}, repo-relative — what proves the links
    to a task archived under a new name (`relink.followed`)."""
    return {rel(ctx, f): rel(ctx, t) for f, t in plan.targets.items()}


def plan_entity(ctx: Ctx, entity: Path) -> Plan:
    plan = Plan(entity=entity, scope=scope_of(ctx, entity))
    candidates = closed_tasks(ctx, entity)
    board = None if entity.resolve() == regen.REGISTRY_DIR.resolve() else entity / "status.md"
    archive = entity / "status_archive.md" if board else None
    if board is not None and not board.is_file():
        board = archive = None
    watched = [rel(ctx, f) for f, _ in candidates]
    if board:
        watched += [rel(ctx, board), rel(ctx, archive)]
    dirty = unclean(ctx.root, watched)
    # A board differing from HEAD only in its generated region is not somebody's work in
    # progress: it counts as clean, and is read from HEAD below. The archive and the task
    # files keep the rule that any uncommitted change leaves them alone.
    board_base = None
    if board and rel(ctx, board) in dirty:
        board_base = generated_base(ctx.root, rel(ctx, board))
        if board_base is not None:
            dirty.discard(rel(ctx, board))
    if board and (rel(ctx, board) in dirty or rel(ctx, archive) in dirty):
        plan.skipped.append(ctx.label("skip_board", file=rel(ctx, board)))
        return plan
    tracked = archived_names(ctx, tasks_dir_of(ctx, entity)) if candidates else set()
    chosen: set[str] = set()
    for f, data in candidates:
        if rel(ctx, f) in dirty:
            plan.skipped.append(ctx.label("skip_task", id=data.get("id"), file=rel(ctx, f)))
            continue
        target = archive_target(f, data, tracked, chosen)
        if target is None:
            plan.skipped.append(ctx.label("skip_archive_taken", id=data.get("id"), file=rel(ctx, f),
                                          name=f.name, renamed=id_name(f, data) or "—"))
            continue
        chosen.add(target.name.casefold())
        plan.targets[f] = target
        if target.name != f.name:
            plan.renamed.append((str(data.get("id")), target.name))
        plan.tasks.append((f, data))
    plan.recurring = [f for f, data in plan.tasks if str(data.get("repeat") or "").strip()]
    if board is None:
        return plan
    lines = (board_base if board_base is not None else board.read_text(encoding="utf-8")).split("\n")
    table = closed_table(ctx, lines)
    horizon = ctx.today - timedelta(days=int(ctx.config.get("row_max_age_days", 14)))
    fresh = []
    for f, data in plan.tasks:
        closed = task_header.as_date(data.get("closed"))
        by_link = None if task_header.successor_settings(regen.SCHEMA)[0] == "plain" else f.name
        if closed < horizon or mentions(lines, str(data.get("id")), by_link):
            continue
        fresh.append((f, data))
    if fresh and table is None:
        plan.skipped.append(ctx.label("skip_no_table", file=rel(ctx, board)))
    elif fresh:
        header = cells(lines[table.header])
        new = []
        for f, data in sorted(fresh, key=lambda x: task_header.as_date(x[1].get("closed")), reverse=True):
            target = Path(os.path.relpath(plan.targets[f], board.parent)).as_posix()
            new.append(new_row(ctx, header, data, target))
        lines[table.body_start:table.body_start] = new
        plan.rows_added = len(new)
    lines, moved, header = age_rows(ctx, lines, board.parent)
    plan.rows_aged = len(moved)
    if plan.rows_added or moved:
        plan.board, plan.board_text = board, touch_updated("\n".join(lines), ctx.today)
    if moved:
        existing = archive.read_text(encoding="utf-8") if archive.is_file() else None
        plan.archive, plan.archive_text = archive, archive_text(ctx, existing, entity.name, header, moved)
    return plan


def summary_of(ctx: Ctx, plan: Plan, new_ids: list[str], relinked: int) -> str:
    """The effect of one entity's pass in words — the commit message and the report line."""
    parts = []
    if plan.tasks:
        ids = ", ".join(str(d.get("id")) for _, d in plan.tasks)
        parts.append(ctx.label("summary_archived", n=len(plan.tasks), ids=ids))
    if plan.renamed:
        parts.append(ctx.label("summary_renamed", names=", ".join(f"{i} → {n}" for i, n in plan.renamed)))
    if new_ids:
        parts.append(ctx.label("summary_successor", ids=", ".join(new_ids)))
    if relinked:
        parts.append(ctx.label("summary_relinked", n=relinked))
    if plan.rows_added:
        parts.append(ctx.label("summary_rows_added", n=plan.rows_added))
    if plan.rows_aged:
        parts.append(ctx.label("summary_rows_aged", n=plan.rows_aged))
    return ctx.label("summary_join").join(parts)


def scope_for_path(ctx: Ctx, path: str) -> str:
    """The commit scope of a path: the narrowest of the entity holding it and the prefixes
    the settings map to system scopes; `default_scope` when neither matches."""
    best_len, best = -1, str(ctx.config.get("default_scope") or "repo")
    if ctx.config.get("scope_source") == "table":
        module, rules, _ = scope_rules(str(ctx.root))
        found = module.resolve(rules, path) if rules is not None else None
        if found is not None and found.row is not None:
            return found.row.scope
    for e in entity_dirs(ctx):
        erel = rel(ctx, e)
        if path.startswith(erel + "/") and len(erel) > best_len:
            best_len, best = len(erel), e.name
    for row in ctx.config.get("path_scopes") or []:
        prefix = str(row.get("prefix") or "").rstrip("/")
        if prefix and path.startswith(prefix + "/") and len(prefix) > best_len:
            best_len, best = len(prefix), str(row.get("scope"))
    return best


def ids_short(ctx: Ctx, plan: Plan) -> str:
    ids = [str(d.get("id")) for _, d in plan.tasks]
    limit = int(ctx.config.get("knowledge_titles_max", 5))
    return ", ".join(ids) if len(ids) <= limit else ctx.label("ids_many", n=len(ids))


def text_of(ctx: Ctx, path: str) -> str | None:
    """What the file holds now, byte for byte as the pass writes it; None when it is absent
    or not text."""
    try:
        with open(ctx.root / path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def holds(ctx: Ctx, path: str, text: str | None) -> bool:
    """Whether the file holds exactly this text — what the pass wrote, nobody's since. `None`
    is a file the pass left absent: it holds that while nothing stands at the path."""
    if text is None:
        return not (ctx.root / path).exists()
    return text_of(ctx, path) == text


def holds_apart_from_generated(ctx: Ctx, path: str, text: str | None) -> bool:
    """`holds`, not counting the regions between AUTO markers: the pre-commit hook recomputes
    those in the working tree, and may do it before it refuses a commit — generated text is
    nobody's, and a file differing from the pass's only there is still the pass's."""
    if holds(ctx, path, text):
        return True
    now = text_of(ctx, path)
    return text is not None and now is not None and AUTO_SPAN.sub("", now) == AUTO_SPAN.sub("", text)


def held_as_before(ctx: Ctx, paths: list[str], before: str) -> list[str]:
    """Of these paths, the ones the index holds as commit `before` had them while HEAD holds
    them otherwise — what a hook staging into a commit's own index leaves in the real one."""
    if not paths:
        return []

    def entries(*args: str) -> dict[str, tuple[str, str]]:
        out = {}
        for item in git(ctx.root, *args, "--", *paths, check=False).stdout.split("\0"):
            if "\t" in item:
                meta, path = item.split("\t", 1)
                fields = meta.split()
                out[path] = (fields[0], fields[2] if args[0] == "ls-tree" else fields[1])
        return out

    index = entries("ls-files", "-s", "-z")
    then, now = entries("ls-tree", "-r", "-z", before), entries("ls-tree", "-r", "-z", "HEAD")
    return [p for p in paths if index.get(p) == then.get(p) and then.get(p) != now.get(p)]


def recurring_links(plan: Plan, links) -> set[str]:
    """The files among `links` whose link leads to a recurring task's name — under plain naming
    the successor takes that name, and such a link left unrepointed would lead to it."""
    names = {f.name for f in plan.recurring}
    return {l.path for l in links if Path(l.target.split("#", 1)[0]).name in names}


def commit_outside(ctx: Ctx, plan: Plan, outside: set[str], trigger: str) -> tuple[list[str], bool]:
    """Links outside the archiving entity: repointed only now, after the archive commit, and
    committed at once — one commit per scope, by paths. Returns the report lines, and whether
    a refused scope left something differing from HEAD.

    Not before the archive commit: that commit runs the pre-commit hook, a minute and more in
    a repository with many blocks, and a file repointed before it stood open all that time to
    another session's edit, which `git add` then took along (09.10: a section another session
    was writing went out in this pass's commit). Repointed now, a file somebody started
    writing meanwhile has uncommitted changes and keeps its dead link, like any other. One
    written in the moment between the repair and the commit no longer holds what the pass
    wrote: it stays out of the commit, with the repair in it for whoever commits it next. A
    scope whose commit is refused gets back as HEAD has them only the files that still hold
    what the pass wrote — the others carry somebody's text — and the report says they are back
    only when the comparison with HEAD bears it out (`put_back`)."""
    links = [l for l in relink.scan(str(ctx.root), sorted(outside), moves=plan_moves(ctx, plan))
             if l.kind in relink.REPAIRABLE]
    # A generated file — the registry's index — is regenerated by the pre-commit hook in the
    # archive commit itself, so by now its links may already lead to the archive: nothing to
    # repoint. The hook staged it into the commit's own index; bring the real one up to HEAD
    # where it still holds the version from before, like the post-commit hook.
    settled = sorted(outside - {l.path for l in links})
    stale = held_as_before(ctx, settled, f"{trigger}^")
    if stale:
        git(ctx.root, "reset", "-q", "HEAD", "--", *stale, check=False)
    wrote = relink.apply(str(ctx.root), links, [])
    left = sorted({l.path for l in links if l.skipped})
    if left:
        plan.skipped.append(ctx.label("skip_relink", n=len(left), files=", ".join(left)))
    recurring = recurring_links(plan, links)
    plan.unrepointed |= recurring_links(plan, [l for l in links if l.skipped])
    changed = [p for p in sorted(wrote) if not holds(ctx, p, wrote[p])]
    if changed:
        plan.skipped.append(ctx.label("skip_relink_changed", n=len(changed), files=", ".join(changed)))
    groups: dict[str, list[str]] = {}
    for path in sorted(set(wrote) - set(changed)):
        groups.setdefault(scope_for_path(ctx, path), []).append(path)
    lines, partial = [], False
    for scope, paths in sorted(groups.items()):
        message = commit_message(ctx, "relink_commit_message", scope=scope, entity=plan.scope,
                                 ids=ids_short(ctx, plan), n=len(paths))
        trailer = ctx.label("commit_trailer", trigger=trigger)
        try:
            git(ctx.root, "add", "--", *paths)
            git(ctx.root, "commit", "-q", *[a for m in message for a in ("-m", m)], "-m", trailer, "--", *paths,
                extra_env={"CLOSE_PASS_ACTIVE": "1"})
            sha = git_out(ctx.root, "rev-parse", "--short", "HEAD").strip()
            lines.append(ctx.label("report_relink_commit", scope=scope, n=len(paths), sha=sha))
        except GitError as exc:
            entries = head_entries(ctx, paths)
            kept = written_since(ctx, {p: wrote[p] for p in paths}, entries, holds)
            back = [p for p in paths if p not in kept]
            left = put_back(ctx, set(paths), kept, set(), [], entries)
            plan.unrepointed |= recurring & (set(back) | set(left.paths() if left else []))
            if left:
                partial = True
                # The reason stands mid-sentence here: its closing full stop goes.
                lines.append(ctx.label("report_relink_failed_partial", scope=scope, n=len(paths),
                                       reason=str(exc).rstrip("."), left=", ".join(left.paths()),
                                       repair=repair_command(ctx, left)))
            elif back:
                lines.append(ctx.label("report_relink_failed", scope=scope, n=len(back), reason=str(exc)))
            if kept:
                note = ctx.label("skip_relink_changed", n=len(kept), files=", ".join(sorted(kept)))
                lines.append(ctx.label("report_skipped", scope=plan.scope,
                                       reason=note if back or left else f"{note} — {exc}"))
    return lines, partial


def apply_plan(ctx: Ctx, plan: Plan, trigger: str) -> tuple[str, list[str], int, list[str], bool]:
    """Write the plan and commit its paths: (commit, ids of successors, files relinked inside
    the entity, report lines of the commits outside it, whether one of those left something)
    — or raise, after putting back the way HEAD has them the paths that still hold what the
    pass left in them. The commit runs the pre-commit hook, a minute and more, and a path
    somebody wrote into meanwhile is left as it is (`plan.kept`), not wiped with the pass's
    own changes. The error raised is the original one when the comparison with HEAD bears
    the putting back out, and NotPutBack naming what is left when it does not."""
    created: list[Path] = []
    restored: set[str] = set()
    staged: set[str] = set()
    new_ids: list[str] = []
    successors: list[tuple[str, str]] = []   # (id, text) of each successor written, for the owner's note
    made_dirs: list[Path] = []
    # What the pass left in each path it touched (None: left absent), and the paths that stand
    # or fall together — undo compares the first with the files and acts on the second.
    wrote: dict[str, str | None] = {}
    together: list[tuple[str, str]] = []
    # Bound before the try: the return reads them, also for a plan with nothing to archive.
    relinked = 0
    outside: set[str] = set()
    plain = task_header.successor_settings(regen.SCHEMA)[0] == "plain"
    wait_for_index(ctx)
    try:
        # One at a time: each successor's id is the scan's highest plus one, so the next
        # plan has to see the file the previous one wrote. Plain names wait for the archive
        # commit: the successor takes the name its predecessor still holds (commit_successors).
        if plain:
            # Checked before anything moves: a successor that cannot be made stops the entity
            # (a contract error) or is said in the report, as under cycle naming — the archive
            # commit never lands for a task whose successor fails only afterwards.
            for source in plan.recurring:
                try:
                    successor.plan(source, ctx.today, as_archived=plan.targets[source])
                except successor.Outcome as outcome:
                    plan.successor_notes.append(f"{outcome.word} {outcome.message}")
                    continue
                plan.plain_ready.append(source)
        for source in ([] if plain else plan.recurring):
            try:
                result = successor.plan(source, ctx.today)
            except successor.Outcome as outcome:
                plan.successor_notes.append(f"{outcome.word} {outcome.message}")
                continue
            with open(result["target"], "x", encoding="utf-8", newline="") as fh:
                fh.write(result["text"])
            created.append(result["target"])
            new_ids.append(result["id"])
            successors.append((result["id"], result["text"]))
            staged.add(rel(ctx, result["target"]))
            wrote[rel(ctx, result["target"])] = result["text"]
        for f, _ in plan.tasks:
            target = plan.targets[f]
            target_dir = target.parent
            if not target_dir.exists():
                target_dir.mkdir()
                made_dirs.append(target_dir)
            source, moved = rel(ctx, f), rel(ctx, target)
            # Named before the move: a move that renamed the file and then failed to write the
            # index must still bring the task file back. A move refused before it renamed
            # anything leaves both paths as HEAD has them, which carries nobody's text.
            restored.add(source)
            created.append(target)
            wrote[source], wrote[moved] = None, text_of(ctx, source)
            together.append((source, moved))
            git(ctx.root, "mv", "--", source, moved)
            staged.update({source, moved})
        if plan.tasks:
            entity_rel = rel(ctx, plan.entity)
            links = [l for l in relink.scan(str(ctx.root), None, moves=plan_moves(ctx, plan))
                     if l.kind in relink.REPAIRABLE]
            mine = [l for l in links if l.path in staged or l.path.startswith(entity_rel + "/")]
            # The files outside the entity are repointed after the archive commit, right
            # before their own commits — commit_outside says why.
            outside = {l.path for l in links} - {l.path for l in mine}
            wrote.update(relink.apply(str(ctx.root), mine, []))
            written = {l.path for l in mine if not l.skipped}
            left = sorted({l.path for l in mine if l.skipped})
            if left:
                plan.skipped.append(ctx.label("skip_relink", n=len(left), files=", ".join(left)))
            plan.unrepointed |= recurring_links(plan, [l for l in mine if l.skipped])
            relinked = len(written)
            restored.update(written - staged)
            staged.update(written)
        for path, text in ((plan.board, plan.board_text), (plan.archive, plan.archive_text)):
            if path is None:
                continue
            if path.exists():
                restored.add(rel(ctx, path))
            else:
                created.append(path)
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
            staged.add(rel(ctx, path))
            wrote[rel(ctx, path)] = text
        if plan.board is not None and plan.archive is not None:
            # The rows aged out of the board are in the archive: one without the other loses them.
            together.append((rel(ctx, plan.board), rel(ctx, plan.archive)))
        message = commit_message(ctx, "commit_message", scope=plan.scope,
                                 summary=summary_of(ctx, plan, new_ids, relinked))
        trailer = ctx.label("commit_trailer", trigger=trigger)
        # The notes stand alone in the last paragraph: git reads a trailer only from a paragraph
        # of trailers, and the trailer label above is a sentence.
        notes = successor_owner_notes(ctx, successors)
        paragraphs = [*message, trailer] + (["\n".join(notes)] if notes else [])
        paths = sorted(staged)
        git(ctx.root, "add", "--", *[p for p in paths if (ctx.root / p).exists()])
        git(ctx.root, "commit", "-q", *[a for m in paragraphs for a in ("-m", m)], "--", *paths,
            extra_env={"CLOSE_PASS_ACTIVE": "1"})
        sha = git_out(ctx.root, "rev-parse", "--short", "HEAD").strip()
    except Exception as exc:
        touched = staged | restored | set(wrote) | {rel(ctx, p) for p in created}
        plan.kept, left = undo(ctx, touched, created, made_dirs, wrote, together)
        if left:
            raise NotPutBack(str(exc), left) from exc
        raise
    lines, partial = commit_outside(ctx, plan, outside, sha) if outside else ([], False)
    if plain and plan.plain_ready:
        plain_ids, plain_lines = commit_successors(ctx, plan, sha)
        new_ids += plain_ids
        lines += plain_lines
    return sha, new_ids, relinked, lines, partial


def commit_successors(ctx: Ctx, plan: Plan, archive_sha: str) -> tuple[list[str], list[str]]:
    """Plain naming (`successor: {name: plain}` in the task contract): the successor takes the
    name its predecessor had, which that one holds until the archive commit moves it. So it is
    written only now, from the archived file, and committed on its own: git sees a move and
    then a new file — the closed occurrence's history follows it into the archive with
    `git log --follow`, instead of the name staying put with new text in one commit.

    Returns (ids of the successors, report lines). A commit refused takes back the successors
    it would have carried — nothing of them is left — and says so in an ERROR line with the
    command that opens each by hand; `close.py pending` names the series until somebody does
    (`broken_series`)."""
    created: list[tuple[Path, str]] = []
    new_ids: list[str] = []
    if plan.plain_ready and plan.unrepointed:
        # relink.scan counts a link alive when its target exists: written now, the successor
        # would make these links lead to the new occurrence for good, and no check would see it.
        files = ", ".join(sorted(plan.unrepointed))
        command = "; ".join(f"tools/py tools/tasks/successor.py {shlex.quote(rel(ctx, plan.targets[s]))}"
                            for s in plan.plain_ready)
        return [], [ctx.label("report_successor_held", scope=plan.scope, files=files, command=command)]
    try:
        for source in plan.plain_ready:
            try:
                result = successor.plan(plan.targets[source], ctx.today)
            except successor.Outcome as outcome:
                plan.successor_notes.append(f"{outcome.word} {outcome.message}")
                continue
            with open(result["target"], "x", encoding="utf-8", newline="") as fh:
                fh.write(result["text"])
            created.append((result["target"], result["text"]))
            new_ids.append(result["id"])
        if not created:
            return [], []
        paths = [rel(ctx, p) for p, _ in created]
        message = commit_message(ctx, "successor_commit_message", scope=plan.scope,
                                 ids=", ".join(new_ids), sha=archive_sha)
        git(ctx.root, "add", "--", *paths)
        git(ctx.root, "commit", "-q", *[a for m in message for a in ("-m", m)],
            "-m", ctx.label("commit_trailer", trigger=archive_sha), "--", *paths,
            extra_env={"CLOSE_PASS_ACTIVE": "1"})
        sha = git_out(ctx.root, "rev-parse", "--short", "HEAD").strip()
        return new_ids, [ctx.label("report_successor_commit", scope=plan.scope,
                                   ids=", ".join(new_ids), sha=sha)]
    except (OSError, GitError, task_header.ContractError) as exc:
        for target, wrote in created:
            git(ctx.root, "reset", "-q", "--", rel(ctx, target), check=False)
            try:
                if target.read_bytes() == wrote.encode("utf-8"):
                    target.unlink()
            except OSError:
                pass
        command = "; ".join(f"tools/py tools/tasks/successor.py {shlex.quote(rel(ctx, plan.targets[s]))}"
                            for s in plan.plain_ready)
        return [], [ctx.label("report_successor_failed", scope=plan.scope, sha=archive_sha,
                              reason=str(exc).rstrip("."), command=command)]


def undo(ctx: Ctx, touched: set[str], created: list[Path], made_dirs: list[Path],
         wrote: dict[str, str | None], together: list[tuple[str, str]]) -> tuple[list[str], "Left"]:
    """Put back what the pass wrote: the index always, the working tree as HEAD has it for the
    paths that still hold what the pass left in them (a region the hook generated between AUTO
    markers apart). The commit that failed ran the pre-commit hook, a minute and more, and a
    path another session wrote into meanwhile holds its text too: checking it out of HEAD, or
    deleting it, would wipe that. Such a path is left as it is — with the pass's own change in
    it — and so is the path that goes with it in `together` (an archived task with the place it
    came from, the board with the archive of the rows aged out of it: put back one of them and
    the task is in two places, the rows in none). Returns the paths left for somebody's text,
    for the report, and what still differs from HEAD among the rest (`put_back`)."""
    entries = head_entries(ctx, sorted(touched))
    kept = written_since(ctx, wrote, entries, holds_apart_from_generated)
    for pair in together:
        if kept.intersection(pair):
            kept.update(pair)
    # Only a path the pass wrote is the pass's to put back; one it has no record of is not.
    keep = kept | (touched - set(wrote))
    left = put_back(ctx, touched, keep, {rel(ctx, p) for p in created}, made_dirs, entries)
    return sorted(kept), left


# --- putting back --------------------------------------------------------------------------

class NotPutBack(Exception):
    """A pass that failed and could not bring every path it touched back to HEAD."""

    def __init__(self, reason: str, left: "Left"):
        super().__init__(reason)
        self.reason, self.left = reason, left


@dataclass
class Left:
    """What still differs from HEAD after putting back."""
    index: list[str] = field(default_factory=list)   # the index differs from HEAD
    tree: list[str] = field(default_factory=list)    # in HEAD, and the disk differs from it
    extra: list[str] = field(default_factory=list)   # created by the pass, and still on disk

    def __bool__(self) -> bool:
        return bool(self.index or self.tree or self.extra)

    def paths(self) -> list[str]:
        return sorted(set(self.index) | set(self.tree) | set(self.extra))


UNKNOWN = object()      # HEAD could not be asked about the path


def head_entry(ctx: Ctx, path: str) -> tuple[str, bytes] | None:
    """The mode and the content HEAD holds for a path, as a checkout would write it — smudge
    filters and line endings applied — or None when HEAD has no such file. Read from the
    object store, so it needs no index lock. Raises when git cannot answer."""
    listed = git(ctx.root, "ls-tree", "-z", "HEAD", "--", path).stdout
    entry = listed.split("\0")[0]
    if "\t" not in entry or entry.split("\t", 1)[1] != path:
        return None
    mode = entry.split(" ", 1)[0]
    blob = subprocess.run(["git", "cat-file", "--filters", f"HEAD:{path}"], cwd=ctx.root,
                          capture_output=True, env=git_env(), **NO_WINDOW)
    if blob.returncode != 0:
        raise GitError("cat-file --filters", blob.stderr.decode("utf-8", "replace").strip())
    return mode, blob.stdout


def head_entries(ctx: Ctx, paths: list[str]) -> dict[str, object]:
    entries: dict[str, object] = {}
    for p in paths:
        try:
            entries[p] = head_entry(ctx, p)
        except (GitError, OSError):
            entries[p] = UNKNOWN
    return entries


def same_as_head(path: Path, entry) -> bool:
    if entry is None:
        return not path.exists() and not path.is_symlink()
    mode, content = entry
    if mode == "120000":
        return path.is_symlink() and os.readlink(path) == content.decode("utf-8", "surrogateescape")
    return path.is_file() and not path.is_symlink() and path.read_bytes() == content


def as_in_head(ctx: Ctx, path: str, entry) -> bool:
    if entry is UNKNOWN:
        return False
    try:
        return same_as_head(ctx.root / path, entry)
    except OSError:
        return False


def written_since(ctx: Ctx, wrote: dict[str, str | None], entries: dict, still_holds) -> set[str]:
    """Of the paths the pass wrote, the ones somebody else has written since: they hold
    neither what the pass left in them (`still_holds`) nor what HEAD holds. A path that holds
    what HEAD holds carries nobody's text — putting it back changes nothing in it."""
    return {p for p, text in wrote.items()
            if not still_holds(ctx, p, text) and not as_in_head(ctx, p, entries.get(p, UNKNOWN))}


def write_as_head(path: Path, entry: tuple[str, bytes]) -> None:
    """Write a file as HEAD holds it, through a file beside it, so a failed write never
    leaves the file cut short."""
    mode, content = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        path.unlink()
    if mode == "120000":
        if path.exists():
            path.unlink()
        os.symlink(content.decode("utf-8", "surrogateescape"), path)
        return
    tmp = path.with_name(path.name + ".close-put-back")
    try:
        tmp.write_bytes(content)
        if mode == "100755":
            os.chmod(tmp, os.stat(tmp).st_mode | 0o111)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def index_off_head(ctx: Ctx, paths: list[str]) -> list[str] | None:
    """Of these paths, the ones whose index entry differs from HEAD — None when git cannot
    say. Reading the index needs no lock."""
    done = git(ctx.root, "diff", "--cached", "--no-renames", "--name-only", "-z", "HEAD", "--",
               *paths, check=False)
    if done.returncode != 0:
        return None
    return sorted(p for p in done.stdout.split("\0") if p)


def put_back(ctx: Ctx, touched: set[str], keep: set[str], created: set[str],
             made_dirs: list[Path], entries: dict | None = None) -> Left:
    """Bring the paths the pass touched back to HEAD, and return what still differs from it —
    never assume it. Every path's index goes back; the working tree of a path in `keep` does
    not — somebody else's text is in it. Of the paths HEAD does not hold, only the ones the
    pass created (`created`) are removed.

    The disk comes back from the object store, which needs no lock: a path HEAD holds is
    written as HEAD holds it, and only once every such path is back are the pass's own new
    files removed — so the task file is never gone from disk, not even when its copy in the
    archive is what is left. The index needs the lock another session may be holding: it is
    reset only where it differs from HEAD, waiting for the lock and trying again until
    `index_lock_undo_wait_seconds` have passed. Then every path is compared with HEAD."""
    paths = sorted(touched)
    if not paths:
        return Left()
    deadline = time.monotonic() + float(ctx.config.get("index_lock_undo_wait_seconds")
                                        or ctx.config.get("index_lock_wait_seconds") or 0)
    if entries is None:
        entries = head_entries(ctx, paths)
    mine = [p for p in paths if p not in keep]
    all_back = all(entries.get(p, UNKNOWN) is not UNKNOWN for p in mine)
    for p in mine:
        entry = entries.get(p, UNKNOWN)
        if entry is None or entry is UNKNOWN:
            continue
        try:
            if not same_as_head(ctx.root / p, entry):
                write_as_head(ctx.root / p, entry)
        except OSError:
            all_back = False
    if all_back:
        for p in mine:
            if entries[p] is None and p in created:
                try:
                    (ctx.root / p).unlink(missing_ok=True)
                except OSError:
                    pass
    for d in sorted(made_dirs, key=lambda d: -len(d.parts)):
        try:
            d.rmdir()
        except OSError:
            pass
    staged = index_off_head(ctx, paths)
    if staged is None or staged:
        git_when_free(ctx, deadline, "reset", "-q", "HEAD", "--", *(staged or paths))
    judged = [p for p in mine if entries.get(p, UNKNOWN) is not None or p in created]
    return leftovers(ctx, paths, judged, entries)


def leftovers(ctx: Ctx, paths: list[str], judged: list[str], entries: dict) -> Left:
    """What differs from HEAD: the index of every path as git reports it, and the disk of the
    paths that were the pass's to put back, byte for byte against what a checkout of HEAD
    would write."""
    index = index_off_head(ctx, paths)
    left = Left(index=list(paths) if index is None else index)
    for p in judged:
        entry = entries.get(p, UNKNOWN)
        if not as_in_head(ctx, p, entry):
            (left.extra if entry is None else left.tree).append(p)
    return left


def repair_command(ctx: Ctx, left: Left) -> str:
    """The shell command that brings what is left back to HEAD, once the lock is free. It
    names only the paths that were the pass's: a path holding somebody's text is in it, if
    at all, for its index alone."""
    q = shlex.quote
    steps = []
    if left.index:
        steps.append("git reset -q HEAD -- " + " ".join(q(p) for p in left.index))
    if left.tree:
        steps.append("git checkout HEAD -- " + " ".join(q(p) for p in left.tree))
    if left.extra:
        steps.append("rm -f -- " + " ".join(q(p) for p in left.extra))
    return " && ".join([f"cd {q(str(ctx.root))}", *steps])


def ledger(ctx: Ctx, plan: Plan, sha: str, new_ids: list[str]) -> None:
    """One entry per archived task in the events ledger, when the repository has one."""
    script = ctx.config.get("events_append")
    if not script or not (ctx.root / script).is_file() or not plan.tasks:
        return
    entity_rel = rel(ctx, plan.entity)
    entries = []
    for f, data in plan.tasks:
        entries.append({"typ": "przebieg_automatu", "encja": entity_rel, "zadanie": str(data.get("id")),
                        "rytm": str(ctx.config.get("rhythm") or "close-pass"), "wynik": "ok",
                        "co": ctx.label("ledger_what", sha=sha)})
    done = subprocess.run([sys.executable, str(ctx.root / script), "--root", str(ctx.root)],
                          input=yaml.safe_dump(entries, allow_unicode=True), capture_output=True,
                          text=True, encoding="utf-8", errors="replace", cwd=ctx.root,
                          env=git_env(), **NO_WINDOW)
    if done.returncode != 0:
        tail = (done.stderr or done.stdout).strip().splitlines()
        ctx.out.append(ctx.label("report_ledger_failed", detail=tail[-1] if tail else ""))


def run_pass(ctx: Ctx, entities: list[Path], trigger: str, dry: bool) -> int:
    archived_all: list[tuple[str, str]] = []
    failed = left_any = contract_failed = False
    for entity in entities:
        try:
            plan = plan_entity(ctx, entity)
        except (OSError, GitError) as exc:
            ctx.out.append(ctx.label("report_skipped", scope=scope_of(ctx, entity), reason=str(exc)))
            continue
        for reason in plan.skipped:
            ctx.out.append(ctx.label("report_skipped", scope=plan.scope, reason=reason))
        if plan.empty():
            continue
        if dry:
            ids = [rel(ctx, f) for f in plan.recurring]
            ctx.out.append(ctx.label("report_would", scope=plan.scope,
                                     summary=summary_of(ctx, plan, [], 0),
                                     recurring=", ".join(ids) or "—"))
            continue
        reported = len(plan.skipped)
        try:
            sha, new_ids, relinked, outside_lines, outside_left = apply_plan(ctx, plan, trigger)
        except NotPutBack as exc:
            failed = left_any = True
            # The reason stands mid-sentence here: its closing full stop goes.
            ctx.out.append(ctx.label("report_failed_partial", scope=plan.scope,
                                     reason=exc.reason.rstrip("."),
                                     left=", ".join(exc.left.paths()),
                                     repair=repair_command(ctx, exc.left)))
            if plan.kept:
                ctx.out.append(ctx.label("report_failed_kept_too", scope=plan.scope,
                                         n=len(plan.kept), files=", ".join(plan.kept)))
            continue
        except (OSError, GitError, task_header.ContractError) as exc:
            failed = True
            if plan.kept:
                ctx.out.append(ctx.label("report_failed_kept", scope=plan.scope, n=len(plan.kept),
                                         files=", ".join(plan.kept), reason=str(exc)))
            else:
                ctx.out.append(ctx.label("report_failed", scope=plan.scope, reason=str(exc)))
            if isinstance(exc, task_header.ContractError):
                # A field validator that failed on a successor (successor.plan): the contract
                # is the same for every entity, so the pass stops here, everything put back.
                contract_failed = True
                break
            continue
        left_any = left_any or outside_left
        for reason in plan.skipped[reported:]:
            ctx.out.append(ctx.label("report_skipped", scope=plan.scope, reason=reason))
        for note in plan.successor_notes:
            ctx.out.append(ctx.label("report_successor_note", scope=plan.scope, note=note))
        ctx.out.append(ctx.label("report_entity", scope=plan.scope, sha=sha,
                                 summary=summary_of(ctx, plan, new_ids, relinked)))
        ctx.out.extend(outside_lines)
        ledger(ctx, plan, sha, new_ids)
        archived_all += [(str(d.get("id")), str(d.get("title") or "")) for _, d in plan.tasks]
    if archived_all and not dry:
        ids = " ".join(f"--source {i}" for i, _ in archived_all)
        # Titles while the list reads at a glance; past that, the ids — the agent opens the
        # ones it needs, and a wall of titles hides the question at its end.
        limit = int(ctx.config.get("knowledge_titles_max", 5))
        listing = ("; ".join(f"{i} {t}" for i, t in archived_all) if len(archived_all) <= limit
                   else ", ".join(i for i, _ in archived_all))
        ctx.out.append(ctx.label("knowledge_prompt", tasks=listing, command=ctx.label(
            "knowledge_command", sources=ids)))
    if ctx.out:
        print(ctx.label("report_header", trigger=trigger), file=sys.stderr)
        for line in ctx.out:
            print(line, file=sys.stderr)
    if left_any:
        return EXIT_LEFT
    if contract_failed:
        return EXIT_CONTRACT
    return EXIT_NOT_CLOSED if failed else 0


# --- commands ----------------------------------------------------------------------------

def stand_down(ctx: Ctx) -> str | None:
    if os.environ.get("CLOSE_PASS_ACTIVE"):
        return "own commit"
    if os.environ.get("CLOSE_PASS_OFF") or ctx.config.get("enabled") is False:
        return "switched off"
    op = in_progress(ctx.root)
    if op:
        return f"{op} in progress"
    if git(ctx.root, "symbolic-ref", "-q", "HEAD", check=False).returncode != 0:
        return "detached HEAD"
    parents = git_out(ctx.root, "rev-list", "--parents", "-n", "1", "HEAD").split()
    if len(parents) > 2:
        return "merge commit"
    return None


def early_stand_down(args) -> bool:
    """The reasons to stand down that need nothing but git and the environment."""
    if os.environ.get("CLOSE_PASS_ACTIVE") or os.environ.get("CLOSE_PASS_OFF"):
        return True
    try:
        root = Path(args.root).resolve() if args.root else Path(
            git_out(Path.cwd(), "rev-parse", "--show-toplevel").strip())
        return in_progress(root) is not None
    except (GitError, OSError):
        return False


def cmd_commit(ctx: Ctx, args) -> int:
    why = stand_down(ctx)
    if why:
        if args.dry_run:
            print(f"close: stands down — {why}", file=sys.stderr)
        return 0
    paths = [p for p in git_out(ctx.root, "diff-tree", "--root", "--no-commit-id", "--name-only",
                                 "-r", "-z", "HEAD").split("\0") if p]
    entities = touched_entities(ctx, paths)
    sha = git_out(ctx.root, "rev-parse", "--short", "HEAD").strip()
    return run_pass(ctx, entities, sha, args.dry_run)


def cmd_entity(ctx: Ctx, args) -> int:
    if os.environ.get("CLOSE_PASS_ACTIVE"):
        return 0
    op = in_progress(ctx.root)
    if op:
        print(f"close: {op} in progress — nothing done", file=sys.stderr)
        return 1
    known = {e.resolve(): e for e in entity_dirs(ctx)}
    known[regen.REGISTRY_DIR.resolve()] = regen.REGISTRY_DIR
    entities = []
    for p in args.paths:
        path = (ctx.root / p).resolve() if not Path(p).is_absolute() else Path(p).resolve()
        if path not in known:
            print(f"close: {p} is not an entity of the task contract", file=sys.stderr)
            return 2
        entities.append(known[path])
    return run_pass(ctx, entities, ctx.label("trigger_command"), args.dry_run)


def broken_series(ctx: Ctx, entity: Path) -> list[dict]:
    """Recurring series that stopped without anybody ending them: the newest archived occurrence
    of a series (one series stem — successor.series_stem), still carrying `repeat`, closed in
    the last `series_window_days` days, while no task outside the archive continues it (its
    title or its series stem — people retitle occurrences). Ending a series clears `repeat`
    before archiving — its last occurrence is then the newest, without `repeat`, and nothing is
    named — so what is left is a successor the pass could not open, under either naming."""
    live = tasks_dir_of(ctx, entity)
    archive = live / regen.ARCHIVE_DIR
    if not archive.is_dir():
        return []
    horizon = ctx.today - timedelta(days=int(ctx.config.get("series_window_days", 30)))
    newest: dict[tuple, tuple[date, Path, dict]] = {}
    for f in sorted(archive.glob("*.md")):
        if not regen.is_task_file(f):
            continue
        parsed = successor.read_task(f)
        if isinstance(parsed, str):
            continue
        data = parsed[3]
        if str(data.get("status")) != "done":
            continue
        try:
            closed = task_header.as_date(data.get("closed"))
        except Exception:  # noqa: BLE001 — a date that is not one belongs to no series
            continue
        if closed is None:
            continue
        key = successor.series_stem(f, data)
        if key not in newest or closed > newest[key][0]:
            newest[key] = (closed, f, data)
    if not newest:
        return []
    live_tasks = []
    for f in sorted(live.glob("*.md")):
        if not regen.is_task_file(f):
            continue
        parsed = successor.read_task(f)
        if not isinstance(parsed, str):
            live_tasks.append((f, parsed[3]))
    return [{"id": str(data.get("id")), "path": rel(ctx, f)}
            for key, (closed, f, data) in sorted(newest.items())
            if closed >= horizon and not successor.is_empty(data.get("repeat"))
            and not any(successor.same_series(lf, ld, data.get("title"), key) for lf, ld in live_tasks)]


def pending(ctx: Ctx) -> dict:
    """What waits to be closed, per entity. An entity is closed when no task with
    `status: done` waits outside the archive, its board keeps no more closed rows than the
    threshold and no recurring series it holds stopped without an end (`broken_series`); the
    days it has waited are the days since the oldest such `closed`."""
    entities = entity_dirs(ctx) + [regen.REGISTRY_DIR]
    report = []
    for e in sorted(entities, key=lambda p: rel(ctx, p)):
        tasks = closed_tasks(ctx, e)
        board = e / "status.md"
        surplus = 0
        if e.resolve() != regen.REGISTRY_DIR.resolve() and board.is_file():
            surplus = max(0, green_count(board.read_text(encoding="utf-8").split("\n")) - ctx.rows_kept)
        series = broken_series(ctx, e)
        if not tasks and not surplus and not series:
            continue
        oldest = min((task_header.as_date(d.get("closed")) for _, d in tasks), default=None)
        days = (ctx.today - oldest).days if oldest else 0
        report.append({"name": scope_of(ctx, e), "path": rel(ctx, e), "days": days,
                       "tasks": [str(d.get("id")) for _, d in tasks], "surplus_rows": surplus,
                       "series": series})
    return {"entities": report}


def pending_threshold(ctx: Ctx) -> int:
    """The linter's threshold, read from the linter's config — one home for the number."""
    rel_path = ctx.config.get("lint_config")
    if rel_path and (ctx.root / rel_path).is_file():
        lint = yaml.safe_load((ctx.root / rel_path).read_text(encoding="utf-8")) or {}
        value = (lint.get("thresholds") or {}).get("close_pending_days")
        if isinstance(value, int) and value >= 0:
            return value
    return 1


def cmd_pending(ctx: Ctx, args) -> int:
    threshold = args.threshold_days if args.threshold_days is not None else pending_threshold(ctx)
    data = pending(ctx)["entities"]
    # A series with no live occurrence counts whatever the days: nothing closes it by waiting.
    over = [{"name": e["name"], "days": e["days"]} for e in data
            if e["days"] > threshold or e["series"]]
    payload = {"value": len(over),
               "details": {"basis": "close", "threshold_days": threshold,
                           "entities": [{k: e[k] for k in ("name", "path", "days", "tasks", "surplus_rows",
                                                           "series")}
                                        for e in data]},
               "items": over}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    if not data:
        print(ctx.label("pending_none"))
        return 0
    for e in data:
        if e["tasks"] or e["surplus_rows"]:
            print(ctx.label("pending_line", name=e["name"], days=e["days"], n=len(e["tasks"]),
                            ids=", ".join(e["tasks"]) or "—", surplus=e["surplus_rows"]))
        if e["series"]:
            command = "; ".join(f"tools/py tools/tasks/successor.py {shlex.quote(s['path'])}"
                                for s in e["series"])
            print(ctx.label("pending_series", name=e["name"],
                            ids=", ".join(s["id"] for s in e["series"]), command=command))
    return 0


def find_task(ctx: Ctx, task_id: str) -> Path | None:
    dirs = [regen.REGISTRY_DIR] + [tasks_dir_of(ctx, e) for e in entity_dirs(ctx)]
    for d in dirs:
        for sub in (d / regen.ARCHIVE_DIR, d):
            if not sub.is_dir():
                continue
            for f in sub.glob("*.md"):
                if not task_header.is_task_file(f.name):
                    continue
                text, _ = task_header.read_text(f)
                if text and task_header.header_id(text) == task_id:
                    return f
    return None


def slugify(text: str) -> str:
    table = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")
    s = re.sub(r"[^a-z0-9]+", "-", text.translate(table).lower()).strip("-")
    return s[:70].rstrip("-") or "task"


def cmd_knowledge_task(ctx: Ctx, args) -> int:
    """Open the task of carrying the knowledge of archived tasks into the knowledge layer.

    Until the layer of the system's own tasks has a contract of its own, the task is an
    ordinary one in the entity of the first source, marked by its group so that the layer
    can take it over by a script: owner of the source, no start, no due — current for
    nobody until somebody picks it up."""
    sources = []
    for sid in args.source:
        path = find_task(ctx, sid)
        if path is None:
            print(f"close: {sid} — no such task in the registry", file=sys.stderr)
            return 2
        data = task_header.read_file(path)
        if not isinstance(data, dict):
            print(f"close: {sid} — {data}", file=sys.stderr)
            return 2
        sources.append((sid, path, data))
    first_dir = sources[0][1].parent
    live_dir = first_dir.parent if first_dir.name == regen.ARCHIVE_DIR else first_dir
    try:
        new_id = regen.next_id(entity=live_dir.parent)
    except Exception as exc:  # noqa: BLE001 — id_alloc.IdError, imported only under entity-random
        if type(exc).__name__ != "IdError":
            raise
        print(f"close: no identifier for the knowledge task — {exc}", file=sys.stderr)
        return 2
    ids = ", ".join(s for s, _, _ in sources)
    title = ctx.label("knowledge_title", ids=ids)
    target = live_dir / f"{slugify(ctx.label('knowledge_slug', ids=' '.join(s for s, _, _ in sources)))}.md"
    if target.exists():
        print(f"close: {rel(ctx, target)} already exists", file=sys.stderr)
        return 1
    links = "\n".join(f"- [{s}]({Path(os.path.relpath(p, live_dir)).as_posix()}) — {d.get('title')}"
                      for s, p, d in sources)
    group_field = regen.GROUP_FIELD
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    header = {
        "id": new_id, "title": title, "owner": sources[0][2].get("owner"), "status": "todo",
        "priority": "normal", "created": ctx.today.isoformat(),
        group_field: ctx.config.get("knowledge_group") or "knowledge-transfer",
        "source": ctx.label("knowledge_source", ids=ids, session=session or "—"),
    }
    lines = ["---"]
    for k, v in header.items():
        if k == "title" or k == "source":
            lines.append(f"{k}: {json.dumps(str(v), ensure_ascii=False)}")
        else:
            lines.append(f"{k}: {v}")
    lines.append("---")
    body = ctx.label("knowledge_body", links=links, why=args.why.strip())
    text = "\n".join(lines) + "\n\n" + body.rstrip("\n") + "\n"
    data = task_header.read(text)
    try:
        problems = task_header.problems(data, regen.SCHEMA) if isinstance(data, dict) else [("header", data)]
    except task_header.ContractError as exc:
        print(f"close: the task contract cannot be used — {exc}", file=sys.stderr)
        return 2
    if problems:
        print("close: the task would not pass the contract — " +
              "; ".join(p[1] for p in problems), file=sys.stderr)
        return 1
    with open(target, "x", encoding="utf-8", newline="") as fh:
        fh.write(text)
    print(f"CREATED {rel(ctx, target)} {new_id}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=None, help="repository root (default: git toplevel)")
    ap.add_argument("--schema", default=None, help="the task contract (default: next to regen.py)")
    ap.add_argument("--config", default=None, help="this tool's settings (default: close.yaml here)")
    ap.add_argument("--today", default=None, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("commit", help="the pass for the entities HEAD touched")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("entity", help="the pass for named entities")
    p.add_argument("paths", nargs="+")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("pending", help="what waits to be closed")
    p.add_argument("--json", action="store_true")
    p.add_argument("--threshold-days", type=int, default=None,
                   help="days a closed task may wait outside the archive (default: the linter's "
                        "thresholds.close_pending_days, else 1)")
    p = sub.add_parser("knowledge-task", help="open a knowledge-transfer task")
    p.add_argument("--source", action="append", required=True, metavar="ID")
    p.add_argument("--why", required=True)
    args = ap.parse_args(argv)
    if args.command in ("commit", "entity"):
        # A hook inherits the index of the commit that ran it; this tool means the real one.
        os.environ.pop("GIT_INDEX_FILE", None)
    if args.command == "commit" and early_stand_down(args):
        # Before anything is loaded: a rebase replays every commit through this hook, and a
        # replayed commit may come from a tree that does not hold the settings yet.
        return 0
    try:
        ctx = make_ctx(args)
    except regen.ContractExit as exc:
        # A contract in a shape the tools do not know: a failed pass, code 2 — but never a
        # failed commit, which this pass follows.
        print(f"close: cannot start — {exc}", file=sys.stderr)
        return 0 if args.command == "commit" else 2
    except (SystemExit, OSError, KeyError, yaml.YAMLError, GitError) as exc:
        print(f"close: cannot start — {exc}", file=sys.stderr)
        return 0 if args.command == "commit" else 1
    handlers = {"commit": cmd_commit, "entity": cmd_entity, "pending": cmd_pending,
                "knowledge-task": cmd_knowledge_task}
    try:
        return handlers[args.command](ctx, args)
    except GitError as exc:
        print(f"close: {exc}", file=sys.stderr)
        return 0 if args.command == "commit" else 1


if __name__ == "__main__":
    sys.exit(main())
