#!/usr/bin/env python3
"""At the start of a session on a station: fetch from origin and name the commits the session
has not seen yet. The branch stays where it is.

    tools/py tools/sync-mechanical/start.py [--root PATH] [--config PATH]   # hook input JSON on stdin

The SessionStart hook's call (the block source tools/settings/system.json). It fetches the
branch the session's branch tracks — or, for a branch that tracks nothing (a session in a
worktree), the default upstream: the configuration's, else origin's main branch — and prints
the commits the fetch brought, at most `session_start.list_max` of them, and how many commits
of that upstream the branch lacks. It never touches the branch: no merge, no rebase, no reset —
that is the mechanical synchronisation after a commit and `/sa-sync-git`.

A fetch younger than `session_start.fetch_fresh_s` is not repeated: forks, resumes and several
sessions opened at once each fetched the same thing (the measurement of 15.10). The hook then
counts what the branch lacks from the remote-tracking ref as it is and says how old that reading
is. The age comes from this worktree's FETCH_HEAD while it still holds the ref's tip, else from
the newest entry of the ref's reflog (`fetch_age` in sync.py, which the heartbeat's `git-state`
signal reads too); an age that cannot be told means a fetch, as before.

Silent when there is nothing new; in a cloud session (CLAUDE_CODE_REMOTE=true), where the cloud
session's own start hook fetches and merges (tools/cloud-session/), so that two hooks do not
fetch the same thing at the same moment; on a compaction; with the station's switch of the
synchronisation set (SYNC_MECHANICAL_OFF); outside a git repository or with no upstream to
fetch; while a synchronisation run holds its lock — the run fetches by itself, and a second
fetch beside it could make it fail on a ref lock. A fetch that fails or runs out of time is
one line. Every outcome exits 0: a start hook never fails the session. Conventions and
reasoning: README.md next to this file.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sync as S  # noqa: E402 — the configuration, the station's switch and the run lock have one home

# No `default_upstream`: without one in the configuration it is origin's main branch (S.default_upstream_spec).
DEFAULTS = {"fetch_timeout_s": 15, "fetch_fresh_s": 120, "list_max": 10, "subject_max": 100}


@dataclass
class Git:
    code: int
    out: str
    err: str
    timed_out: bool = False


def git(root: Path, *args: str, timeout: float | None = None) -> Git:
    """Run git with no window on Windows and no prompt for credentials. On a timeout git is
    asked to end (SIGTERM, so it removes its own lock files) and killed only when it does not;
    Windows has no such request, and there it is killed at once."""
    env = {k: v for k, v in os.environ.items() if k not in S.GIT_HOOK_ENV}
    env.update(GIT_TERMINAL_PROMPT="0", LC_ALL="C", LANGUAGE="C")
    try:
        proc = subprocess.Popen(["git", "-C", str(root), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, env=env, creationflags=S.NO_WINDOW)
    except OSError as exc:
        return Git(127, "", str(exc))
    try:
        out, err = proc.communicate(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
        if os.name == "nt":
            proc.kill()
        else:
            proc.send_signal(signal.SIGTERM)
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()

    def text(b: bytes | None) -> str:
        return (b or b"").decode("utf-8", errors="replace").replace("\r\n", "\n").strip()

    return Git(proc.returncode if proc.returncode is not None else -1, text(out), text(err), timed_out)


def plural(n: int, one: str, few: str, many: str) -> str:
    """Polish noun form for a count: 1 commit, 2 commity, 5 commitów, 22 commity."""
    if n == 1:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


def reason_of(err: str, limit: int = 160) -> str:
    """The line of git's stderr that says what went wrong: its first `fatal:` or `error:` line,
    else its last line (LC_ALL=C keeps the prefixes in English)."""
    lines = [ln.strip() for ln in err.splitlines() if ln.strip() and not ln.startswith("hint:")]
    line = next((ln for ln in lines if ln.startswith(("fatal:", "error:"))), lines[-1] if lines else "")
    return S.one_line(line, limit)


def upstream_of(root: Path, settings: dict) -> tuple[str, str, str] | None:
    """(remote, its branch, the name of the session's branch): what the branch tracks, else the
    default upstream — a session in a worktree works on a branch that tracks nothing, and what
    it has not seen is the main branch."""
    head = git(root, "symbolic-ref", "-q", "--short", "HEAD")
    branch = head.out if head.code == 0 and head.out else "HEAD"
    if branch != "HEAD":
        remote = git(root, "config", f"branch.{branch}.remote").out
        merge = git(root, "config", f"branch.{branch}.merge").out
        if remote and remote != "." and merge:
            return remote, merge.removeprefix("refs/heads/"), branch
    remote, _, upstream = S.default_upstream_spec(settings).partition("/")
    if remote and upstream and remote in git(root, "remote").out.split():
        return remote, upstream, branch
    return None


def sync_running(root: Path, cfg: dict) -> bool:
    """A synchronisation run holds its lock — asked the way the run asks (`Lock.busy`): a run
    frozen by the laptop's sleep still holds it, a crashed one does not, whatever the file's age."""
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.code or not common.out:
        return False
    # The lock needs only the shared git dir — not the checks `locate` makes before a run.
    where = SimpleNamespace(common_dir=Path(common.out))
    return S.Lock(where, float(cfg["activity"]["lock_stale_minutes"])).busy()


def stamp(line: str) -> str:
    # The harness does not add a start hook's output again when it equals an earlier one (seen on
    # resumes 02.10 by the cloud session's hook), so the last line carries the time of its run.
    return f"{line} [{time.strftime('%H:%M', time.gmtime())} UTC]"


def session_start(root: Path, cfg: dict, *, source: str | None = None) -> str:
    """What the hook prints — empty when there is nothing to say."""
    if (os.environ.get("CLAUDE_CODE_REMOTE") or "").strip().lower() == "true" or source == "compact" \
            or os.environ.get(S.OFF_ENV):
        return ""
    settings = {**DEFAULTS, **(cfg.get("session_start") or {})}
    top = git(root, "rev-parse", "--show-toplevel")
    if top.code or not top.out:
        return ""
    target = upstream_of(root, settings)
    if target is None or sync_running(root, cfg):
        return ""
    remote, upstream, branch = target
    ref = f"refs/remotes/{remote}/{upstream}"
    name = f"{remote}/{upstream}"
    old = git(root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}").out
    fresh = float(settings.get("fetch_fresh_s") or 0)
    age = S.fetch_age(root, upstream, ref, old) if old and fresh > 0 else None
    if age is not None and age < fresh:
        new = old  # fetched a moment ago: the ref is counted as it is, and the line says how old it is
    else:
        age = None
        timeout = float(settings["fetch_timeout_s"])
        fetched = git(root, "-c", "gc.auto=0", "-c", "maintenance.auto=false", "fetch", "--quiet", "--no-tags",
                      remote, f"+refs/heads/{upstream}:{ref}", timeout=timeout)
        if fetched.code or fetched.timed_out:
            why = f"przekroczony czas {timeout:g} s" if fetched.timed_out else \
                (reason_of(fetched.err) or f"git zakończył się kodem {fetched.code}")
            return stamp(f"Pobranie z {remote} przy starcie sesji nie powiodło się ({why}) — stan {name} "
                         "jest z ostatniego pobrania; gałąź nietknięta.")
        new = git(root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}").out
        if not new:
            return ""
    lines: list[str] = []
    if old and old != new:
        count = git(root, "rev-list", "--count", f"{old}..{new}").out
        n = int(count) if count.isdigit() else 0
        if n:
            limit = int(settings["list_max"])
            shown = git(root, "log", f"-{limit}", "--format=%h%x09%s", f"{old}..{new}").out.splitlines()
            lines.append(f"Origin przy starcie sesji: {plural(n, 'nowy commit', 'nowe commity', 'nowych commitów')} "
                         f"na {name}, których ta sesja jeszcze nie widziała ({old[:9]}..{new[:9]}):")
            for row in shown:
                sha, _, subject = row.partition("\t")
                lines.append(f"- {sha} {S.one_line(subject, int(settings['subject_max']))}")
            if n > len(shown):
                lines.append(f"- … i {n - len(shown)} kolejnych: `git log --oneline {old[:9]}..{new[:9]}`")
    behind = git(root, "rev-list", "--count", f"HEAD..{new}").out
    if behind.isdigit() and int(behind):
        then = "" if age is None else f" według stanu sprzed {max(1, round(age))} s (bez nowego pobrania)"
        lines.append(f"Gałąź {branch} nie ma {plural(int(behind), 'commita', 'commitów', 'commitów')} z {name}"
                     f"{then} — ten hak jej nie rusza; podgląd: `git log --oneline HEAD..{name}`.")
    if not lines:
        return ""
    lines[-1] = stamp(lines[-1])
    return "\n".join(lines)


def read_hook_input() -> dict:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=".", help="the session's repository (default: the current directory)")
    ap.add_argument("--config", default=str(S.DEFAULT_CONFIG))
    args = ap.parse_args(argv)
    data = read_hook_input()
    try:
        text = session_start(Path(args.root).resolve(), S.load_config(Path(args.config)), source=data.get("source"))
    except Exception as exc:  # noqa: BLE001 — a start hook never fails the session
        text = stamp(f"Pobranie z originu przy starcie sesji przerwane błędem: {S.one_line(repr(exc))}.")
    if text:
        try:  # the harness reads UTF-8; a console code page would end the hook on the first Polish letter
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
