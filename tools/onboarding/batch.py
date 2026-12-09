#!/usr/bin/env python3
"""Run the commands of onboarding's probes one after another in this one process, and say what each did.

The session hook used to start one Python per command — nine on one station on 6.12.2026, 2.3 s of
processor between them, a good part of it each interpreter's own start and imports. Here a command that is
a Python script of the repository runs in this process (`runpy`), with its own `sys.argv`, the repository
root as its working directory, an empty stdin and its output captured; any other command (`git`, `grep`)
runs as a process of its own, as before. The interpreter, the standard library and PyYAML are loaded once.

Between scripts everything a script could leave behind for the next one is put back: the modules it
imported from inside the repository (two tools may each have a module named `registry` or `store`), the
module search path, the working directory, the environment and `sys.argv`. What stays loaded is what lies
outside the repository — the standard library and third-party packages, which nothing changes.

Input (stdin): JSON `{"root": "<repository root>", "commands": [[argv...], ...]}` — every argv as the probe
would start it (`probes.resolve_argv`: a script runs on `sys.executable`). Output (stdout): one JSON line per
command, in order, written as soon as it is done — `{"code": int|null, "stdout": str, "stderr": str,
"error": str|null}` — so a caller that stops this process past its time limit keeps the answers it already
has. Exit code 0 whenever the input could be read.
"""

from __future__ import annotations

import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def in_process(argv: list[str]) -> bool:
    """Whether the command is a Python script this process can run itself."""
    return (len(argv) >= 2 and argv[1].endswith(".py")
            and os.path.normcase(os.path.abspath(argv[0])) == os.path.normcase(os.path.abspath(sys.executable)))


def _inside(path: str | None, root: str) -> bool:
    if not path:
        return False
    try:
        return os.path.commonpath([os.path.normcase(os.path.abspath(path)), root]) == root
    except ValueError:  # another drive on Windows
        return False


def run_script(argv: list[str], root: str) -> dict:
    """One script, run as `tools/py <script> <args>` would run it from `root`, and put back afterwards."""
    script = os.path.abspath(argv[1])
    saved = (sys.argv[:], sys.path[:], os.getcwd(), dict(os.environ), sys.stdin, sys.stdout, sys.stderr)
    before = set(sys.modules)
    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="replace", newline="")
    err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="replace", newline="")
    code: int | None = 0
    try:
        os.chdir(root)
        sys.argv = [script, *argv[2:]]
        sys.path.insert(0, os.path.dirname(script))
        sys.stdin = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        sys.stdout, sys.stderr = out, err
        runpy.run_path(script, run_name="__main__")
    except SystemExit as exc:
        if exc.code is None:
            code = 0
        elif isinstance(exc.code, int):
            code = exc.code
        else:
            print(exc.code, file=err)
            code = 1
    except BaseException:  # noqa: BLE001 — a failing script is a probe that failed, never this process
        traceback.print_exc(file=err)
        code = 1
    finally:
        for stream in (out, err):
            try:
                stream.flush()
            except (OSError, ValueError):
                pass
        sys.argv[:] = saved[0]
        sys.path[:] = saved[1]
        os.chdir(saved[2])
        os.environ.clear()
        os.environ.update(saved[3])
        sys.stdin, sys.stdout, sys.stderr = saved[4], saved[5], saved[6]
        here = os.path.normcase(os.path.abspath(root))
        for name in set(sys.modules) - before:
            if _inside(getattr(sys.modules[name], "__file__", None), here):
                del sys.modules[name]
    return {"code": code, "stdout": out.buffer.getvalue().decode("utf-8", "replace"),
            "stderr": err.buffer.getvalue().decode("utf-8", "replace"), "error": None}


def run_process(argv: list[str], root: str) -> dict:
    try:
        proc = subprocess.run(argv, cwd=root, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except OSError as exc:
        return {"code": None, "stdout": "", "stderr": "", "error": f"cannot start: {exc.__class__.__name__}: {exc}"}
    return {"code": proc.returncode, "stdout": proc.stdout or "", "stderr": proc.stderr or "", "error": None}


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", newline="\n")
        except (AttributeError, ValueError):
            pass
    try:
        job = json.loads(sys.stdin.read())
        root = str(Path(job["root"]).resolve())
        commands = [list(map(str, argv)) for argv in job["commands"]]
    except (ValueError, KeyError, TypeError) as exc:
        print(f"batch: unreadable input: {exc}", file=sys.stderr)
        return 2
    # The answers go out through a copy of the standard output taken now: a script may start a process that
    # writes to the descriptors it inherits, and that output belongs to the script's answer, not between
    # the lines of this one — so while a script runs, descriptors 1 and 2 point at files of its own.
    sys.stdout.flush()
    channel = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    for argv in commands:
        if not in_process(argv):
            result = run_process(argv, root)
        else:
            with tempfile.TemporaryFile() as fd_out, tempfile.TemporaryFile() as fd_err:
                kept = (os.dup(1), os.dup(2))
                os.dup2(fd_out.fileno(), 1)
                os.dup2(fd_err.fileno(), 2)
                try:
                    result = run_script(argv, root)
                finally:
                    os.dup2(kept[0], 1)
                    os.dup2(kept[1], 2)
                    os.close(kept[0])
                    os.close(kept[1])
                for key, handle in (("stdout", fd_out), ("stderr", fd_err)):
                    handle.seek(0)
                    result[key] += handle.read().decode("utf-8", "replace")
        channel.write(json.dumps(result, ensure_ascii=False) + "\n")
        channel.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
