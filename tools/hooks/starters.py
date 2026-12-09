#!/usr/bin/env python3
"""Are the git hook starters of this checkout in place? — the close ritual's hook check.

A repository made from the foundation runs its hooks through starters: small files in git's
own hooks folder that the hook installer writes and that hand every commit, checkout and merge
to the hook files in the working tree. Nothing in git says when a starter is missing or was
overwritten by another tool — the commit simply runs without the close pass, the index
alignment and the rest. The close ritual asks this script and proposes the installer; it never
runs the installer itself, because the installer rewrites files outside the working tree
(task example-department-4359, point 19).

    tools/py tools/hooks/starters.py check [--installer PATH] [--hooks NAME ...] [--root R]

`--installer` is the installer a deployment runs (default `tools/hooks/install.sh`): a starter
counts as in place when it names that path, the way the installer's starters do, and runs its
own hook file (`hooks/<name>`). `--hooks` are the hooks it writes (default: the foundation
installer's five; a deployment whose installer writes others names them — the close skill's
setting `hook_names`). One line per hook — `ok`, `missing` or `foreign` — then, when one is not
`ok`, the command to run.

The text of a starter is not compared byte for byte with what the installer would write: the
installer composes it at the moment it runs (a Git LFS block where LFS is in use), and the code
that changes with the repository is the hook file the starter runs, which lies in the working
tree and is versioned with everything else. What drifts outside git is whether a starter is
there, whether another tool overwrote it, and which file it runs — that is what is checked.

With `core.hooksPath` set git runs the hooks of that folder, not of its own; that folder
belongs to the tool that set it, so this script says so and checks nothing itself.

Exit 0 — every starter in place, or `core.hooksPath` set; 1 — a starter missing or foreign;
2 — not a git checkout.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

DEFAULT_INSTALLER = "tools/hooks/install.sh"
DEFAULT_HOOKS = ("pre-commit", "post-commit", "commit-msg", "post-checkout", "post-merge")


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")


def hooks_dir(root: Path) -> Path | None:
    done = git(root, "rev-parse", "--git-path", "hooks")
    if done.returncode != 0:
        return None
    path = Path(done.stdout.strip())
    return path if path.is_absolute() else (root / path)


def state(path: Path, installer: str) -> str:
    """`ok` when the starter names the installer and runs its own hook file, `missing` when
    there is none, `foreign` else."""
    if not path.exists():
        return "missing"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "foreign"
    return "ok" if installer in text and f"hooks/{path.name}" in text else "foreign"


def check(root: Path, installer: str, hooks: list[str]) -> tuple[int, list[str]]:
    if git(root, "rev-parse", "--is-inside-work-tree").returncode != 0:
        return 2, [f"{root} is not a git checkout"]
    hooks_path = git(root, "config", "--get", "core.hooksPath")
    if hooks_path.returncode == 0 and hooks_path.stdout.strip():
        return 0, [f"core.hooksPath is set ({hooks_path.stdout.strip()}): git runs the hooks of "
                   "that folder, which the tool that set it keeps"]
    folder = hooks_dir(root)
    if folder is None:
        return 2, [f"{root}: git does not name its hooks folder"]
    lines, bad = [], False
    for name in hooks:
        found = state(folder / name, installer)
        bad = bad or found != "ok"
        lines.append(f"{name}: {found}")
    if bad:
        lines.append(f"Install the starters (the person runs it; it writes outside the working tree): "
                     f"bash {installer}")
    return (1 if bad else 0), lines


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["check"])
    ap.add_argument("--installer", default=DEFAULT_INSTALLER,
                    help="the installer whose path a starter names (default: %(default)s)")
    ap.add_argument("--hooks", nargs="+", default=list(DEFAULT_HOOKS),
                    help="the hooks the installer writes (default: the foundation's five)")
    ap.add_argument("--root", default=".", help="the checkout (default: the current folder)")
    args = ap.parse_args(argv)
    code, lines = check(Path(args.root).resolve(), args.installer, args.hooks)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
