#!/usr/bin/env python3
"""Run a hook command under its own deadline, shorter than the harness's limit, and say what was lost.

When Claude Code cuts a hook at its `timeout`, nothing of that hook reaches the session: the
session works without the rules, the messages or the state the hook was to bring, and nothing
tells it so (08.10: in 8 of 30 fresh sessions the foundation rules view never arrived). This wrapper
runs the command itself, gives it `--budget` seconds — set a few seconds under the hook's
`timeout`, because the harness's clock starts before this process does — and when the command
is not done by then, stops it and prints, in its place, one line naming what did not arrive and
the command (and the narrow tool, for a role without a shell) that brings it by hand.

Usage, as a hook command in tools/settings/system.json:
    tools/py tools/hooks/deadline.py --budget 10 --what "widok magazynu reguł fundamentu" \
        --manual "tools/py tools/rules/view.py --home foundation --compact" \
        [--tool "<the tool that gives the same view>"] -- <the hook's command ...>

The hook's input (stdin) goes to the command unchanged; its output, error output and exit code
come back unchanged. A command spelled with `tools/py` or a `python*` interpreter runs on the
interpreter running this wrapper — `tools/py` is a shell script Windows cannot start as a
program. Past the budget: the command is stopped, the line goes to stdout, exit code 0.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import tempfile


def notice(what: str, budget: float, manual: str, tool: str | None) -> str:
    """The line the session gets instead of the hook's output."""
    line = (f"⚠️ Hak nie zdążył w {budget:g} s i został przerwany: {what} nie doszedł do tej rozmowy. "
            f"Zanim zaczniesz pracę, uruchom go ręcznie: `{manual}`")
    if tool:
        line += f" — a bez powłoki wąskim narzędziem `{tool}`"
    return line + ".\n"


def child_argv(command: list[str]) -> list[str]:
    """The command as this machine can start it: `tools/py` and `python*` run on our interpreter."""
    argv = list(command)
    name = os.path.basename(argv[0])
    if name == "py" or name.startswith("python"):
        argv[0] = sys.executable
    return argv


# The command's own process group on POSIX (a new session). Windows keeps the command in the wrapper's
# group and stops the command alone, as before 6.12.2026: it has no process group to stop, and stopping the
# process tree (`taskkill /T`) would also reach work a hook detaches on purpose —
# which POSIX leaves alone; only a job object tells them apart, and that is untested on a Windows station.
GROUP = {} if os.name == "nt" else {"start_new_session": True}


def kill_group(proc: subprocess.Popen) -> None:
    """Stop the command with everything it started and did not detach (POSIX); on Windows the command alone."""
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def run(command: list[str], budget: float) -> subprocess.CompletedProcess | None:
    """The command's result, or None when it ran past the budget and was stopped.

    The command inherits the wrapper's stdin and reads the hook's input itself, if it reads it at
    all: the wrapper never reads it, because the linter's hook-channel check and the heartbeat run
    the hook's command with a stdin that never ends, and a read to its end would hang there.
    Output goes to temporary files, not pipes: a hook that starts work in the background (the
    heartbeat refreshes its signals so) leaves that process holding whatever it inherited, and a
    pipe would make the wrapper wait for the background work instead of the hook.

    On POSIX the command runs in a process group of its own, and past the budget the whole group is stopped:
    until 6.12.2026 only the command itself was, and the onboarding hook's eight probes — children of
    the stopped process — ran on as orphans, past any time limit (their own limits were the stopped
    parent's to enforce). Work the command detaches on purpose leaves the group (`start_new_session`)
    and is not stopped. On Windows only the command itself is stopped,
    as before (`GROUP` says why)."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(child_argv(command), stdout=out, stderr=err, **GROUP)
        # A group of its own no longer hears what stops the wrapper (the harness's own timeout, an
        # interrupted session), so the wrapper passes it on.
        def stop(signum, _frame):
            kill_group(proc)
            raise SystemExit(128 + signum)

        for name in ("SIGTERM", "SIGHUP", "SIGINT"):
            if hasattr(signal, name):
                try:
                    signal.signal(getattr(signal, name), stop)
                except (OSError, ValueError):
                    pass
        try:
            proc.wait(timeout=budget)
        except subprocess.TimeoutExpired:
            kill_group(proc)
            proc.wait()
            return None
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(proc.args, proc.returncode, out.read(), err.read())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--budget", type=float, required=True,
                        help="seconds the command may take — a few under the hook's timeout")
    parser.add_argument("--what", required=True, help="what the hook brings, as the session reads it")
    parser.add_argument("--manual", required=True, help="the command that brings it by hand")
    parser.add_argument("--tool", default=None, help="the narrow tool that brings it, for a role without a shell")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- and the hook's command")
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("give the hook's command after --")

    result = run(command, args.budget)
    if result is None:
        sys.stdout.write(notice(args.what, args.budget, args.manual, args.tool))
        return 0
    sys.stdout.buffer.write(result.stdout)
    sys.stderr.buffer.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
