"""Deployment configuration of a tool — the one reader.

A value a tool needs has one home, settled by one question: would it be different on
another station of the same company? Yes — the station's `.env`, outside git. No — the
committed `deployment.yaml` next to the tool. The same at every company — the code. The
standard, with its three named exceptions: tools/README.md -> "Where a value lives".

This module reads the second home and nothing else. It knows no tool, no system of record
and no key name: the caller passes its own directory, the key, and the names of the
station variables that may override the shared value. It never opens a `.env` and never
reads a secret — a tool still loads its own station file into the environment.

As a library (a tool locates this directory and imports the module):

    import deployment
    base = deployment.resolve(TOOL_DIR, "crm_base", "CRM_BASE_ID")

As a command, for a person or an agent that needs an identifier for a connector call:

    tools/py tools/deployment/deployment.py get <tool-dir> <key> [--override VARIABLE]
    tools/py tools/deployment/deployment.py list <tool-dir>

`get` prints the value alone and exits 0; a key in neither home is a message on stderr
and exit 1. Standard library only: tools start from hooks and scheduled jobs too.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Mapping

FILE_NAME = "deployment.yaml"
_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_UNSET = object()


class DeploymentError(Exception):
    """The configuration cannot be read, or holds no value for the key asked for."""


def path_for(tool_dir: str | os.PathLike) -> Path:
    """Where the deployment configuration of the tool in `tool_dir` lives."""
    return Path(tool_dir) / FILE_NAME


def _without_comment(line: str) -> str:
    """The line up to its comment: `#` at the start or after whitespace, outside quotes."""
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'" and (i == 0 or line[i - 1] in " \t:"):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def read(path: str | os.PathLike) -> dict[str, str]:
    """Parse a deployment file: flat `key: value` lines from the first column.

    A missing file is an empty mapping — the caller says which value it could not find.
    A key with an empty value is an absent key. Anything that is not `key: value` — an
    indented line, a list item, a key written twice — raises DeploymentError with the
    file and the line: read in silence as nothing, a nested file would later produce
    "no such key" about a key the reader can see.
    """
    path = Path(path)
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    seen: set[str] = set()
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = _without_comment(raw).rstrip()
        if not line.strip():
            continue
        key, colon, value = line.partition(":")
        if (not colon or not _KEY_RE.fullmatch(key)
                or (value and value[0] not in " \t")):
            raise DeploymentError(
                f"{path}: line {number} is not `key: value` from the first column — "
                "the file is flat, with no nesting and no lists")
        if key in seen:
            raise DeploymentError(f"{path}: line {number} repeats the key `{key}`")
        seen.add(key)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value:
            values[key] = value
    return values


def resolve(tool_dir: str | os.PathLike, key: str, *env_names: str,
            default: str | object = _UNSET,
            environ: Mapping[str, str] | None = None) -> str:
    """One value of this deployment: the station's override if set, else the shared one.

    `env_names` are tried in order; a variable that is empty or blank is an unset one.
    With the value in neither home the error names the key, the file and the variables —
    an empty identifier would only surface later, as a 404 from an address with a hole
    in it. `default` is for a setting the tool can work without, and is returned as is.
    """
    env = os.environ if environ is None else environ
    for name in env_names:
        value = (env.get(name) or "").strip()
        if value:
            return value
    value = read(path_for(tool_dir)).get(key, "")
    if value:
        return value
    if default is not _UNSET:
        return default  # type: ignore[return-value]
    override = (f" and no {' / '.join(env_names)} in the station's environment "
                "(the `.env` next to the tool)") if env_names else ""
    raise DeploymentError(f"no `{key}` in {path_for(tool_dir)}{override}")


HERE = Path(__file__).resolve().parent
MAIN_BRANCH_KEY = "main_branch"
MAIN_BRANCH_ENV = "DEPLOYMENT_MAIN_BRANCH"
MAIN_BRANCH_DEFAULT = "main"


def main_branch(environ: Mapping[str, str] | None = None) -> str:
    """The main branch of this repository on its remote — one value every tool that pushes
    to, fetches or merges the main branch shares, so it lives once: `main_branch` in the
    `deployment.yaml` beside this reader, overridden by DEPLOYMENT_MAIN_BRANCH (a test, one
    station). With neither, `main` — what git and GitHub name a new repository's branch.
    """
    return resolve(HERE, MAIN_BRANCH_KEY, MAIN_BRANCH_ENV, default=MAIN_BRANCH_DEFAULT,
                   environ=environ)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Read a tool's deployment configuration (deployment.yaml).")
    sub = ap.add_subparsers(dest="command", required=True)
    get = sub.add_parser("get", help="print one value")
    get.add_argument("tool_dir")
    get.add_argument("key")
    get.add_argument("--override", action="append", default=[], metavar="VARIABLE",
                     help="a variable of this process's environment that replaces the "
                          "shared value when set; may be given more than once")
    listing = sub.add_parser("list", help="print every `key: value` pair")
    listing.add_argument("tool_dir")
    args = ap.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        if args.command == "get":
            print(resolve(args.tool_dir, args.key, *args.override))
        else:
            target = path_for(args.tool_dir)
            if not target.exists():
                raise DeploymentError(f"no {target}")
            for key, value in read(target).items():
                print(f"{key}: {value}")
    except DeploymentError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
