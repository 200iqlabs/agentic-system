#!/usr/bin/env python3
"""One holder at a time on this clone — a lease kept in a git ref, taken and given back by
compare-and-swap.

Whoever is about to start work that must not run twice on one computer — finishing a stopped
synchronisation, later the mechanical synchronisation itself — takes the lease first and gives it back after.
The lease is a ref, `refs/sync-mechanical/lease` by default, pointing at a small JSON blob: who
holds it, until when, from which station and process. Refs outside `refs/worktree/` live in the
clone's common git directory, so one lease covers the main checkout and every linked worktree of
the clone. `git update-ref <ref> <new> <old>` changes the ref only when it still holds `<old>`,
under git's own lock file, on macOS, Linux and Windows alike — so of ten callers racing for a free
or expired lease exactly one wins, and a caller whose lease was taken over can no longer renew
or release it.

`expires` is the truth about whether a lease is live. A process id, when the holder gives one,
only shortens a takeover on the same station — a lease whose process is gone may be taken before
it expires — and never lengthens one: process ids are reused.

    tools/py tools/sync-lease/lease.py acquire --holder <who> [--ttl S] [--pid N] [--note TEXT]
    tools/py tools/sync-lease/lease.py renew   --token <token> [--ttl S]
    tools/py tools/sync-lease/lease.py release --token <token>
    tools/py tools/sync-lease/lease.py status
    … [--ref refs/sync-mechanical/lease] [--root <a directory of the repository>]

Every command prints one JSON object. `result`: acquired · held · renewed · released · lost ·
not-held · free · expired · error. Exit 0 — done (acquired, renewed, released, any status);
1 — not done (held by another, lost, not held by this token); 2 — an error (no repository, a bad
argument, git failing).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import secrets
import socket
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REF = "refs/sync-mechanical/lease"
DEFAULT_TTL = 1800          # seconds; finishing a stopped run fits in it, a dead conversation frees it
MAX_TTL = 24 * 3600
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Windows: OpenProcess access right and the exit code of a process still running.
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87


class LeaseError(Exception):
    """A fault the caller cannot fix by waiting: no repository, a bad argument, git failing."""


# ─────────────────────────────── git ───────────────────────────────

def git(root: Path, *args: str, input: str | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    return subprocess.run(["git", "-C", str(root), *args], input=input, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env, creationflags=NO_WINDOW)


def toplevel(start: Path) -> Path:
    r = git(start, "rev-parse", "--show-toplevel")
    if r.returncode:
        raise LeaseError(f"not inside a git repository: {start}")
    return Path(r.stdout.strip())


def check_ref(root: Path, ref: str) -> str:
    if not ref.startswith("refs/") or ref.startswith("refs/heads/") or ref.startswith("refs/worktree/"):
        raise LeaseError(f"a lease lives under refs/, outside refs/heads/ and refs/worktree/: {ref}")
    if git(root, "check-ref-format", ref).returncode:
        raise LeaseError(f"not a valid ref name: {ref}")
    return ref


# ─────────────────────────────── time and process ───────────────────────────────

def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_stamp(value) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _alive_windows(pid: int, kernel32, last_error) -> bool | None:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        err = last_error()
        if err == ERROR_INVALID_PARAMETER:
            return False            # no process with this id
        if err == ERROR_ACCESS_DENIED:
            return True             # it exists; we may not look at it
        return None
    try:
        code = ctypes.c_ulong(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return None
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def pid_alive(pid: int | None) -> bool | None:
    """True / False when the station can tell, None when it cannot."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    if os.name == "nt":
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return None
        return _alive_windows(pid, kernel32, ctypes.get_last_error)  # type: ignore[attr-defined]
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def station() -> str:
    return socket.gethostname()


# ─────────────────────────────── the lease ───────────────────────────────

def read(root: Path, ref: str = REF) -> tuple[str | None, dict | None]:
    """(the blob the ref points at, its body) — (None, None) when nobody holds the lease. A body
    that cannot be read as a lease is returned as {"unreadable": True}: it proves no holder."""
    r = git(root, "rev-parse", "-q", "--verify", ref)
    if r.returncode:
        return None, None
    sha = r.stdout.strip()
    blob = git(root, "cat-file", "blob", sha)
    if blob.returncode:
        return sha, {"unreadable": True}
    try:
        body = json.loads(blob.stdout)
    except ValueError:
        return sha, {"unreadable": True}
    return sha, body if isinstance(body, dict) else {"unreadable": True}


def judge(body: dict | None, now: datetime, here: str | None = None) -> str:
    """free · held · expired · dead (the holder's process is gone, same station) · unreadable."""
    if body is None:
        return "free"
    if body.get("unreadable"):
        return "unreadable"
    expires = parse_stamp(body.get("expires"))
    if expires is None or expires <= now:
        return "expired"
    if body.get("pid") is not None and body.get("station") == (here or station()):
        if pid_alive(body.get("pid")) is False:
            return "dead"
    return "held"


def write_blob(root: Path, body: dict) -> str:
    r = git(root, "hash-object", "-w", "--stdin", input=json.dumps(body, ensure_ascii=False, sort_keys=True))
    if r.returncode:
        raise LeaseError(f"git hash-object failed: {r.stderr.strip()}")
    return r.stdout.strip()


def swap(root: Path, ref: str, new: str | None, old: str | None, why: str) -> bool:
    """Compare-and-swap: the ref moves from `old` (None — it must not exist) to `new` (None —
    deleted) only when it still holds `old`. False when somebody moved it first."""
    if new is None:
        args = ["update-ref", "-m", why, "-d", ref, old or ""]
    else:
        args = ["update-ref", "-m", why, ref, new, old or ""]
    return git(root, *args).returncode == 0


def ttl_seconds(ttl) -> int:
    if not isinstance(ttl, int) or isinstance(ttl, bool) or not 1 <= ttl <= MAX_TTL:
        raise LeaseError(f"ttl must be a whole number of seconds from 1 to {MAX_TTL}: {ttl!r}")
    return ttl


def view(body: dict | None, now: datetime) -> dict | None:
    if body is None or body.get("unreadable"):
        return body
    shown = {k: v for k, v in body.items() if k != "token"}
    expires = parse_stamp(body.get("expires"))
    if expires is not None:
        shown["expires_in_s"] = int((expires - now).total_seconds())
    return shown


def acquire(root: Path, holder: str, *, ttl: int = DEFAULT_TTL, pid: int | None = None, note: str | None = None,
            ref: str = REF, now: datetime | None = None, attempts: int = 3) -> dict:
    """Take the lease when it is free, expired, unreadable or its process is gone on this station."""
    if not holder or len(holder) > 200 or "\n" in holder:
        raise LeaseError("holder: one line of 1 to 200 characters")
    ttl = ttl_seconds(ttl)
    for _ in range(attempts):
        moment = now or utcnow()
        sha, body = read(root, ref)
        verdict = judge(body, moment)
        if verdict == "held":
            return {"result": "held", "ref": ref, "lease": view(body, moment)}
        token = secrets.token_hex(8)
        mine = {"holder": holder, "token": token, "station": station(), "pid": pid, "started": stamp(moment),
                "renewed": stamp(moment), "expires": stamp(moment + timedelta(seconds=ttl))}
        if note:
            mine["note"] = note[:300]
        if swap(root, ref, write_blob(root, mine), sha, f"lease: acquired by {holder}"):
            out = {"result": "acquired", "ref": ref, "token": token, "lease": view(mine, moment)}
            if verdict != "free":
                out["took_over"] = {"why": verdict, "lease": view(body, moment)}
            return out
        # Somebody moved the ref between our read and our swap: read again.
    moment = now or utcnow()
    _sha, body = read(root, ref)
    return {"result": "held", "ref": ref, "lease": view(body, moment)}


def renew(root: Path, token: str, *, ttl: int = DEFAULT_TTL, ref: str = REF, now: datetime | None = None) -> dict:
    ttl = ttl_seconds(ttl)
    moment = now or utcnow()
    sha, body = read(root, ref)
    if not body or body.get("unreadable") or body.get("token") != token:
        return {"result": "lost", "ref": ref, "lease": view(body, moment)}
    mine = dict(body, renewed=stamp(moment), expires=stamp(moment + timedelta(seconds=ttl)))
    if swap(root, ref, write_blob(root, mine), sha, f"lease: renewed by {body.get('holder')}"):
        return {"result": "renewed", "ref": ref, "lease": view(mine, moment)}
    _sha, body = read(root, ref)
    return {"result": "lost", "ref": ref, "lease": view(body, moment)}


def release(root: Path, token: str, *, ref: str = REF, now: datetime | None = None) -> dict:
    moment = now or utcnow()
    sha, body = read(root, ref)
    if not body or body.get("unreadable") or body.get("token") != token:
        return {"result": "not-held", "ref": ref, "lease": view(body, moment)}
    if swap(root, ref, None, sha, f"lease: released by {body.get('holder')}"):
        return {"result": "released", "ref": ref}
    _sha, body = read(root, ref)
    return {"result": "not-held", "ref": ref, "lease": view(body, moment)}


def status(root: Path, *, ref: str = REF, now: datetime | None = None) -> dict:
    moment = now or utcnow()
    _sha, body = read(root, ref)
    return {"result": judge(body, moment), "ref": ref, "lease": view(body, moment)}


# ─────────────────────────────── command line ───────────────────────────────

EXIT = {"acquired": 0, "renewed": 0, "released": 0, "held": 1, "lost": 1, "not-held": 1}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["acquire", "renew", "release", "status"])
    ap.add_argument("--holder", help="acquire: who takes it — e.g. sa-sync-git:<run>")
    ap.add_argument("--token", help="renew, release: the token acquire printed")
    ap.add_argument("--ttl", type=int, default=DEFAULT_TTL, help=f"acquire, renew: seconds (default {DEFAULT_TTL})")
    ap.add_argument("--pid", type=int, default=None,
                    help="acquire: a long-lived process whose end frees the lease early on this station")
    ap.add_argument("--note", default=None, help="acquire: one line for whoever finds the lease held")
    ap.add_argument("--ref", default=REF)
    ap.add_argument("--root", default=None, help="a directory of the repository (default: the current one)")
    a = ap.parse_args(argv)
    try:
        root = toplevel(Path(a.root or Path.cwd()))
        ref = check_ref(root, a.ref)
        if a.command == "acquire":
            if not a.holder:
                raise LeaseError("acquire needs --holder")
            result = acquire(root, a.holder, ttl=a.ttl, pid=a.pid, note=a.note, ref=ref)
        elif a.command == "status":
            result = status(root, ref=ref)
        else:
            if not a.token:
                raise LeaseError(f"{a.command} needs --token")
            result = (renew(root, a.token, ttl=a.ttl, ref=ref) if a.command == "renew"
                      else release(root, a.token, ref=ref))
    except LeaseError as exc:
        print(json.dumps({"result": "error", "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if a.command == "status" else EXIT.get(result["result"], 2)


if __name__ == "__main__":
    sys.exit(main())
