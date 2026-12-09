"""The helper every migration of a client's files is built on.

A migration (`NNNN-<slug>.py` beside this file; the contract is README.md here) says how one kind of file the
client writes changes shape. This module does the rest, the same way for each of them:

- it reads the arguments `tools/template-update/update.py` passes — the repository root, and `--write`;
- it works out the whole new content of every file before it opens any for writing, so a migration that refuses
  a file halfway writes nothing;
- it drops every change that would leave a file as it already is, so a repository already in the new shape gives
  an empty result and a second run finds nothing to do;
- it refuses a path outside the repository, or one that goes through a link;
- it writes only with `--write`, each file through a temporary file beside it, in its own line endings;
- it prints the one JSON result the update reads: `{"changes": [{"path": ..., "note": ...}]}`.

A migration is then a function that yields what would change, reading and never writing:

    from _migration import Change, Refused, main, read_text, tracked

    FROM_RELEASE = "wydanie-2026-11-04"

    def plan(root):
        for rel in tracked(root, "registry/*.yaml"):
            text, newline = read_text(root, rel)
            if "\\nnazwa:" in text and "\\nname:" in text:
                raise Refused(f"{rel}: both the old and the new key — fix it by hand")
            yield Change(rel, text.replace("\\nnazwa:", "\\nname:"), "`nazwa` → `name`", newline)

    if __name__ == "__main__":
        raise SystemExit(main(plan))

The script's own folder is the first entry of `sys.path` when it runs, so the import needs nothing else.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


class Refused(Exception):
    """The migration cannot rewrite a file safely — a file in a mixed shape, a value it cannot map. The message
    names the file and says what the person does; nothing is written."""


@dataclass
class Change:
    """`path` (from the root, with `/`) holds `text` after the migration. A `str` is written as UTF-8 in the
    line endings given (those `read_text` found), `bytes` exactly as given."""

    path: str
    text: str | bytes
    note: str = ""
    newline: str = "\n"

    def data(self) -> bytes:
        if isinstance(self.text, bytes):
            return self.text
        return self.text.replace("\r\n", "\n").replace("\n", self.newline).encode("utf-8")


@dataclass
class Rename:
    """The file `old` moves to `new`, content unchanged — through `git mv` when git tracks it, so the rename
    stays one change in the history. Already done (only `new` there) or nothing to do (neither) is no change;
    both there is a refusal: the migration cannot tell which one holds the client's values."""

    old: str
    new: str
    note: str = ""


def tracked(root: Path, *patterns: str) -> list[str]:
    """The files git tracks under `root` that match any of the patterns — git's glob pathspecs, where `*` stays
    inside one folder and `**` crosses folders (`departments/*/data/*.yaml`, `**/measures.yaml`). Only committed
    files: an untracked file is somebody's work in progress, and the update stops on it anyway."""
    if not patterns:
        return []
    proc = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", *(f":(glob){p}" for p in patterns)],
                          capture_output=True)
    if proc.returncode != 0:
        raise Refused(f"git ls-files failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    return sorted({p for p in proc.stdout.decode("utf-8", "replace").split("\0") if p})


def read_text(root: Path, rel: str) -> tuple[str, str]:
    """The file as text with `\\n` line endings, and the line endings it has on disk (`\\r\\n` or `\\n`) — pass
    the second back to `Change`, so a file checked out with CRLF stays CRLF. A file that is not UTF-8 text is
    refused: rewriting it would garble it."""
    data = (Path(root) / rel).read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused(f"{rel}: not UTF-8 text — not migrated; save it as UTF-8 and run again")
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), newline


def _checked(root: Path, rel: str) -> str:
    """`rel` normalised, or Refused when it leaves the repository or goes through a link."""
    rel = str(rel).replace("\\", "/").removeprefix("./")
    parts = rel.split("/")
    if not rel or rel.startswith("/") or ":" in parts[0] or ".." in parts or "" in parts or parts[0] == ".git":
        raise Refused(f"the migration named `{rel}`, which lies outside the repository's files")
    # A symbolic link or a Windows junction on the way could land the write outside the repository.
    here, expected = root, os.path.realpath(root)
    for part in parts:
        here, expected = here / part, os.path.join(expected, part)
        if not os.path.lexists(here):
            break
        if here.is_symlink() or os.path.normcase(os.path.realpath(here)) != os.path.normcase(expected):
            raise Refused(f"`{rel}`: a link on the way — not followed, nothing written")
    return rel


def _current(root: Path, rel: str) -> bytes | None:
    path = root / rel
    return path.read_bytes() if path.is_file() else None


def _is_tracked(root: Path, rel: str) -> bool:
    proc = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "--", rel], capture_output=True)
    return proc.returncode == 0


def resolve(root: Path, ops) -> list:
    """The operations that change something, in order, each with what it writes: ("write", path, bytes, note) or
    ("rename", old, new, note). Worked out over a picture of the files that the earlier operations already
    changed, so a rename followed by a change of the renamed file is judged against the file as it will be."""
    picture: dict[str, bytes | None] = {}

    def now(rel):
        if rel not in picture:
            picture[rel] = _current(root, rel)
        return picture[rel]

    plan = []
    for op in ops:
        if isinstance(op, Change):
            rel = _checked(root, op.path)
            if (root / rel).exists() and not (root / rel).is_file():
                raise Refused(f"`{rel}`: a folder stands where the migration writes a file")
            data = op.data()
            if now(rel) == data:
                continue
            picture[rel] = data
            plan.append(("write", rel, data, op.note))
        elif isinstance(op, Rename):
            old, new = _checked(root, op.old), _checked(root, op.new)
            for rel in (old, new):
                # A folder reads as no file, so its place would look free — and `git mv` would put the file inside it.
                if (root / rel).exists() and not (root / rel).is_file():
                    raise Refused(f"`{rel}`: a folder stands where the migration moves a file — nothing written")
            have_old, have_new = now(old), now(new)
            if have_old is None:
                continue  # already moved, or nothing to move
            if have_new is not None:
                raise Refused(f"both `{old}` and `{new}` exist — keep the one with your values, remove the other "
                              "and run the update again")
            picture[new], picture[old] = have_old, None
            plan.append(("rename", old, new, op.note))
        else:
            raise TypeError(f"a migration yields Change or Rename, not {type(op).__name__}")
    return plan


def _write(root: Path, rel: str, data: bytes) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".migration-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if target.exists():
            os.chmod(tmp, os.stat(target).st_mode)
        os.replace(tmp, target)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _rename(root: Path, old: str, new: str) -> None:
    (root / new).parent.mkdir(parents=True, exist_ok=True)
    if _is_tracked(root, old):
        proc = subprocess.run(["git", "-C", str(root), "mv", "--", old, new], capture_output=True)
        if proc.returncode == 0:
            return
    os.replace(root / old, root / new)


def apply_plan(root: Path, plan: list) -> None:
    for op in plan:
        if op[0] == "write":
            _write(root, op[1], op[2])
        else:
            _rename(root, op[1], op[2])


def result(plan: list) -> dict:
    """The JSON result: one entry per file touched, in the order of the operations."""
    changes, seen = [], {}
    for op in plan:
        entries = ([(op[1], op[3])] if op[0] == "write"
                   else [(op[1], f"moved to {op[2]}" + (f"; {op[3]}" if op[3] else "")),
                         (op[2], f"moved from {op[1]}" + (f"; {op[3]}" if op[3] else ""))])
        for path, note in entries:
            if path in seen:
                if note and note not in seen[path]["note"]:
                    seen[path]["note"] = "; ".join(n for n in (seen[path]["note"], note) if n)
                continue
            seen[path] = {"path": path, "note": note}
            changes.append(seen[path])
    return {"changes": changes}


def main(plan_fn, argv=None) -> int:
    """Run a migration: `<migration>.py <root> [--write]`. Exit 0 with the JSON result on stdout; exit 1 with
    the reason on stderr when the migration refuses a file (nothing written); exit 2 on a usage error."""
    ap = argparse.ArgumentParser(description=(sys.modules["__main__"].__doc__ or "").split("\n\n")[0] or None)
    ap.add_argument("root", help="the repository to migrate")
    ap.add_argument("--write", action="store_true", help="write the changes (default: only list them)")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"migration: {root} is not a directory", file=sys.stderr)
        return 2
    try:
        plan = resolve(root, plan_fn(root))
    except Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.write:
        apply_plan(root, plan)
    sys.stdout.write(json.dumps(result(plan), ensure_ascii=True) + "\n")
    return 0
