#!/usr/bin/env python3
"""Move this repository to the Pro version of this system.

This script fetches the Pro release from `--source` with your own git access, checks that it is a Pro release, and
hands over to the move script that release carries — that script shows its plan, and with `--apply` moves. Without
`--apply` nothing is written.

Usage:
    tools/py tools/template-update/to_full_version.py --source <address of the Pro release> [--ref main]
    tools/py tools/template-update/to_full_version.py --source <address of the Pro release> --apply

The address of the Pro release comes with the licence agreement. git fetches it with your own
access (your sign-in to the host, or your SSH key); this script never asks for a password. Exit: the Pro move
script's own; 2 when this script refuses. Console output is English.
"""

from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

# The contract with the move script of the Pro release: it answers `--protocol` with `move-to-pro/1 pro` and
# takes the arguments this script hands over (`--release`, `--source`, `--ref`, `--target`, `--apply`).
PROTOCOL = "move-to-pro/1"
THIS = Path("tools") / "template-update" / "to_full_version.py"
PROTOCOL_TIMEOUT = 60


class Refusal(Exception):
    """This script refuses; the message says why."""


def redact(source: str) -> str:
    """The address without a user and password of HTTP(S), as it may be printed."""
    parts = urlsplit(source)
    if parts.scheme in ("http", "https") and (parts.username or parts.password):
        host = parts.hostname or ""
        netloc = f"{host}:{parts.port}" if parts.port else host
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return source


def where_of(source: str) -> str:
    """An address as given; a local path (also `C:\\...`) made absolute."""
    if "://" in source or (":" in source and "@" in source.split(":", 1)[0]):
        return source
    return str(Path(source).resolve())


def environment() -> dict:
    """git never asks in a terminal nobody sees; Python writes no cache files into the release."""
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1"}


def git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, env=environment())


def repository_root(target: str) -> Path:
    proc = git(["rev-parse", "--show-toplevel"], Path(target).resolve())
    if proc.returncode != 0:
        raise Refusal(f"{target} is not a git repository")
    return Path(proc.stdout.decode("utf-8", "replace").strip())


def fetch(source: str, ref: str, into: Path) -> str:
    """The release cloned with the person's own access and checked out at `ref`; its commit."""
    shown = redact(source)
    proc = git(["clone", "--quiet", "--no-checkout", "-c", "core.autocrlf=false", where_of(source), str(into)],
               into.parent)
    if proc.returncode == 0:
        proc = git(["checkout", "--quiet", ref], into)
    if proc.returncode != 0:
        said = (proc.stdout + proc.stderr).decode("utf-8", "replace").replace(source, shown).strip().splitlines()
        raise Refusal(f"git could not fetch {shown} with your own access: {' / '.join(said[-3:])}. "
                      f"Check that `git clone {shown}` works for you.")
    return git(["rev-parse", "HEAD"], into).stdout.decode("utf-8", "replace").strip()


def check_release(release: Path, source: str) -> Path:
    """The move script of the release, once it answers as a Pro release."""
    shown = redact(source)
    script = release / THIS
    if not script.is_file():
        raise Refusal(f"{shown} is not a release of the Pro version of this system.")
    try:
        proc = subprocess.run([sys.executable, str(script), "--protocol"], cwd=str(release), capture_output=True,
                              env=environment(), timeout=PROTOCOL_TIMEOUT)
        answer = (proc.stdout.decode("utf-8", "replace").strip().splitlines() or [""])[0].strip()
    except subprocess.TimeoutExpired:
        answer = ""
    if answer == f"{PROTOCOL} pro":
        return script
    if answer == f"{PROTOCOL} basic":
        raise Refusal(f"{shown} is the Basic release — ask for the address of the Pro release.")
    raise Refusal(f"{shown} does not answer as a Pro release this script can hand over to.")


def remove_tree(path: Path) -> None:
    """The temporary folder removed; git's read-only pack files (Windows) made writable first."""
    def again(func, target, *_):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=again)
    else:
        shutil.rmtree(path, onerror=again)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", help="the Pro release: an address or a local path")
    ap.add_argument("--ref", default="main", help="branch, tag or commit of the release (default: main)")
    ap.add_argument("--target", default=".", help="the repository to move (default: the one you are in)")
    ap.add_argument("--apply", action="store_true", help="move (default: show the plan only)")
    ap.add_argument("--protocol", action="store_true", help="print the protocol this script speaks, and exit")
    args = ap.parse_args(argv)
    if args.protocol:
        print(f"{PROTOCOL} basic")
        return 0
    if not args.source:
        ap.error("--source is required")
    tmp = None
    try:
        root = repository_root(args.target)
        tmp = Path(tempfile.mkdtemp(prefix="to-pro-"))
        release = tmp / "release"
        commit = fetch(args.source, args.ref, release)
        script = check_release(release, args.source)
        print(f"Pro release: {redact(args.source)} @ {commit[:12]} ({args.ref}) — handing over to its move script.",
              flush=True)
        cmd = [sys.executable, str(script), "--release", str(release), "--source", args.source, "--ref", args.ref,
               "--target", str(root)] + (["--apply"] if args.apply else [])
        return subprocess.run(cmd, cwd=str(root), env=environment()).returncode
    except Refusal as exc:
        print(f"to_full_version: {exc}", file=sys.stderr)
        return 2
    finally:
        if tmp is not None:
            remove_tree(tmp)


if __name__ == "__main__":
    sys.exit(main())
