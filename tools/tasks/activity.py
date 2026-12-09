#!/usr/bin/env python3
"""activity — the date of last activity in the scope indexes, from git.

A scope's `_index.md` lists one row per entity with the date of its last activity (the rules core,
*Status Protocol* → "Separation of roles"). That date is a fact git already holds — the newest commit
that touched the entity — and the quiet list of the daily report and the heartbeat counts it from git
(`regen_today.own_activity`, the one measure). Written by hand it was a second copy and drifted:
13.10, eight of ten project rows and two of four department rows were behind git (row 35 of the
list of gaps after the build). So the column is now derived from git, never typed:

  - `stage` — the pre-commit hook (`stage_activity_dates` in tools/hooks/foundation/pre-commit): for every entity the commit
    touches, its row in its container's index gets the commit's date, in the index as the commit
    holds it, staged with the commit; the working tree's row is set the same for the eye. Nothing
    else in the index changes, and somebody's uncommitted edit of the file stays out of the commit.
    The hook runs before git has the commit's message, so the stamp presumes the commit is a move.
    With the contract's `activity` key it is withheld where the script knows there is no move: a
    merge ending in a commit (MERGE_HEAD) when `skip_merges` is true, and a commit of the
    foundation's own tools (CLOSE_PASS_ACTIVE set). The column is a cache of the rule of a move.
  - `check` — after the fact: every row whose date differs from git, one line each, exit 1 when
    there is one (a commit made without the hook, a rebase, a synchronisation's merge; with the
    `activity` key also a housekeeping commit made by hand, or a commit of the foundation's tools
    whose subject carries no housekeeping scope).
  - `write` — recompute every row of the working tree from git; a file with uncommitted changes of
    other work is left alone and named. `--dry-run` writes nothing.

Which rows: a Markdown table whose header has a column named in ACTIVITY_HEADINGS, in the index file
of a container of the entity layout (tools/tasks/layout.py); the row's entity is where the link in its
first cell leads — a folder entity of that container, or a file entity. A row with no link, or a link
to no entity, is left as it is. "Activity" is the entity's own last move (`regen_today.own_activity`):
a department's projects and collections, and the indexes of the containers inside it, are left out, so
the row this script rewrites in a department's `_index.md` never counts as the department's activity;
and with the contract's `activity` key merges or housekeeping commits are no move (`regen_today.is_move`).

    tools/py tools/tasks/activity.py --schema tools/tasks/schema.yaml check
    tools/py tools/tasks/activity.py --schema tools/tasks/schema.yaml write [--dry-run]
    tools/py tools/tasks/activity.py --schema tools/tasks/schema.yaml stage [--date YYYY-MM-DD]

Exit codes: 0 — in step, written, or staged (a failure of `stage` is said on stderr and never
blocks the commit); 1 — `check` found a row out of step; 2 — cannot run.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import regen  # noqa: E402 — the layout, the git helpers and the staging through a scratch index
import regen_today  # noqa: E402 — the one measure of an entity's last activity

# The names of the column, compared without case — the template's English and this deployment's Polish.
ACTIVITY_HEADINGS = ("ostatnia aktywność", "last activity")
NO_DATE = "—"
SEPARATOR = re.compile(r"^\|\s*:?-{3,}")
LINK = re.compile(r"\]\(([^)\s]+)\)")


@dataclass
class Row:
    index: str          # the index file, from the root
    line: int           # 0-based line number in that file
    column: int         # which cell holds the date
    entity: Path        # absolute path of the entity the row names
    cell: str           # the date as written


def pipes(line: str) -> list[int]:
    """Positions of the unescaped `|` of a table row."""
    out, escaped = [], False
    for i, ch in enumerate(line):
        if ch == "|" and not escaped:
            out.append(i)
        escaped = ch == "\\" and not escaped
    return out


def cells(line: str) -> list[str]:
    at = pipes(line)
    return [line[a + 1:b].strip() for a, b in zip(at, at[1:])]


def with_cell(line: str, column: int, value: str) -> str:
    at = pipes(line)
    return f"{line[:at[column] + 1]} {value} {line[at[column + 1]:]}"


def containers_by_index() -> dict[str, list]:
    out: dict[str, list] = {}
    for c in regen.LAYOUT.containers():
        out.setdefault(regen.rel(c.index), []).append(c)
    return out


def entity_of_link(index: Path, target: str, containers: list) -> Path | None:
    """The entity a row's link leads to: a child of one of the containers this index lists."""
    target = target.split("#", 1)[0]
    if not target or "://" in target:
        return None
    path = Path(os.path.normpath(index.parent / target))
    for c in containers:
        base = Path(os.path.normpath(c.path))
        if c.shape == "file":
            if path.parent == base and path.suffix == ".md" and path.name != "_index.md":
                return path
            continue
        try:
            parts = path.relative_to(base).parts
        except ValueError:
            continue
        if parts and (base / parts[0]).is_dir():
            return base / parts[0]
    return None


def rows_of(index_rel: str, text: str, containers: list) -> list[Row]:
    lines = text.split("\n")
    out, i = [], 0
    while i < len(lines) - 1:
        head = lines[i]
        if head.lstrip().startswith("|") and SEPARATOR.match(lines[i + 1].lstrip()):
            names = [c.lower() for c in cells(head)]
            column = next((k for k, name in enumerate(names) if name in ACTIVITY_HEADINGS), None)
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                row = cells(lines[j])
                if column is not None and len(row) > column:
                    link = LINK.search(row[0])
                    entity = entity_of_link(regen.REPO_ROOT / index_rel, link.group(1), containers) if link else None
                    if entity is not None:
                        out.append(Row(index_rel, j, column, entity, row[column]))
                j += 1
            i = j
        else:
            i += 1
    return out


def git_date(entity: Path) -> str:
    """The entity's last activity as git counts it — the measure of the quiet list, by the rule of a move."""
    found = (regen_today.last_commit_date(entity) if entity.suffix == ".md"
             else regen_today.own_activity(entity))
    return found.isoformat() if found else NO_DATE


def rewrite(text: str, changes: dict[int, tuple[int, str]]) -> str:
    lines = text.split("\n")
    for line, (column, value) in changes.items():
        lines[line] = with_cell(lines[line], column, value)
    return "\n".join(lines)


# --- check / write --------------------------------------------------------------------------

def out_of_step() -> dict[str, list[tuple[Row, str]]]:
    found: dict[str, list[tuple[Row, str]]] = {}
    for index_rel, containers in containers_by_index().items():
        path = regen.REPO_ROOT / index_rel
        if not path.is_file():
            continue
        for row in rows_of(index_rel, path.read_text(encoding="utf-8"), containers):
            want = git_date(row.entity)
            if row.cell != want:
                found.setdefault(index_rel, []).append((row, want))
    return found


def cmd_check() -> int:
    found = out_of_step()
    for index_rel, rows in sorted(found.items()):
        for row, want in rows:
            print(f"{index_rel}:{row.line + 1}: {regen.rel(row.entity)} — {row.cell or '(puste)'} w indeksie, "
                  f"{want} z gita")
    if found:
        print(f"[!] {sum(len(r) for r in found.values())} wierszy z datą aktywności innej niż w gicie — "
              "tools/py tools/tasks/activity.py --schema tools/tasks/schema.yaml write", file=sys.stderr)
        return 1
    return 0


def uncommitted(paths: list[str]) -> set[str]:
    if not paths:
        return set()
    out = regen.git("status", "--porcelain=v1", "-z", "--", *paths).decode("utf-8", "surrogateescape")
    return {entry[3:] for entry in out.split("\0") if len(entry) > 3}


def cmd_write(dry_run: bool) -> int:
    found = out_of_step()
    busy = uncommitted(sorted(found))
    for index_rel, rows in sorted(found.items()):
        if index_rel in busy:
            print(f"[!] {index_rel}: niezacommitowane zmiany innej pracy — pominięty, "
                  f"{len(rows)} wierszy czeka", file=sys.stderr)
            continue
        path = regen.REPO_ROOT / index_rel
        for row, want in rows:
            print(f"{index_rel}:{row.line + 1}: {regen.rel(row.entity)} {row.cell or '(puste)'} → {want}")
        if not dry_run:
            text = path.read_text(encoding="utf-8")
            path.write_text(rewrite(text, {row.line: (row.column, want) for row, want in rows}), encoding="utf-8")
    return 0


# --- stage ----------------------------------------------------------------------------------

def staged_paths() -> list[str]:
    """Every path the commit adds, changes, deletes or moves — both ends of a move."""
    out = regen.git("diff", "--cached", "--name-status", "-M", "-z")
    records, paths, i = out.split(b"\0"), [], 0
    while i < len(records):
        status = records[i].decode("ascii", "replace")
        i += 1
        if not status:
            continue
        for _ in range(2 if status[0] in "RC" else 1):
            if i < len(records):
                paths.append(records[i].decode("utf-8", "surrogateescape"))
                i += 1
    return paths


def touched_entities(paths: list[str], indexes: set[str]) -> set[Path]:
    """The entities whose own activity the commit changes — by the measure's own exclusions."""
    under = []
    for entity in regen.LAYOUT.folder_entities():
        excluded = [regen.rel(p) for p in regen_today.own_activity_exclusions(entity)]
        under.append((regen.rel(entity), excluded, entity))
    out: set[Path] = set()
    for p in paths:
        if p in indexes:
            continue                         # the indexes themselves are no entity's activity
        if p.endswith(".md"):
            out.add(regen.REPO_ROOT / p)     # a file entity is its file; one that is no entity matches no row
        for base, excluded, entity in under:
            if (p + "/").startswith(base + "/") and not any((p + "/").startswith(e + "/") for e in excluded):
                out.add(entity)
    return out


def stamp_withheld() -> bool:
    """Whether this commit is known to be no move before its message exists (the contract's
    `activity` key, regen_today.is_move): a merge ending in a commit (MERGE_HEAD) when merges are
    skipped, or a commit the foundation's own tools make (CLOSE_PASS_ACTIVE). Without the key
    every commit is stamped, as before. MERGE_HEAD is asked of git, which knows where a linked
    worktree keeps it; git refusing the question is no merge."""
    rule = regen_today.activity_rule()
    if rule is None:
        return False
    if os.environ.get("CLOSE_PASS_ACTIVE"):
        return True
    if not rule.get("skip_merges"):
        return False
    try:
        regen.git("rev-parse", "-q", "--verify", "MERGE_HEAD")
    except regen.GitError:
        return False
    return True


def cmd_stage(day: str) -> int:
    try:
        regen.absolute_git_env()
        if stamp_withheld():
            return 0
        entries = regen.index_entries()
        by_index = containers_by_index()
        touched = {e.resolve() for e in touched_entities(staged_paths(), set(by_index))}
    except (Exception, SystemExit) as failed:  # noqa: BLE001 — never block, always say
        print(f"activity: daty aktywności w indeksach nieprzeliczone dla tego commita — {failed}", file=sys.stderr)
        return 0
    if not touched:
        return 0
    wanted = [i for i in sorted(by_index) if i in entries]
    fresh: dict[str, bytes] = {}
    eye: dict[str, dict[Path, str]] = {}
    with tempfile.TemporaryDirectory(prefix="activity-stage-", ignore_cleanup_errors=True) as tmp:
        snapshot = Path(tmp)
        try:
            attrs = [p for p in entries if p.rsplit("/", 1)[-1] == ".gitattributes"]
            regen.write_snapshot(snapshot, wanted + attrs, entries)
            for index_rel in wanted:
                old = (snapshot / index_rel).read_bytes()
                text = old.decode("utf-8")
                rows = [r for r in rows_of(index_rel, text, by_index[index_rel]) if r.entity.resolve() in touched]
                changes = {r.line: (r.column, day) for r in rows if r.cell != day}
                if changes:
                    fresh[index_rel] = rewrite(text, changes).encode("utf-8")
                    eye[index_rel] = {r.entity.resolve(): day for r in rows}
            staged = []
            if fresh:
                for index_rel, data in fresh.items():
                    (snapshot / index_rel).write_bytes(data)
                staged = regen.stage_files(snapshot, sorted(fresh), entries)
        except (regen.GitError, OSError, ValueError, UnicodeDecodeError) as failed:
            print(f"activity: przeliczone daty aktywności nie weszły do commita (commit idzie dalej) — {failed}",
                  file=sys.stderr)
            return 0
    # The working tree's rows of the same entities are set the same, for the eye — nothing else of the file.
    for index_rel, dates in eye.items():
        path = regen.REPO_ROOT / index_rel
        try:
            text = path.read_text(encoding="utf-8")
            rows = [r for r in rows_of(index_rel, text, by_index[index_rel]) if r.entity.resolve() in dates]
            changes = {r.line: (r.column, dates[r.entity.resolve()]) for r in rows if r.cell != dates[r.entity.resolve()]}
            if changes:
                path.write_text(rewrite(text, changes), encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            pass
    regen.print_paths(staged)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The date of last activity in the scope indexes, from git.")
    ap.add_argument("command", choices=["check", "write", "stage"])
    ap.add_argument("--root", default=None, help="repository root (default: git toplevel, else cwd)")
    ap.add_argument("--schema", default=None, help="the task contract (default: the one next to this script)")
    ap.add_argument("--dry-run", action="store_true", help="write: say what would change, write nothing")
    ap.add_argument("--date", default=None, help="stage: the commit's date, ISO (default: today)")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    try:
        regen.configure(args.root, args.schema)
    except (Exception, SystemExit) as failed:  # noqa: BLE001
        print(f"activity: cannot read the layout — {failed}", file=sys.stderr)
        return 0 if args.command == "stage" else 2
    if args.command == "check":
        return cmd_check()
    if args.command == "write":
        return cmd_write(args.dry_run)
    return cmd_stage(args.date or date.today().isoformat())


if __name__ == "__main__":
    sys.exit(main())
