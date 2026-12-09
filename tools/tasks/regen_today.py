#!/usr/bin/env python3
"""
Report generator — prints the task report for one person, on demand.

Six sections, in order (a seventh, the registry findings, comes before Quiet when the
checks' settings are named — see `--checks`):
  1. Overdue        — due < today, status != done
  2. Due today      — due == today, or a window (start..due) covering today
  3. In play        — start <= today with no due date
  4. Blocked        — 🔴 rows from every status.md, plus tasks with status: blocked
  5. From outside   — task files a session in another repository has written to
  6. Quiet          — entities with no move for longer than the threshold: every commit
                      touching the entity, unless the contract's `activity` key leaves
                      merges or housekeeping commits out (`is_move`)

Sections 2 and 3 are what a task is "current" in: the window lives in the task's own
`start` and `due`, so there is no membership list to keep in step with anything. A task
with neither date is live and indexed but appears in none of the first three sections —
it comes back through the monthly pool review, not through this report, which is a plan
for the day and not a dump of the registry.

A task with `status: blocked` is excluded from sections 2 and 3: waiting on an outside
party is not work to do. It stays in section 1 when its due date has passed, though — a
missed deadline on something you are waiting for is the signal to escalate, and is
exactly what must not be swallowed.

Section 4 is what keeps the rest of them visible. It reads **two sources**: the
hand-written 🔴 rows, and the task files themselves. Without the second, a blocked task
whose entity has no matching 🔴 row appears in no section of the report at all — excluded
from 2 and 3 by the rule above, and not overdue yet. The two sources can describe the
same wait twice; that duplication is the known inconsistency between board rows and task
state, and showing it beats hiding a task nobody is tracking. A contract without the label
`report_labels.blocked_task_line` reads the 🔴 rows alone: a repository that chooses so keeps
a row on the board for every blocked task (D6). Section 5 exists only in a contract with all
three labels `external_heading`, `external_empty` and `external_line`.

Section titles come from the schema (`report_labels`), not from this file: the
report is what a human reads every morning, so its language is configuration.

Sections 1–3 are filtered to one owner (plus the schema's `shared_owner`, which is
everyone's) — without `--owner`, the person this station names in its identity file
(`station_identity.py`), and the schema's `default_owner` only where it names nobody. Sections
4–6 are not: a blocker on the other cofounder is exactly what you want to see, an entity
gone quiet belongs to nobody in particular, and a task changed from outside needs to be
noticed by whoever is about to commit — not only by its owner. They are also the only
reason the report reads anything outside the registry: a task file never knows that we
are waiting on an outside party (status.md does), nor that it has uncommitted changes
(git does).

The report is ephemeral by design: it prints to stdout and is not committed. It reads the
working directory, so it shows what is on disk right now, pushed or not.

`--checks <script>` names the repository's registry-checks script. The report asks it for
its section (`<script> section --owner <id> --today <date>`) and copies the heading and the
lines it answers with: this person's findings and the shared owner's — an uncommitted change
left lying, an open decision no task carries, a recurring series with no successor, a task
whose start passed while it stayed `todo` — and one line counting everybody else's. The
script is asked, never imported: the checks and their words are the repository's. A script that fails costs the report one line, never the
report. Without the option the report is as it was.

`--skip-staged` leaves the tasks with a stage (`stage`, D3) out of sections 1–3 and out of
the blocked tasks of section 4 — a round of decisions that handles staged tasks itself reads
the report without them. The 🔴 rows and sections 5 and 6 keep
every task.

`--json` is the public read of the report (D7): one JSON object with a `version` — the ids of
each section (null for a section the contract leaves out), those tasks in the shape of
`index_query.py --json`, the boards' 🔴 rows, Quiet and every entity's last activity counted
from the repository, with `--moves N` its last N moves, and the task files the header rules
refused. Text and JSON come from one computation (`day_lists`). `--json` with `--write`
or `--checks` is a usage error, and so is `--moves` without `--json`. Fields,
version rules and exit codes: tools/tasks/README.md.

Usage:
    tools/py <path-to>/regen_today.py [--owner <id>] [--date YYYY-MM-DD]
                                    [--silence-days N] [--write] [--skip-staged]
                                    [--checks SCRIPT] [--json [--moves N]]
                                    [--root ROOT] [--schema SCHEMA]
"""

import argparse
import io
import json
import re
import subprocess
import sys
import threading
from contextlib import redirect_stderr
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Imported as a module, not as `from regen import LAYOUT, ...`: those names are
# bound by regen.configure() at run time, and a from-import would freeze whatever
# they held at import time — which is nothing.
import board_rows  # noqa: E402
import regen  # noqa: E402
import station_identity  # noqa: E402
from regen import (  # noqa: E402  — functions read the module globals when called
    STATUS_ICON,
    collect_tasks,
    link_from,
    manual_part,
    rel,
    sort_key,
)

DEFAULT_SILENCE_DAYS = 30
# How long the registry-checks script may take before the report gives up on its section.
CHECKS_TIMEOUT = 120
# The version of the `--json` read: an added field keeps it, a field taken away or given another
# meaning raises it (tools/tasks/README.md); test_regen_today.py pins the keys.
JSON_VERSION = 1
# Options of the text report the public read refuses: it writes nothing and asks no other script.
NOT_WITH_JSON = ("write", "checks")
# Heading of the findings section when the script could not answer at all — its own words
# come from the script, which has none to give in that case.
CHECKS_FALLBACK_HEADING = "Registry findings"
# A commit's first line in the shape `<type>(<scope>[,<scope>]): …`, `!` allowed after the type
# or after the parentheses. Only the scopes are read (commit_scopes).
SUBJECT_SCOPES_RE = re.compile(r"^[A-Za-z]+!?\(([^)]*)\)!?:")
# How long reading one entity's history may take before the measure gives up on that entity.
GIT_LOG_TIMEOUT = 30


def today_file() -> Path:
    return regen.today_file()


def task_line(task: dict) -> str:
    L = regen.SCHEMA["report_labels"]
    href = link_from(today_file(), task["path"])
    due = L["task_due"].format(due=task["due"]) if task.get("due") else L["task_no_due"]
    # The start date is printed only when it is set: on a task that carries a due date it
    # answers "since when has this been open", which a plan for the day needs, and on one
    # without a due date it is the only thing saying the task was ever picked up.
    dates = due
    if task.get("start"):
        dates = f"{L['task_start'].format(start=task['start'])}, {due}"
    return (
        f"- {STATUS_ICON[task['status']]} `{task['id']}` **{task['entity']}** "
        f"· [{task['title']}]({href}) "
        f"— {regen.OWNER_LABEL.get(task['owner'], task['owner'])}, {task['priority']}, {dates}"
    )


def uncommitted_paths() -> set[Path]:
    """Files git reports as changed in the working directory, resolved to absolute paths.

    This is how a change made from another repository becomes visible. That session
    writes and stops — it never commits, because several sessions work here at once and
    a commit from a process blind to the working directory would sweep up somebody
    else's staged work.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=regen.REPO_ROOT,
            capture_output=True,
            text=True, encoding="utf-8",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    out = set()
    for line in result.stdout.splitlines():
        if len(line) < 4:
            continue
        path = line[3:]
        # A rename is reported as `old -> new`; only the destination exists on disk.
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        out.add((regen.REPO_ROOT / path.strip().strip('"')).resolve())
    return out


def touched_from_outside(tasks: list[dict]) -> list[dict]:
    changed = uncommitted_paths()
    return [t for t in tasks if t["path"].resolve() in changed]


def external_section_on() -> bool:
    """The contract carries the labels of the section of tasks touched from outside — all of them;
    configure() refuses a contract with some (D6)."""
    labels = regen.SCHEMA.get("report_labels") or {}
    return all(key in labels for key in regen.OPTIONAL_REPORT_SECTIONS["external"])


def blocked_task_line_on() -> bool:
    """The contract carries the line of a blocked task; without it the blocked section reads only
    the boards' 🔴 rows (D6)."""
    return regen.BLOCKED_TASK_LABEL in (regen.SCHEMA.get("report_labels") or {})


def blocked_task_list(tasks: list[dict]) -> list[dict]:
    """Every task carrying `status: blocked`, by entity and id.

    Unfiltered by owner, like the rest of this section: a colleague's blocker is exactly
    what the person about to plan their day needs to see.
    """
    return [t for t in sorted(tasks, key=lambda x: (x["entity"].lower(), str(x["id"])))
            if t.get("status") == "blocked"]


def blocked_task_text(t: dict) -> str:
    L = regen.SCHEMA["report_labels"]
    return L[regen.BLOCKED_TASK_LABEL].format(
        entity=t["entity"],
        id=t["id"],
        title=t["title"],
        waiting_on=L["blocked_waiting_on"],
        who=str(t.get("blocked_by") or L["blocked_unnamed"]).strip(),
    )


def blocked_tasks(tasks: list[dict]) -> list[str]:
    """Rendered lines for every task carrying `status: blocked` — none when the contract has no
    line for them."""
    if not blocked_task_line_on():
        return []
    return [blocked_task_text(t) for t in blocked_task_list(tasks)]


def board_blocks() -> list[dict]:
    """Every 🔴 row in the hand-written part of a status.md: {status_file, entity, topic,
    waiting_on}, `waiting_on` None when the row names no party.

    With the contract's `status_columns` (D6) a row is read by the one rule of board_rows —
    the mark in the state cell, the topic and the party from the cells it names — and both are
    cut to `status_cell_max_chars`. Without it, as the report always read it: a 🔴 anywhere in
    the row, the topic from cell 1, the party from cell 2, nothing cut."""
    columns = regen.SCHEMA.get("status_columns")
    limit = regen.SCHEMA.get("status_cell_max_chars") or 0
    out = []
    files = [f for base in regen.search_bases() if base.is_dir() for f in base.rglob("status.md")]
    for status_file in sorted(files, key=lambda f: f.as_posix()):
        entity = status_file.parent.name
        for line in manual_part(status_file.read_text(encoding="utf-8")):
            stripped = line.strip()
            if columns:
                found = board_rows.blocked_row(stripped, columns)
                if found is None:
                    continue
                topic, party = (board_rows.cut(cell, limit) for cell in found)
            else:
                if not stripped.startswith("|") or "🔴" not in stripped:
                    continue
                cells = [c.strip() for c in stripped.strip("|").split("|")]
                if len(cells) < 2 or not cells[1]:
                    continue
                topic, party = cells[1], cells[2] if len(cells) > 2 else ""
            out.append({"status_file": status_file, "entity": entity, "topic": topic,
                        "waiting_on": party if party not in ("", "—") else None})
    return out


def blocked_rows(blocks: list[dict] | None = None) -> list[tuple[str, str]]:
    """(entity, row text) for every 🔴 row in the hand-written part of a status.md — the rows of
    `board_blocks()`, or of the `blocks` given, as the report prints them."""
    L = regen.SCHEMA["report_labels"]
    return [(b["entity"], f"{b['topic']} — {L['blocked_waiting_on']}: {b['waiting_on'] or L['blocked_unnamed']}")
            for b in (board_blocks() if blocks is None else blocks)]


def commit_scopes(subject: str) -> list[str] | None:
    """The scopes in the parentheses of a commit's first line — `docs(acme,sys): …` gives
    `["acme", "sys"]`, each trimmed, an empty one dropped — or None when the line is not in that
    shape. The lines below the first are never read: a body line `chore(sys): …` says nothing
    about the commit it stands in."""
    first = subject.split("\n", 1)[0].rstrip("\r")
    match = SUBJECT_SCOPES_RE.match(first)
    if match is None:
        return None
    return [scope.strip() for scope in match.group(1).split(",") if scope.strip()]


def is_move(parent_count: int, subject: str, activity: dict | None) -> bool:
    """Whether a commit counts as work on the entities it touches — the rule of the contract's
    `activity` key (`activity_rule()`). Without the key (None) every commit is a move, as it
    always was. With it a commit is no move when `skip_merges` is true and it has more than one
    parent, or when the scopes of its first line hold one of `housekeeping_scopes` — beside the
    entity's own scope too (`feat(acme,sys): …`): the housekeeping scope says the commit is
    housekeeping, whatever else it touches. Scopes are compared exactly, after trimming."""
    if activity is None:
        return True
    if activity.get("skip_merges") and parent_count > 1:
        return False
    housekeeping = {str(scope).strip() for scope in activity.get("housekeeping_scopes") or ()}
    return not housekeeping.intersection(commit_scopes(subject) or ())


def activity_rule() -> dict | None:
    """The contract's `activity` key, or None when it is absent or null. An empty mapping is a key:
    every commit is a move under it, but the history is read the way the key reads it."""
    return (getattr(regen, "SCHEMA", None) or {}).get("activity")


def _log_entry(line: str) -> tuple[date, str] | None:
    """(date, subject) of one `%cs<TAB>%s` line of git log, or None for a line that is not one."""
    stamp, _, subject = line.rstrip("\r\n").partition("\t")
    try:
        return date.fromisoformat(stamp), subject
    except ValueError:
        return None


def _git_log(*args: str) -> list[tuple[date, str]]:
    """The entries of a `git log --format=%cs%x09%s` run in one go — empty when git cannot say."""
    try:
        result = subprocess.run(["git", "log", "--format=%cs%x09%s", *args], cwd=regen.REPO_ROOT,
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=GIT_LOG_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    return [entry for entry in map(_log_entry, result.stdout.splitlines()) if entry]


def _moves(path: Path, limit: int, exclude: tuple[Path, ...]) -> tuple[list[tuple[date, str]], date | None]:
    """(the newest `limit` moves of `path`, newest first; the date of the oldest commit of `path`
    when its history ran out before `limit` moves were found, else None).

    Without the `activity` key: the last `limit` commits, as `git log -n` gives them. With it the
    history is read as a stream, newest first, and git is stopped at the `limit`-th move — an
    entity whose last commits are housekeeping is read only as far back as its last move. With
    `skip_merges` git leaves the merges out itself (`--no-merges`), so every commit read has one
    parent at most; without it the parent count decides nothing. A history git cannot give in
    GIT_LOG_TIMEOUT counts as none, as it did before the rule."""
    if limit < 1:
        return [], None
    spec = [str(path)] + [f":(exclude){p}" for p in exclude]
    activity = activity_rule()
    if activity is None:
        return _git_log(f"-n{limit}", "--", *spec), None
    skip_merges = bool(activity.get("skip_merges"))
    command = ["git", "log", *(["--no-merges"] if skip_merges else []), "--format=%cs%x09%s", "--", *spec]
    try:
        proc = subprocess.Popen(command, cwd=regen.REPO_ROOT, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    except OSError:
        return [], None
    timed_out = threading.Event()

    def stop() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(GIT_LOG_TIMEOUT, stop)
    timer.daemon = True
    moves: list[tuple[date, str]] = []
    oldest: date | None = None
    ended = False  # the output read to its end, neither stopped at the limit nor by an exception
    timer.start()
    try:
        for line in proc.stdout:
            entry = _log_entry(line)
            if entry is None:
                continue
            oldest = entry[0] if oldest is None else min(oldest, entry[0])
            if is_move(1, entry[1], activity):
                moves.append(entry)
                if len(moves) == limit:
                    break
        else:
            ended = True
    finally:
        timer.cancel()
        if ended:
            # git has closed its output but may not have exited yet: it is waited for, not
            # killed — a kill here would turn a history shorter than `limit` into none.
            proc.stdout.close()
            try:
                proc.wait(timeout=GIT_LOG_TIMEOUT)
            except subprocess.TimeoutExpired:
                timed_out.set()
                proc.kill()
                proc.wait()
        else:
            # Stopped at the limit or by an exception, git may still be writing: it is stopped
            # and waited for, so no process keeps the repository as its working directory once
            # the answer is given.
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()
            proc.wait()
    if len(moves) == limit:
        return moves, None
    if timed_out.is_set() or proc.returncode != 0:
        return [], None
    if oldest is None and skip_merges:
        # Nothing but merges touched the path, or nothing at all: its oldest commit is asked for
        # with the merges in.
        everything = _git_log("--", *spec)
        oldest = min(day for day, _ in everything) if everything else None
    return moves, oldest


def entity_moves(path: Path, limit: int, exclude: tuple[Path, ...] = ()) -> list[tuple[date, str]]:
    """The newest `limit` moves (is_move) of `path` as (date, subject), newest first, leaving out
    the subtrees in `exclude` — without the contract's `activity` key, its last `limit` commits.
    Fewer when the history holds fewer; none when no commit of it is a move."""
    return _moves(path, limit, exclude)[0]


def last_commit_date(path: Path, exclude: tuple[Path, ...] = ()) -> date | None:
    """Date of the last move (is_move) touching `path`, leaving out the subtrees in `exclude` — the
    newest commit, as before, when the contract has no `activity` key. A path none of whose commits
    is a move takes the date of its oldest commit, so it stays on the quiet list instead of
    dropping off it; None when no commit touched it."""
    moves, oldest = _moves(path, 1, exclude)
    return moves[0][0] if moves else oldest


def own_activity_exclusions(entity: Path) -> tuple[Path, ...]:
    """What an entity's own activity leaves out: the entities nested in it — a department's projects
    and collections — and the indexes of the containers that lie in it, outside those. A department's
    own `_index.md` lists its projects, and the pre-commit hook rewrites a project's row there whenever
    the project is touched (tools/tasks/activity.py); counted, that row would keep the department off
    the quiet list on its projects' account — the very thing the nested entities are left out for."""
    nested = list(regen.LAYOUT.nested_entities(entity))
    base = entity.resolve()
    inside = [n.resolve() for n in nested]
    indexes = []
    for container in regen.LAYOUT.containers():
        index = container.index.resolve()
        if base in index.parents and not any(n == index or n in index.parents for n in inside):
            indexes.append(container.index)
    return tuple(nested + indexes)


def own_activity(entity: Path) -> date | None:
    """The date of the entity's own last move (last_commit_date) — the one measure of its last
    activity: the quiet list here and the date column of the scope indexes
    (tools/tasks/activity.py)."""
    return last_commit_date(entity, own_activity_exclusions(entity))


def entity_ages(today: date) -> list[tuple[str, int]]:
    """(entity, days since its last move), oldest first — a department and each of its
    projects measured separately.

    A department's own activity leaves its projects and collections out: one busy
    project would otherwise keep a department nobody has touched off the quiet list, and
    the list exists to catch exactly that. An entity no commit has touched yet is left
    out: it has no age to report.

    The one measure of how long an entity has been quiet (`own_activity`). The Quiet section
    filters it by a threshold; the date column of the scope indexes is the same measure again.
    """
    out = [(entity.name, (today - last).days) for entity, last in entity_activity() if last is not None]
    return sorted(out, key=lambda x: -x[1])


def entity_activity() -> list[tuple[Path, date | None]]:
    """(entity folder, its own last move — `own_activity`) for every folder entity, None for one
    no commit touched: what entity_ages and the public read's Quiet and entities are read from."""
    return [(entity, own_activity(entity)) for entity in regen.LAYOUT.folder_entities()]


def silent_entities(today: date, threshold: int) -> list[tuple[str, int]]:
    """Entities with no move for longer than the threshold."""
    return [(name, age) for name, age in entity_ages(today) if age > threshold]


def owned(all_tasks: list[dict], owner: str) -> list[dict]:
    """The live tasks one person's report is about: theirs, plus every shared task."""
    tasks = [t for t in all_tasks if t.get("status") in regen.LIVE_STATUSES]
    if owner != "all":
        # The shared owner belongs to everybody, so it shows up in every person's report.
        # Read from the contract, never hardcoded: the id differs per repository, and a
        # literal here would quietly drop the shared tasks in all the others.
        shared = regen.SCHEMA.get("shared_owner")
        keep = {owner} | ({shared} if shared else set())
        tasks = [t for t in tasks if t.get("owner") in keep]
    return tasks


def staged(task: dict) -> bool:
    """The task carries a stage (D3): a `stage` that is not empty."""
    return str(task.get("stage") or "").strip() != ""


def unstaged(tasks: list[dict]) -> list[dict]:
    """The tasks without a stage — what `--skip-staged` leaves in the task sections. Applied
    outside `partition`, which keeps counting the staged ones."""
    return [t for t in tasks if not staged(t)]


def current_without_start() -> bool:
    """The contract's `due_without_start` (D6) is `current`: a task with a due date ahead and no
    start is due today at once, not on its day. Any other value — the key absent, `waits`, or one
    the contract check refuses — is the default, the task waits."""
    return (regen.SCHEMA or {}).get("due_without_start") == "current"


def partition(tasks: list[dict], today: date) -> tuple[list[dict], list[dict], list[dict]]:
    """(overdue, due today, in play) — the three sections a task can be current in.

    One function, because several readers count from it: this report prints the lists and the
    public reads give each task its window. Two definitions would let them disagree about how
    many tasks are past due. A mirror of it elsewhere is held to the same table
    of cases.
    """
    iso = today.isoformat()
    current = current_without_start()
    overdue, due_today, in_play = [], [], []
    for t in sorted(tasks, key=sort_key):
        due = str(t.get("due") or "")
        start = str(t.get("start") or "")
        if due and due < iso:
            overdue.append(t)
            continue
        # Everything below is "work for today", which a task waiting on somebody else is
        # not. The overdue section above deliberately sits before this line.
        if t.get("status") == "blocked":
            continue
        if due:
            # Inside the window, or due exactly today. A due date still in the future with
            # no start means the task has not been picked up yet, so it waits — unless the
            # contract says such a task is current at once.
            if due == iso or (start and start <= iso) or (not start and current):
                due_today.append(t)
        elif start and start <= iso:
            in_play.append(t)
    return overdue, due_today, in_play


# --- the public reads (D7): one shape of a task for `index_query.py --json` and `--json` here ---

# The classes `partition` gives, in its order — a task's `window` in the public reads.
WINDOWS = ("overdue", "due_today", "in_play")
# What collect_tasks adds to a task's header; the public reads give them as their own fields.
SYNTHETIC_KEYS = ("path", "entity", "status_file", "tasks_dir")


def window_map(tasks: list[dict], today: date) -> dict[Path, str]:
    """Task file → its window (WINDOWS) on `today`, for every live task among `tasks` that falls
    in one. Counted by `partition` over the live tasks whatever the owner or `--skip-staged`, so
    one task has one window in both public reads; a `done` task has none, though `partition`
    alone would call a past due date overdue."""
    live = [t for t in tasks if t.get("status") in regen.LIVE_STATUSES]
    found = {}
    for name, part in zip(WINDOWS, partition(live, today)):
        for t in part:
            found[t["path"]] = name
    return found


def json_value(value):
    """A header value as JSON holds it: a date as ISO text, inside lists and mappings too."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_value(v) for v in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def public_task(task: dict, windows: dict[Path, str]) -> dict:
    """One task in the shape of the public reads: its state as a word, its paths from the
    repository root, its window (`window_map`), and every header field as the parser read it.
    A task of the registry, outside every entity, has no entity, no entity path and no board;
    a board that does not exist is null."""
    board = task.get("status_file")
    return {
        "id": str(task["id"]),
        "title": str(task["title"]),
        "status": str(task["status"]),
        "owner": str(task["owner"]),
        "priority": str(task["priority"]),
        "entity": None if board is None else str(task["entity"]),
        "entity_path": None if board is None else rel(task["tasks_dir"].parent),
        "path": rel(task["path"]),
        "status_file": rel(board) if board is not None and board.is_file() else None,
        "window": windows.get(task["path"]),
        # The contract's private key of field validators lives in the contract, not in a header;
        # left out by name all the same, so no public read can carry it.
        "header": {k: json_value(v) for k, v in task.items()
                   if k not in SYNTHETIC_KEYS and k != regen.task_header.VALIDATORS_KEY},
    }


def public_rejected(rejected: list[tuple[Path, str]]) -> list[dict]:
    """The pairs collect_tasks(rejected=...) gathered, as the public reads give them."""
    return [{"path": rel(path), "problem": str(problem)} for path, problem in rejected]




def checks_section(script: str, owner: str, today: date, schema: str | None) -> tuple[str, list[str]]:
    """(heading, lines) of the registry findings section, as the checks script renders them —
    or the fallback heading and one line saying why there is no answer."""
    path = Path(script)
    if not path.is_absolute():
        path = regen.REPO_ROOT / path
    if not path.is_file():
        return CHECKS_FALLBACK_HEADING, [f"- [!] {script}: no such file"]
    command = [sys.executable, str(path), "section", "--owner", owner, "--today", today.isoformat(),
               "--root", str(regen.REPO_ROOT)]
    if schema:
        command += ["--schema", schema]
    try:
        done = subprocess.run(command, cwd=regen.REPO_ROOT, capture_output=True, text=True,
                              encoding="utf-8", timeout=CHECKS_TIMEOUT)
    except subprocess.TimeoutExpired:
        return CHECKS_FALLBACK_HEADING, [f"- [!] {script}: no answer within {CHECKS_TIMEOUT} s"]
    except OSError as exc:
        return CHECKS_FALLBACK_HEADING, [f"- [!] {script}: {exc}"]
    if done.returncode != 0:
        tail = (done.stderr or done.stdout).strip().splitlines()
        return CHECKS_FALLBACK_HEADING, [f"- [!] {script}: {tail[-1] if tail else done.returncode}"]
    try:
        blob = json.loads(done.stdout)
        heading, lines = str(blob["heading"]), [str(line) for line in blob["lines"]]
    except (ValueError, KeyError, TypeError):
        return CHECKS_FALLBACK_HEADING, [f"- [!] {script}: the answer is not a section"]
    return heading, lines


def day_lists(today: date, owner: str, skip_staged: bool = False,
              rejected: list | None = None) -> dict:
    """The one computation of the report's task sections and boards, which the text report and
    the public read (`--json`) both render: {all, overdue, due_today, in_play, blocks,
    blocked_tasks, external}. `blocked_tasks` is None without the contract's
    `blocked_task_line`, `external` None without the `external_*` labels (D6). `skip_staged`
    leaves the tasks with a stage out of the task sections — overdue, due today, in play and the
    blocked tasks; the boards and the tasks touched from outside keep everything. `rejected`
    goes to collect_tasks."""
    # Collected once, unfiltered: sections 4-6 report on the whole repository, not on
    # the slice belonging to one person.
    all_tasks = collect_tasks(rejected=rejected)
    listed = unstaged(all_tasks) if skip_staged else all_tasks
    overdue, due_today, in_play = partition(owned(listed, owner), today)
    return {
        "all": all_tasks,
        "overdue": overdue,
        "due_today": due_today,
        "in_play": in_play,
        "blocks": board_blocks(),
        "blocked_tasks": blocked_task_list(listed) if blocked_task_line_on() else None,
        "external": touched_from_outside(all_tasks) if external_section_on() else None,
    }


def render(today: date, threshold: int | None, owner: str,
           checks: tuple[str, str | None] | None = None,
           skip_staged: bool = False) -> str:
    """The report. `threshold` is the Quiet section's, in days — None means the default.
    `checks` is (the registry-checks script, the contract path to hand it), or None when no
    script was named. `skip_staged` as in day_lists."""
    day = day_lists(today, owner, skip_staged)
    overdue, due_today, in_play = day["overdue"], day["due_today"], day["in_play"]

    L = regen.SCHEMA["report_labels"]
    who = L["everyone"] if owner == "all" else regen.OWNER_LABEL.get(owner, owner)
    lines = [
        f"# {L['title'].format(who=who)}",
        "",
        L["subtitle"].format(date=today.isoformat()),
        "",
    ]

    def section(title: str, items: list[str], empty: str) -> None:
        lines.append(f"## {title}")
        lines.append("")
        lines.extend(items if items else [empty])
        lines.append("")


    section(L["overdue_heading"], [task_line(t) for t in overdue], L["overdue_empty"])
    section(L["today_heading"], [task_line(t) for t in due_today], L["today_empty"])

    section(
        L["inplay_heading"],
        [task_line(t) for t in in_play],
        L["inplay_empty"],
    )

    section(
        L["blocked_heading"],
        [f"- **{entity}** · {row}" for entity, row in blocked_rows(day["blocks"])]
        + [blocked_task_text(t) for t in day["blocked_tasks"] or []],
        L["blocked_empty"],
    )

    if day["external"] is not None:
        section(
            L["external_heading"],
            [
                L["external_line"].format(
                    id=t["id"],
                    title=t["title"],
                    status=f"{STATUS_ICON[t['status']]} {t['status']}",
                )
                for t in day["external"]
            ],
            L["external_empty"],
        )

    # Registry findings: the script's own section, copied.
    if checks is not None:
        heading, items = checks_section(checks[0], owner, today, checks[1])
        section(heading, items, "")

    # Quiet: counted here.
    days = DEFAULT_SILENCE_DAYS if threshold is None else threshold
    silent = silent_entities(today, days)
    section(
        L["silence_heading"].format(days=days),
        [L["silence_line"].format(name=name, age=age) for name, age in silent],
        L["silence_empty"],
    )

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines.append(L["footer"].format(stamp=stamp))
    return "\n".join(lines) + "\n"


def public_report(today: date, threshold: int | None, owner: str, skip_staged: bool = False,
                  moves: int = 0) -> dict:
    """The `--json` object (D7): the report's sections as task ids over the same computation as
    the text (day_lists), the tasks of those sections in the shape of the registry read
    (public_task), the boards' 🔴 rows, Quiet and every folder entity's last activity counted
    from the repository — never from the heartbeat — with its last `moves` moves, newest first,
    and the files the header rules refused."""
    rejected: list = []
    # The header problems go into `rejected`; printed as well, they would only repeat it.
    with redirect_stderr(io.StringIO()):
        day = day_lists(today, owner, skip_staged, rejected)
    windows = window_map(day["all"], today)
    sections = {
        "overdue": day["overdue"],
        "due_today": day["due_today"],
        "in_play": day["in_play"],
        "blocked_tasks": day["blocked_tasks"],
        "external": day["external"],
    }
    days = DEFAULT_SILENCE_DAYS if threshold is None else threshold
    entities, quiet = [], []
    for entity, last in entity_activity():
        found = entity_moves(entity, moves, own_activity_exclusions(entity)) if moves > 0 else []
        entities.append({"entity": entity.name, "path": rel(entity),
                         "last_activity": last.isoformat() if last else None,
                         "moves": [{"date": d.isoformat(), "subject": s} for d, s in found]})
        if last is not None and (today - last).days > days:
            quiet.append({"entity": entity.name, "path": rel(entity), "days": (today - last).days})
    return {
        "version": JSON_VERSION,
        "date": today.isoformat(),
        "owner": owner,
        "threshold": days,
        "sections": {key: None if tasks is None else [str(t["id"]) for t in tasks]
                     for key, tasks in sections.items()},
        "tasks": {str(t["id"]): public_task(t, windows)
                  for tasks in sections.values() if tasks for t in tasks},
        "boards": [{"status_file": rel(b["status_file"]), "entity": b["entity"], "topic": b["topic"],
                    "waiting_on": b["waiting_on"]} for b in day["blocks"]],
        # Oldest first, as the text's Quiet section lists them (entity_ages).
        "quiet": sorted(quiet, key=lambda q: -q["days"]),
        "entities": entities,
        "rejected": public_rejected(rejected),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the task report for one person.")
    # No `choices=` and no literal default: the owner list is the contract's, not the
    # generator's. Validated against it below, once the contract is loaded.
    parser.add_argument(
        "--owner",
        default=None,
        help="whose report to build, or `all`; shared tasks always come along "
             "(default: the person this station names in its identity file, else "
             "`default_owner` from the schema, else `all`)",
    )
    parser.add_argument("--date", help="report date, ISO YYYY-MM-DD (default: today)")
    parser.add_argument("--silence-days", type=int, default=None,
                        help=f"threshold of the Quiet section, in days (default: {DEFAULT_SILENCE_DAYS})")
    parser.add_argument("--checks", default=None, metavar="SCRIPT",
                        help="the repository's registry-checks script; the report then lists "
                             "this person's registry findings before the Quiet section")
    parser.add_argument("--skip-staged", action="store_true",
                        help="leave the tasks with a stage out of the task sections (overdue, "
                             "due today, in play, blocked tasks); the boards and Quiet keep them")
    parser.add_argument("--write", action="store_true",
                        help="also write _today.md to tools/tasks/.state/ (gitignored, for diffing)")
    parser.add_argument("--json", action="store_true",
                        help="the public read: one JSON object with a version (tools/tasks/README.md)")
    parser.add_argument("--moves", type=int, default=None, metavar="N",
                        help="with --json: the last N moves of every entity, newest first")
    parser.add_argument("--root", default=None,
                        help="repository root (default: git toplevel, else cwd)")
    parser.add_argument("--schema", default=None,
                        help="path to schema.yaml (default: the one next to this script)")
    args = parser.parse_args()
    if args.date is not None:
        try:
            date.fromisoformat(args.date)
        except ValueError:
            parser.error(f"--date {args.date!r} is not a date (YYYY-MM-DD)")
    # Settled before anything is read or written: a refused combination leaves no file behind.
    if args.json:
        for name in NOT_WITH_JSON:
            if getattr(args, name):
                parser.error(f"--json cannot be combined with --{name}")
    if args.moves is not None:
        if not args.json:
            parser.error("--moves needs --json: the moves of an entity are a field of the public read")
        if args.moves < 0:
            parser.error(f"--moves {args.moves}: a number of moves is 0 or more")

    # A contract the tools cannot use stops the report with code 2 and its reason — the shape
    # of a key (configure) or a field validator at the first header judged (render).
    try:
        return report(parser, args)
    except regen.ContractExit as exc:
        print(exc.reason, file=sys.stderr)
        return 2
    except regen.task_header.ContractError as exc:
        print(f"[!] the task contract cannot be used — no report: {exc}", file=sys.stderr)
        return 2
    except SystemExit as exc:
        # configure() refuses some contracts with a plain SystemExit carrying the reason (a
        # missing report label, a placeholder it does not fill). The public read gives every
        # contract error code 2 (D7); the text report stops as it always did, with code 1. A
        # numeric code — a usage error of argparse — passes through either way.
        if args.json and isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 2
        raise


def report(parser, args) -> int:
    """main() past its arguments."""
    regen.configure(args.root, args.schema)

    # The contract's default_owner is one person for every station; the report of whoever
    # typed `/today` on this one is the station's person. A station naming an id the
    # contract does not know stops here with the file named, rather than quietly building
    # the default owner's report under somebody else's prompt.
    try:
        owner, _source = station_identity.resolve_owner(args.owner, regen.SCHEMA,
                                                        regen.REPO_ROOT)
    except station_identity.StationError as exc:
        parser.error(str(exc))
    owner = owner or "all"
    allowed = list(regen.OWNERS) + ["all"]
    if owner not in allowed:
        parser.error(f"--owner {owner!r} is not one of {allowed}")

    # Windows consoles default to a legacy codepage that cannot encode ⚪/🟡 — the report
    # would die on its own status icons. Same guard as tools/context-lint/lint.py.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    today = date.fromisoformat(args.date) if args.date else date.today()
    if args.json:
        # Built whole before anything is printed: a contract refused half-way (a field validator
        # at the first header) leaves standard output empty.
        blob = public_report(today, args.silence_days, owner, args.skip_staged, args.moves or 0)
        print(json.dumps(blob))
        return 0

    checks = None
    if args.checks:
        # The script reads the contract the report reads, whatever directory it runs in.
        checks = (args.checks, str(Path(args.schema).resolve()) if args.schema else None)

    content = render(today, args.silence_days, owner, checks, args.skip_staged)

    print(content)
    if args.write:
        today_file().parent.mkdir(parents=True, exist_ok=True)
        today_file().write_text(content, encoding="utf-8")
        try:
            shown = rel(today_file())
        except ValueError:  # a repository root the tool does not lie in
            shown = str(today_file())
        print(regen.SCHEMA["report_labels"]["written_to"].format(path=shown), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
