#!/usr/bin/env python3
"""Whether the .gitignore a commit holds ignores every link the linking makes for what the commit holds.

    tools/py tools/skill-links/check_staged.py [--root ROOT] [--config FILE]

link.sh links every skill, role and department tool into the editors' folders and keeps one line per link in
three blocks of the root .gitignore (README.md → Git). Those blocks change only on a station that runs it, so a
commit can add a skill, a role or a department tool without its line: the line waits uncommitted on the station
that linked, and every other checkout that links shows the new links to git — four untracked entries per skill
in each new worktree.

This script reads the git index — what the commit being made holds; in a pre-commit hook that is the commit's own
index, a commit that names its paths included — takes every skill, role and department tool there through the
plan sources.py makes (the same sources, order and rules link.sh follows), and names each line the block of the
index's .gitignore lacks. It writes nothing, and it reads neither the working tree's .gitignore nor the links
there: the check is about the commit.

Exit code: 0 — nothing is missing (nothing printed); 1 — lines are missing, each printed with what it is for;
2 — nothing was checked (no plan, git cannot be read).
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
OWN_KINDS = ("company", "local", "department")


class Unusable(Exception):
    """Nothing can be checked — exit code 2."""


def load_sources():
    path = HERE / "sources.py"
    spec = importlib.util.spec_from_file_location("skill_links_sources", path)
    if spec is None or spec.loader is None:
        raise Unusable(f"{path} cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", str(root), "-c", "core.quotePath=false", *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as exc:
        raise Unusable(f"git cannot be started: {exc}") from exc


def index_paths(root: Path, prefixes: list[str]) -> list[str]:
    """The paths the index holds under the given folders."""
    if not prefixes:
        return []
    done = git(root, "ls-files", "-z", "--", *[f"{p}/" for p in prefixes])
    if done.returncode != 0:
        raise Unusable(f"git ls-files failed: {done.stderr.strip()}")
    return [p for p in done.stdout.split("\0") if p]


def index_gitignore(root: Path) -> str | None:
    """The root .gitignore as the index holds it, or None when it holds none."""
    done = git(root, "ls-files", "-z", "--", ".gitignore")
    if done.returncode != 0:
        raise Unusable(f"git ls-files failed: {done.stderr.strip()}")
    if not done.stdout.strip("\0"):
        return None
    shown = git(root, "show", ":.gitignore")
    if shown.returncode != 0:
        raise Unusable(f"git show :.gitignore failed: {shown.stderr.strip()}")
    return shown.stdout


def block_entries(text: str, name: str) -> set[str]:
    """The entries of the block `# BEGIN <name> … # END <name>`, as link.sh reads them."""
    begin = re.compile(rf"^# BEGIN {re.escape(name)}( |$)")
    entries: set[str] = set()
    inside = False
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if begin.match(line):
            inside = True
            continue
        if line == f"# END {name}":
            inside = False
            continue
        if inside and line.strip():
            entries.add(line.strip())
    return entries


def expected(records: list[tuple[str, ...]], paths: list[str]) -> list[tuple[str, str, str]]:
    """(block, entry, what it is for) for every link link.sh would make for the given index paths."""
    skip = re.compile(next((r[1] for r in records if r[0] == "skip"), r"(?!)"))
    sources = [(r[1], r[2]) for r in records if r[0] == "source"]
    departments = [r[1] for r in records if r[0] == "department"]
    role_dirs = [r[1] for r in records if r[0] in ("roles", "company-roles")] + [f"{d}/agents" for d in departments]

    skills: dict[str, set[str]] = {}
    roles: dict[str, set[str]] = {}
    tools: dict[str, set[str]] = {}
    source_paths = {s for s, _ in sources}
    for path in paths:
        p = PurePosixPath(path)
        parent = p.parent.as_posix()
        if p.name == "SKILL.md" and p.parent.parent.as_posix() in source_paths:
            skills.setdefault(p.parent.parent.as_posix(), set()).add(p.parent.name)
        if p.suffix == ".md" and parent in role_dirs:
            roles.setdefault(parent, set()).add(p.name)
        for d in departments:
            rest = PurePosixPath(path[len(d) + 1:]).parts if path.startswith(f"{d}/tools/") else ()
            if len(rest) >= 3:               # tools/<slug>/<file>: the tool is a folder
                tools.setdefault(d, set()).add(rest[1])

    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    # Skills in the plan's precedence: a name taken by an earlier source is a clash link.sh reports, and the later
    # source gets no re-include entry of its own.
    for source, kind in sources:
        for name in sorted(skills.get(source, ())):
            if skip.search(name) or name in seen:
                continue
            seen.add(name)
            out.append(("synced-skills", f"*/skills/{name}", f"{source}/{name}"))
            if kind in OWN_KINDS and source.endswith("/skills") and source.count("/") == 1:
                out.append(("synced-skills", f"!{source}/{name}", f"{source}/{name}"))
    seen = set()
    for folder in role_dirs:
        for role in sorted(roles.get(folder, ())):
            if role not in seen:
                seen.add(role)
                out.append(("synced-agents", f".*/agents/{role}", f"{folder}/{role}"))
    seen = set()
    for d in departments:
        for slug in sorted(tools.get(d, ())):
            if slug not in seen:
                seen.add(slug)
                out.append(("synced-tools", f"/tools/{slug}", f"{d}/tools/{slug}"))
    return out


def check(sources, root: Path, config_path: Path | None) -> list[tuple[str, str, str]]:
    """The missing lines — (block, entry, what it is for); `sources` is the loaded sources.py."""
    try:
        config = sources.load_config(root, config_path)
        records = sources.plan(root, config)
    except sources.Unusable as exc:
        raise Unusable(str(exc)) from exc
    gitignore = index_gitignore(root)
    if gitignore is None:
        return []                 # link.sh writes no block into a repository without a .gitignore
    prefixes = sorted({r[1] for r in records if r[0] in ("source", "roles", "company-roles")}
                      | {f"{r[1]}/agents" for r in records if r[0] == "department"}
                      | {f"{r[1]}/tools" for r in records if r[0] == "department"})
    wanted = expected(records, index_paths(root, prefixes))
    blocks = {name: block_entries(gitignore, name) for name in ("synced-skills", "synced-agents", "synced-tools")}
    return [item for item in wanted if item[1] not in blocks[item[0]]]


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", help="the repository root (default: the git work tree this file lies in)")
    parser.add_argument("--config", help="the linking tool's configuration (default: tools/skill-links/config.yaml "
                                         "under the root, when it exists)")
    args = parser.parse_args(argv)
    try:
        sources = load_sources()
        try:
            root = sources.find_root(args.root)
        except sources.Unusable as exc:
            raise Unusable(str(exc)) from exc
        missing = check(sources, root, Path(args.config) if args.config else None)
    except Unusable as exc:
        print(f"check_staged.py: {exc}", file=sys.stderr)
        return 2
    if not missing:
        return 0
    print(f"✗ the .gitignore of this commit lacks {len(missing)} line(s) the linking writes for what the commit holds:")
    for block, entry, what in missing:
        print(f"    {entry}    (block {block}; {what})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
