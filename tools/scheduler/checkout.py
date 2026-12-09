#!/usr/bin/env python3
"""
The main working tree of a repository — the place a tool that keeps something for the whole station must point at.

Sessions in this repository often work in a git worktree (`.claude/worktrees/<name>`),
which is deleted when the session's work is merged. A tool that keeps something for the
whole station — the store of raw material taken in by tools/inbox/, for one — must point at
the main working tree, never at a worktree that disappears a day later.

The answer comes from git itself: every worktree shares the main tree's git directory
(`git rev-parse --git-common-dir`), and the main tree is that directory's parent. A copy
of the repository that is not a git checkout (an unpacked template) has no other tree to
point at, so the path given is its own answer.

Usage:
  tools/py tools/scheduler/checkout.py [PATH]     # prints the main working tree of PATH (default: this repo)
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

def _code_root() -> Path:
    """The checkout this code lies in: two folders above this file (tools/scheduler/)."""
    return Path(__file__).resolve().parents[2]


NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
# A git hook or a parent git process exports these; they would override `-C` and answer for the
# repository that started us instead of the one asked about.
GIT_ENV_OVERRIDES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")


def _git(start: Path, *args: str) -> str | None:
    env = {k: v for k, v in os.environ.items() if k not in GIT_ENV_OVERRIDES}
    try:
        done = subprocess.run(["git", "-C", str(start), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=env, **NO_WINDOW)
    except OSError:                     # no git on this machine: the path is its own answer
        return None
    if done.returncode != 0:
        return None
    return done.stdout.strip() or None


def main_checkout(path: Path) -> Path:
    """The main working tree of the repository `path` lies in; `path` itself outside git."""
    path = Path(path)
    start = path if path.is_dir() else path.parent
    common = _git(start, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common is None:
        # git older than 2.31 has no --path-format; the plain form may be relative to `start`.
        plain = _git(start, "rev-parse", "--git-common-dir")
        if plain is None:
            return path.resolve()
        common = str((start / plain)) if not Path(plain).is_absolute() else plain
    common_dir = Path(common).resolve()
    if common_dir.name == ".git":
        return common_dir.parent
    # A submodule or a bare repository keeps its git directory elsewhere; the tree we stand in is
    # the best answer there is.
    top = _git(start, "rev-parse", "--show-toplevel")
    return Path(top).resolve() if top else path.resolve()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    target = Path(args[0]) if args else _code_root()
    print(main_checkout(target))
    return 0


if __name__ == "__main__":
    sys.exit(main())
