#!/usr/bin/env python3
"""Project live blocks from the events ledger onto entity boards.

A live block is a `blokada` entry with no `odblokowanie` pointing at it. Each one belongs
to the entity named in its `encja` field; the projection writes the entity's live blocks
into its `status.md`, between two markers:

    <!-- AUTO-BLOCK:START -->
    <!-- AUTO-BLOCK:END -->

A board opts in by carrying the markers — nothing is inserted into a board that does not
have them, and nothing outside the markers is touched. The rows are a view: the fact has
one home, the ledger, and a block leaves the board when a lifting entry is appended.

    tools/py tools/events/project.py            # rewrite every marked region
    tools/py tools/events/project.py --check    # exit 1 if any region is out of date
    tools/py tools/events/project.py --list     # print live blocks per entity, write nothing
    tools/py tools/events/project.py --stage    # the pre-commit hook: from what the commit holds
    tools/py tools/events/project.py --verify   # after the fact: is a commit (--ref) in step?

The pre-commit hook recomputes the regions on every commit that stages a stream, a board or a
task (`--stage`), from what the commit holds — the git index — and never from the working
tree: there other sessions keep streams they have not committed, and a row for one of their
blocks on a committed board would point at an entry no other clone has. That is the rule the
task registry's generator follows (its `--stage`), and the snapshot and staging are its own
functions, borrowed rather than copied. `--verify` asks the same of a commit already made,
for the heartbeat: a station without the hook, `--no-verify` and a rebase leave a board
showing the blocks from before the commit.
"""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
import tempfile
from pathlib import Path

import ledger as L

sys.path.insert(0, str(L.ROOT / "tools" / "tasks"))
import layout as layout_mod  # noqa: E402 — the one answer to "where are the entities"

START = "<!-- AUTO-BLOCK:START -->"
END = "<!-- AUTO-BLOCK:END -->"
NOTE = ("<!-- Generowane z dziennika zdarzeń (events/) — nie edytować. Blokadę dodaje wpis "
        "`blokada`, zdejmuje wpis `odblokowanie` (tools/py tools/events/append.py); hak przed commitem "
        "przelicza tę sekcję sam, ręcznie: tools/py tools/events/project.py -->")
SKIP_DIRS = {"archive", "output", "communication", "inbox", "_archive", ".graph"}
_REGION = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
_TASK_ID = re.compile(r"^id:\s*(\S+)\s*$", re.M)
_TASK_TITLE = re.compile(r"^title:\s*\"?(.*?)\"?\s*$", re.M)
SCHEMA_REL = "tools/tasks/schema.yaml"


def schema_path(root: Path) -> Path:
    path = root / SCHEMA_REL
    return path if path.exists() else L.TASKS_SCHEMA


def search_bases(root: Path) -> list[Path]:
    """Top-level directories that hold entity boards and tasks, as the task contract
    declares them — `context/` alone before departments, `departments/` beside it after.
    Asked of the layout module the task generator and the linter use, so a department
    moved out of `context/` keeps its board here the moment the contract knows it."""
    path = schema_path(root)
    schema = layout_mod.load_schema(path)
    registry = root / str(schema.get("registry_path") or "registry/tasks")
    return layout_mod.load(root, schema).search_bases((registry,))


def boards(root: Path) -> list[Path]:
    out = []
    for base in search_bases(root):
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            if "status.md" in filenames:
                out.append(Path(dirpath) / "status.md")
    return sorted(out)


def task_titles(root: Path) -> dict[str, tuple[str, str]]:
    """Task id → (repo-relative path, title), read from task headers, archive included."""
    out: dict[str, tuple[str, str]] = {}
    for path in (p for base in search_bases(root) for p in base.rglob("tasks/**/*.md")):
        if path.name.startswith("_"):
            continue
        head = path.read_text(encoding="utf-8", errors="replace")[:1500]
        m_id, m_title = _TASK_ID.search(head), _TASK_TITLE.search(head)
        if m_id:
            out[m_id.group(1)] = (path.relative_to(root).as_posix(), m_title.group(1) if m_title else m_id.group(1))
    return out


def cell(text: str) -> str:
    return str(text).replace("|", "\\|").strip()


def render(blocks: list[L.Entry], board_dir: str, tasks: dict[str, tuple[str, str]]) -> str:
    lines = [START, NOTE]
    if not blocks:
        lines.append("_Brak żywych blokad w dzienniku zdarzeń._")
    else:
        lines += ["| Stan | Pozycja | Piłka po stronie | Od | Źródło |", "|---|---|---|---|---|"]
        for b in blocks:
            d = b.data
            sources = []
            if d.get("ref"):
                ref = str(d["ref"])
                if L._URL_RE.match(ref):
                    sources.append(f"[{ref}]({ref})")
                elif L._EXTERNAL_RE.match(ref):
                    sources.append(f"`{cell(ref)}`")
                else:
                    sources.append(f"[{Path(ref).name}]({posixpath.relpath(ref, board_dir)})")
            if d.get("zadanie"):
                path, title = tasks.get(str(d["zadanie"]), (None, str(d["zadanie"])))
                sources.append(f"[{cell(title)}]({posixpath.relpath(path, board_dir)})" if path else cell(title))
            sources.append(f"wpis `{b.id}`")
            since = d.get("od") or d.get("kiedy")
            lines.append(f"| 🔴 | {cell(d.get('co', ''))} | {cell(d.get('pilka_po', ''))} | {str(since)[:10]} | {' · '.join(sources)} |")
    lines.append(END)
    return "\n".join(lines)


class LedgerBroken(Exception):
    pass


def project(root: Path, write: bool) -> tuple[list[str], list[str]]:
    """Recompute every marked region under `root` from the ledger under it.

    Returns the boards whose region differs (rewritten when `write`) and the lines a person
    is told: entities with live blocks and no markers, and the closing count. Raises
    LedgerBroken when the ledger cannot be read — nothing is written then."""
    contract = L.load_contract()
    ledger = L.read_all(root, contract)
    if any(f.level == "ERROR" for f in ledger.findings):
        raise LedgerBroken("the ledger is broken — run tools/events/validate.py")
    live = L.live_blocks(ledger.entries)
    by_entity: dict[str, list[L.Entry]] = {}
    for b in live:
        by_entity.setdefault(str(b.data.get("encja", "")).rstrip("/"), []).append(b)

    tasks = task_titles(root)
    marked: set[str] = set()
    stale: list[str] = []
    for board in boards(root):
        text = board.read_text(encoding="utf-8")
        if START not in text or END not in text:
            continue
        board_dir = board.parent.relative_to(root).as_posix()
        marked.add(board_dir)
        fresh = render(by_entity.get(board_dir, []), board_dir, tasks)
        updated = _REGION.sub(lambda _m: fresh, text, count=1)
        if updated != text:
            stale.append(board.relative_to(root).as_posix())
            if write:
                board.write_text(updated, encoding="utf-8")

    said = [f"events: {encja} has {len(blocks)} live block(s) but no AUTO-BLOCK markers on its board — not projected"
            for encja, blocks in sorted(by_entity.items()) if encja not in marked]
    verb = "rewritten" if write else "out of date"
    said += [f"events: {name} — region {verb}" for name in stale]
    said.append(f"events: {len(live)} live block(s), {len(marked)} marked board(s), {len(stale)} region(s) {verb}")
    return stale, said


def regen_module(root: Path):
    """The task registry generator, configured for `root` — its snapshot, staging and git
    helpers are what --stage and --verify run on."""
    sys.path.insert(0, str(L.ROOT / "tools" / "tasks"))
    import regen  # noqa: E402 — imported only by the two modes that need it
    regen.configure(root, schema_path(root))
    return regen


def snapshot_paths(regen, entries: dict[str, tuple[str, str]]) -> list[str]:
    """What the projection reads: the generator's own set (boards, task files, department
    markers, the registry, `.gitattributes`), every stream of the ledger and the task
    contract that says where entities live."""
    events = L.load_contract()["events_dir"].rstrip("/") + "/"
    wanted = set(regen.read_by_generator(entries))
    wanted |= {p for p in entries if p.startswith(events) and p.endswith(".jsonl")}
    if SCHEMA_REL in entries:
        wanted.add(SCHEMA_REL)
    return sorted(wanted)


def stage(root: Path) -> int:
    """--stage: recompute the regions from the git index and stage the boards that changed,
    then recompute the working tree for the eye, staging nothing of it. Prints the staged
    paths, one per line. Never blocks the commit: every failure is said and exits 0."""
    regen = regen_module(root)
    regen.absolute_git_env()
    try:
        entries = regen.index_entries()
    except regen.GitError as refused:
        print(f"events: --stage reads the git index, and git refused: {refused}", file=sys.stderr)
        return 0
    staged: list[str] = []
    try:
        # The kept snapshot of the index, shared with the task registry's run (cut 8).
        kept = regen.open_snapshot(snapshot_paths(regen, entries), entries, prefix="project-stage-")
    except (regen.GitError, OSError, ValueError) as failed:
        print(f"events: the boards' block regions were not recomputed for this commit — {failed}",
              file=sys.stderr)
        return 0
    try:
        try:
            stale, _ = project(kept.root, write=True)
        except (LedgerBroken, OSError, ValueError) as failed:
            print(f"events: the boards' block regions were not recomputed for this commit — {failed}",
                  file=sys.stderr)
            return 0
        staged = regen.stage_files(kept.root, stale, entries)
        kept.forget(stale)
    finally:
        kept.close()
    try:
        project(root, write=True)
    except LedgerBroken:
        pass  # the working tree's own ledger is validate.py's to report
    regen.print_paths(staged)
    return 0


def verify(root: Path, ref: str) -> list[str]:
    """The boards of `ref` whose block region differs from a projection of the ledger `ref`
    holds. Writes nothing. Raises the generator's GitError when the commit cannot be read
    and LedgerBroken when its ledger cannot."""
    regen = regen_module(root)
    entries = regen.tree_entries(ref)
    with tempfile.TemporaryDirectory(prefix="project-verify-", ignore_cleanup_errors=True) as tmp:
        snapshot = Path(tmp)
        regen.write_snapshot(snapshot, snapshot_paths(regen, entries), entries)
        stale, _ = project(snapshot, write=False)
    return stale


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=str(L.ROOT), help="repository root")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="exit 1 if a marked region is out of date")
    mode.add_argument("--list", action="store_true", help="print live blocks per entity; write nothing")
    mode.add_argument("--stage", action="store_true",
                      help="for the pre-commit hook: recompute from the git index and stage the boards "
                           "that changed; recompute the working tree without staging it")
    mode.add_argument("--verify", action="store_true",
                      help="whether the block regions of a commit (--ref) match its ledger; print the "
                           "stale boards, exit 1 when there is one, 2 when it could not be checked")
    ap.add_argument("--ref", default="HEAD", help="the commit --verify checks (default: HEAD)")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    if args.stage:
        return stage(root)
    if args.verify:
        try:
            stale = verify(root, args.ref)
        except Exception as failed:  # noqa: BLE001 — "could not tell" must never read as "in step"
            print(f"events: --verify could not check {args.ref}: {failed}", file=sys.stderr)
            return 2
        for name in stale:
            print(name)
        return 1 if stale else 0

    if args.list:
        ledger = L.read_all(root, L.load_contract())
        if any(f.level == "ERROR" for f in ledger.findings):
            print("events: the ledger is broken — run tools/events/validate.py", file=sys.stderr)
            return 1
        live = L.live_blocks(ledger.entries)
        by_entity: dict[str, list[L.Entry]] = {}
        for b in live:
            by_entity.setdefault(str(b.data.get("encja", "")).rstrip("/"), []).append(b)
        if not live:
            print("events: no live blocks")
        for encja, blocks in sorted(by_entity.items()):
            print(f"{encja} — {len(blocks)} live")
            for b in blocks:
                print(f"  {b.id}  od {str(b.data.get('od') or b.data.get('kiedy'))[:10]}  "
                      f"piłka: {b.data.get('pilka_po')}  — {b.data.get('co')}")
        return 0

    try:
        stale, said = project(root, write=not args.check)
    except LedgerBroken as broken:
        print(f"events: {broken}", file=sys.stderr)
        return 1
    for line in said:
        print(line)
    return 1 if (args.check and stale) else 0


if __name__ == "__main__":
    sys.exit(main())
