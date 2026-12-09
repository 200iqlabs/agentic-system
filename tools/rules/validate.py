#!/usr/bin/env python3
"""
Rule store validator — one validator for every rule store in the repository, and for the archive beside each.

Finds each store (every `rules.yaml` carrying `schema: rule-store/1`, plus any other
YAML file declaring that signature), and checks:
  - the header: signature, home, covering role, last update, and — for a store not named
    `rules.yaml` — where it is going (`target_home`);
  - that a `rules.yaml` lies in the home it names (the repository root is `foundation`; a root store still naming `fundament` is reported as the old shape, with the migration command);
  - every record: all nine fields present, no unknown ones, non-empty content, scope,
    anti-scope and exception path, a source signal of a known kind, the record's home equal
    to the store's, a state from the closed list, a counter of at least 1, and the optional
    `on_top` (raised to the top of the view by hand) a boolean;
  - `id` unique within a home, and one store per home across the repository;
  - that the covering role (`covering_role`) is a role somebody holds in the people
    registry, or `unsettled`.

And the archive beside a store (`rules.archive.yaml`, known by its name; `<name>.archive.yaml` beside a store named
otherwise, known by its signature — README.md next to this file, "The archive"), which is never a store and never a
second store of its home:
  - its header: `schema: rule-archive/1`, `home` equal to its store's, `last_updated`;
  - its records in the shape of a store's, only `refused` and `withdrawn` ones;
  - an id never in both the store and the archive of a home;
  - the links between `replaced_by` and `replaces` both ways, between the store and the archive too;
  - an archive with no store beside it under the name it is named after is an error;
  - a refused or withdrawn record still in the store is a warning for now (its move is the migration's, task
    example-department-1750).

A text field reading `unsettled` is a warning, not an error: honest, but incomplete. The marker as it was written
until 23.10.2026 (`nieustalone`) and the home `tworzenie-nowych-elementow` (now `element-building`) are the old shape:
an error with the command that migrates them.
Files named `rules.yaml` that belong to another contract are listed as skipped.

Usage:
    tools/py tools/rules/validate.py [--root ROOT] [--staged | FILE ...]

    FILE      validate only these files — a store with its archive, or an archive with its store
    --staged  validate the stores and archives this commit stages, as staged — the pre-commit hook's form.
              A staged store is judged with its archive and a staged archive with its store, the partner as
              the index holds it; a staged deletion of either brings the other, if it stays. Another session's unstaged edit of any store cannot fail this commit; the
              stores not staged take part only in the one-store-per-home check
    --root    repository root; default: `git rev-parse --show-toplevel`, else the working directory

Exit code: 0 when no store or archive has an error (warnings allowed), 1 otherwise.
"""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from store import (ARCHIVE_STATES, STATES, archive_path, check_archive, check_homes, check_roles, classify,
                   default_root, discover, discover_all, excluded, is_archive, load, orphan_archives, store_name_of)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True)


def _indexed(root: Path, name: str) -> bytes | None:
    """The file as the index holds it; None when the index has no such file."""
    done = _git(root, "show", f":{name}")
    return done.stdout if done.returncode == 0 else None


def _staged_names(root: Path, kinds: str) -> list[str]:
    """The paths this commit stages with a change of `kinds` (`git diff --diff-filter`), renames split into a
    deletion and an addition."""
    done = _git(root, "diff", "--cached", "--name-only", "--no-renames", f"--diff-filter={kinds}", "-z")
    if done.returncode != 0:
        raise subprocess.CalledProcessError(done.returncode, done.args, done.stdout, done.stderr)
    return [name for name in done.stdout.decode("utf-8").split("\0") if name]


def staged_files(root: Path, into: Path) -> tuple[list[Path], list[Path]]:
    """Copy the staged content of every staged store and archive under `into`, at its repository path, with the
    partner each needs — the archive beside a staged store, the store beside a staged archive — as the index holds
    it; return (store copies, archive copies). The index is whatever git gives the hook — with `git commit --
    <paths>` that is the temporary index of the commit being made. A staged deletion — a rename counts as one of
    its old path — brings the file it leaves behind: the store whose archive goes (its successors may name rules
    only the archive held) and the archive whose store goes (it is left with no store beside it)."""
    names = _staged_names(root, "ACM")
    stores: list[str] = []
    archives: list[str] = []
    blobs: dict[str, bytes] = {}
    for name in _staged_names(root, "D"):           # the partner a deletion leaves, as the index holds it
        if not name.endswith((".yaml", ".yml")) or excluded(name):
            continue
        before = _git(root, "show", f"HEAD:{name}")
        text = before.stdout.decode("utf-8", errors="replace") if before.returncode == 0 else ""
        base = name.rsplit("/", 1)[-1]
        if is_archive(base, text):
            store_base = store_name_of(base)
            partner = (Path(name).parent / store_base).as_posix() if store_base else None
            if partner and (blob := _indexed(root, partner)) is not None \
                    and classify(store_base, blob.decode("utf-8", errors="replace")) is None:
                stores.append(partner)
                blobs[partner] = blob
        elif classify(base, text) is None:
            partner = archive_path(Path(name)).as_posix()
            if (blob := _indexed(root, partner)) is not None:
                archives.append(partner)
                blobs[partner] = blob
    for name in names:
        if name in blobs:
            continue
        if not name.endswith((".yaml", ".yml")) or excluded(name):
            continue
        blob = _indexed(root, name)
        if blob is None:
            continue
        text = blob.decode("utf-8", errors="replace")
        base = name.rsplit("/", 1)[-1]
        if is_archive(base, text):
            archives.append(name)
        elif classify(base, text) is None:
            stores.append(name)
        else:
            continue
        blobs[name] = blob
    for name in list(stores):                       # the archive beside a staged store, as the index holds it
        partner = archive_path(Path(name)).as_posix()
        if partner not in blobs and (blob := _indexed(root, partner)) is not None:
            archives.append(partner)
            blobs[partner] = blob
    for name in list(archives):                     # the store beside a staged archive, as the index holds it
        base = store_name_of(name.rsplit("/", 1)[-1])
        partner = (Path(name).parent / base).as_posix() if base else None
        if partner and partner not in blobs and (blob := _indexed(root, partner)) is not None:
            if classify(base, blob.decode("utf-8", errors="replace")) is None:
                stores.append(partner)
                blobs[partner] = blob
    copies: dict[str, Path] = {}
    for name, blob in blobs.items():
        copy = into / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(blob)
        copies[name] = copy
    return [copies[n] for n in stores], [copies[n] for n in archives]


def staged_stores(root: Path, into: Path) -> list[Path]:
    """The copies of the staged stores alone (`staged_files`)."""
    return staged_files(root, into)[0]


def with_archives(stores, archive_paths: list[Path], root: Path):
    """Each store judged with its archive (`check_archive`), and the archives no store lies beside."""
    for s in stores:
        check_archive(s)
    return orphan_archives(stores, archive_paths, root)


def load_staged(root: Path, into: Path):
    """The staged stores and archives, checked as the commit would record them: (stores, orphan archives, [])."""
    store_copies, archive_copies = staged_files(root, into)
    stores = [load(p, into) for p in store_copies]
    staged = {s.rel for s in stores}
    others = [load(p, root) for p in discover(root)[0]]
    check_homes(stores, [s for s in others if s.rel not in staged])
    check_roles(stores, root)
    return stores, with_archives(stores, archive_copies, into), []


def given_files(files: list[Path]) -> tuple[list[Path], list[Path]]:
    """The given files as (stores, archives): an archive brings its store along, a store its archive."""
    stores: list[Path] = []
    archives: list[Path] = []
    for path in files:
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:4096]
        except OSError:
            head = ""
        if is_archive(path.name, head):
            archives.append(path)
            name = store_name_of(path.name)
            if name and (path.parent / name).is_file() and (path.parent / name) not in stores:
                stores.append(path.parent / name)
        elif path not in stores:
            stores.append(path)
    return stores, archives


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate every rule store in the repository.")
    parser.add_argument("files", nargs="*", type=Path, help="validate only these files")
    parser.add_argument("--staged", action="store_true", help="validate the stores this commit stages")
    parser.add_argument("--root", type=Path, default=None, help="repository root")
    args = parser.parse_args()
    root = (args.root or default_root()).resolve()
    if args.staged and args.files:
        parser.error("--staged takes no files: it validates what the commit stages")

    if args.staged:
        with tempfile.TemporaryDirectory() as tmp:
            stores, orphans, skipped = load_staged(root, Path(tmp))
            if not stores and not orphans:
                return 0  # no store and no archive in this commit: nothing to say
            return report(stores, skipped, root, orphans)
    if args.files:
        paths, archives = given_files([p.resolve() for p in args.files])
        skipped = []
    else:
        paths, archives, skipped = discover_all(root)
    stores = [load(p, root) for p in paths]
    check_homes(stores)
    check_roles(stores, root)
    return report(stores, skipped, root, with_archives(stores, archives, root))


def report(stores, skipped, root: Path, orphans=()) -> int:
    archives = [s.archive for s in stores if s.archive is not None] + list(orphans)
    files = list(stores) + archives
    errors = sum(len(f.errors) for f in files)
    warnings = sum(len(f.warnings) for f in files)
    rules = sum(len(s.rules) for s in stores)
    by_state = {state: sum(s.count(state) for s in stores) for state in STATES}

    print(f"rule stores: {len(stores)}, rules: {rules} "
          f"({' · '.join(f'{state} {n}' for state, n in by_state.items())})"
          + (f"; archives: {len(archives)}, rules: {sum(len(a.rules) for a in archives)}" if archives else ""))
    width = max((len(f.rel) for f in files), default=0)
    for s in stores:
        counts = " · ".join(f"{state} {s.count(state)}" for state in STATES)
        print(f"  {s.rel:<{width}}  home {s.home:<28} {len(s.rules):>3} rules ({counts})")
        if s.archive is not None:
            print(f"  {s.archive.rel:<{width}}  archive of {s.home:<22} {len(s.archive.rules):>3} rules "
                  f"({' · '.join(f'{state} {s.archive.count(state)}' for state in ARCHIVE_STATES)})")
    for a in orphans:
        print(f"  {a.rel:<{width}}  archive with no store beside it")
    for path, reason in skipped:
        print(f"skipped: {path.relative_to(root).as_posix()} — {reason}")
    for f in files:
        for msg in f.errors:
            print(f"ERROR   {f.rel}: {msg}")
        for msg in f.warnings:
            print(f"WARN    {f.rel}: {msg}")
    print(f"result: {errors} error(s), {warnings} warning(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
