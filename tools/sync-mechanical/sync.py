"""Mechanical synchronisation of the current branch with its upstream — no model in the path.

    tools/py tools/sync-mechanical/sync.py check [--no-fetch] [--json] [--config PATH]
    tools/py tools/sync-mechanical/sync.py run   [--operator] [--json] [--config PATH]
    tools/py tools/sync-mechanical/sync.py land  --worktree PATH [--scratch PATH] [--json] [--config PATH]
    tools/py tools/sync-mechanical/sync.py bring --branch NAME [--json] [--config PATH]
    tools/py tools/sync-mechanical/sync.py settle [--json] [--config PATH]
    tools/py tools/sync-mechanical/sync.py hook  [--config PATH]
    tools/py tools/sync-mechanical/sync.py signal last-sync|git-state|stale-dirty-files [--root PATH] [--config PATH]
    tools/py tools/sync-mechanical/sync.py stats [--root PATH] [--since WHEN] [--until WHEN] [--json]

`check` changes nothing but the remote-tracking refs a fetch updates; `run` carries the
typical case to the end — push, fast-forward, or a merge of origin into our commits in a
separate worktree and push — and hands whatever it cannot settle to the agent in the same
run, with both versions of every file on disk. It never stashes, never rebases, never forces
a push, never commits a dirty file. `run --operator` is the same run for a person's explicit
command: the guard no longer stands down for other sessions or fresh files, because what protects
their work is the fast-forward itself, which refuses rather than overwrite. `land` finishes a
worktree the agent settled by hand: it moves the branch forward to the worktree's result, pushes,
and removes the worktree only after the branch holds the result. A merge, not a rebase, since 11.10: a rebase
gives every unpushed commit of ours a new hash and a new committer date, while the system
writes those hashes into task files, the events ledger and the session register and counts
consents by the committer date; after a merge our commits stay the same objects.
`settle` serves a merge started by hand in the current working tree — the nightly run of OS
tasks in the cloud ends with one: it settles the conflicts a run would settle mechanically,
stages them and commits nothing (exit 0 — nothing left, 1 — files left for a person or agent).
`hook` is the post-commit hook's call: it starts `run` in a detached process and returns at
once. `signal` prints one heartbeat signal as JSON, without the network. `stats` counts the
runs the ledger holds — results, the guard's reasons, what another window would have let
through — against the commits of the same period; it reads, and changes nothing.

`bring --branch NAME` brings another branch into the main branch at a person's request — a
session branch with no upstream, often from its own worktree, or a nightly branch on origin.
From any checkout of the repository it works on the main checkout: the ordinary pass first, then
the branch merged into the main branch in a separate worktree, the main directory fast-forwarded
and the result pushed without force; the branch itself is never moved, deleted or checked out.
In a state file (`bring.state_files` of the configuration, with an `id:` in its front matter) that
both sides changed since the fork, the main branch's version wins whole when its last commit there
has a strictly newer author date than the branch's last commit there, and the merge commit's
message names it; every other file merges as a run merges it, and what the tools cannot settle
stops with a hand-off, as a run does.

Exit codes: 0 — `ok` or `pominiety` (nothing for the agent), 1 — `konflikt` (read the
hand-off file named on the last line), 2 — `blad`. The last line of output is always one
sentence saying what happened. Every `run` appends one `przebieg_synchronizacji` entry to
the events ledger. Contract: openspec/changes/synchronizacja-mechaniczna/; conventions and
reasoning: README.md next to this file.
"""
from __future__ import annotations

import argparse
import errno
import fnmatch
import importlib.util
import json
import os
import random
import re
import shutil
import stat
import string
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "config.yaml"
RUNNING_ENV = "SYNC_MECHANICAL_RUNNING"
OFF_ENV = "SYNC_MECHANICAL_OFF"   # a station that does not want a run after every commit sets it
# What git sets for a hook so that git commands inside it see the commit being made: during a
# partial commit GIT_INDEX_FILE names a temporary index that is gone once the commit is
# written. A run started from the post-commit hook must work on the real index.
GIT_HOOK_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_QUARANTINE_PATH",
                "GIT_NAMESPACE")
# How many times a run starts again when a commit moves the branch under it — the skill's
# own limit ("the third time, stop"). A session commits once per scope, so two in a row is
# ordinary; a branch that moves three times is work in progress, whose commit runs its own.
MAX_RESTARTS = 2
REF_NS = "refs/sync-mechanical"
RUN_DIR_NAME = "sync-mechanical"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # a hook on Windows must not flash a console
MARKER = "<<<<<<< "
EXIT = {"ok": 0, "pominiety": 0, "konflikt": 1, "blad": 2}
WRITE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
IN_PROGRESS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")

# Without `transcripts_module` and `index_lock_wait_s` the guard behaves as it did before
# Transcripts from every project directory, no wait for the index.
DEFAULTS = {
    "activity": {"window_minutes": 60, "transcripts": True, "files": True, "ignore": [],
                 "lock_stale_minutes": 30, "transcripts_module": None, "index_lock_wait_s": 0},
    "generated": {"keep_on_merge": [], "regions": [], "regen": [], "scopes": []},
    "append_only": [],
    "stamp_lines": [],
    "tools": {"resolve": None, "collisions": [], "duplicates": []},
    # Without `bring` no file is a state file: everything `bring` merges goes as a run merges it.
    "bring": {"state_files": []},
    "events": {"append": None, "entity": "."},
    "network_timeout_s": 180,
    "keep_days": 30,
    "tasks_contract": None,
}

# The subject of the merge commit a run makes, in the repository's commit convention. The
# manual path of the synchronisation skill (sa-sync-git) writes the same subject, so it has one
# home: here.
MERGE_SUBJECT = "chore(repo): scalenie z originem — {ahead} naszych i {behind} cudzych commitów, numery bez zmian"


def merge_subject(ahead: int, behind: int) -> str:
    return MERGE_SUBJECT.format(ahead=ahead, behind=behind)


# The subject of the merge commit `bring` makes; `{count}` is the branch's own commits the main branch lacked, merges
# left out (`git rev-list --count --no-merges M..B`).
BRING_SUBJECT = "chore(repo): wprowadzenie gałęzi {branch} — {count} commitów, numery bez zmian"


def bring_subject(branch: str, count: int) -> str:
    return BRING_SUBJECT.format(branch=branch, count=count)


# ─────────────────────────────── plumbing ───────────────────────────────

class Stop(Exception):
    """Ends a run with a result; raised from anywhere below `execute`."""

    def __init__(self, result: str, sentence: str, handoff: Path | None = None):
        super().__init__(sentence)
        self.result, self.sentence, self.handoff = result, sentence, handoff


class Retry(Exception):
    """The push was rejected because origin moved after the fetch."""


class Moved(Exception):
    """The branch moved between the fetch and the fast-forward: a commit landed during the run."""


def child_env(session: bool = True) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in GIT_HOOK_ENV}
    env[RUNNING_ENV] = "1"            # a hook fired by our own commit must not start a second run
    env["GIT_TERMINAL_PROMPT"] = "0"  # no credential prompt in a hook
    env["GIT_EDITOR"] = "true"
    env["GIT_SEQUENCE_EDITOR"] = "true"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if not session:
        env.pop("CLAUDE_CODE_SESSION_ID", None)
    return env


def run_cmd(args: list[str], cwd: Path, *, input: str | None = None, timeout: float | None = None) \
        -> subprocess.CompletedProcess:
    """Bytes in and out, decoded here: a text-mode pipe on Windows turns every `\\n` written to
    the child into `\\r\\n`, and `update-index --index-info` then stages a path ending in `\\r`."""
    try:
        r = subprocess.run(args, cwd=str(cwd), input=input.encode("utf-8") if input is not None else None,
                           capture_output=True, env=child_env(), timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"przekroczony czas ({timeout:.0f} s)")
    except OSError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))

    def text(b: bytes) -> str:
        return b.decode("utf-8", errors="replace").replace("\r\n", "\n")

    return subprocess.CompletedProcess(args, r.returncode, text(r.stdout), text(r.stderr))


def git(cwd: Path, *args: str, check: bool = True, timeout: float | None = None,
        input: str | None = None) -> subprocess.CompletedProcess:
    r = run_cmd(["git", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args], cwd,
                input=input, timeout=timeout)
    if check and r.returncode:
        raise Stop("blad", f"Synchronizacja przerwana błędem gita ({' '.join(args[:2])}): {one_line(r.stderr)}")
    return r


def out(cwd: Path, *args: str) -> str:
    return git(cwd, *args).stdout.strip()


def one_line(text: str, limit: int = 160) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def short(sha: str | None) -> str | None:
    return sha[:12] if sha else None


def load_config(path: Path) -> dict:
    import yaml
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    cfg = json.loads(json.dumps(DEFAULTS))
    for key, value in data.items():
        if isinstance(value, dict) and isinstance(cfg.get(key), dict):
            cfg[key].update(value)
        else:
            cfg[key] = value
    return cfg


def script_cmd(spec: list[str] | str, root: Path, values: dict) -> list[str]:
    """A configured command: a Python script (relative to the synchronised root, or absolute)
    and its arguments. Started with this interpreter — the one tools/py chose."""
    parts = [spec] if isinstance(spec, str) else list(spec)
    parts = [p.format(**values) if "{" in p else p for p in parts]
    script = Path(parts[0])
    if not script.is_absolute():
        script = root / script
    return [sys.executable, str(script), *parts[1:]]


def new_run_id(now: datetime) -> str:
    tail = "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    return now.strftime("%Y%m%dT%H%M%SZ") + "-" + tail


def run_time(name: str) -> datetime | None:
    try:
        return datetime.strptime(name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def rel_key(path: str) -> str:
    """A repository path as a comparison key: forward slashes, and case-folded where the file
    system ignores case."""
    path = path.replace("\\", "/")
    return path.lower() if os.name == "nt" else path


def path_key(path) -> str:
    """A path on disk as a comparison key: absolute, symlinks resolved, case-folded where the
    file system ignores case. Git records a worktree by its real path, and on macOS the
    temporary directory `/var/folders/…` is `/private/var/folders/…`: compared as given, a
    stopped run's worktree never matched what `git worktree list` prints, so later runs did not
    see it waiting."""
    return os.path.normcase(os.path.realpath(path))


def matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def rmtree(path: Path) -> None:
    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=onerror)


# ─────────────────────────────── the repository ───────────────────────────────

@dataclass
class Repo:
    root: Path            # the main working directory
    git_dir: Path         # its own git dir (index, rebase state)
    common_dir: Path      # shared across worktrees (refs, run dirs, lock)
    branch: str
    remote: str
    remote_branch: str    # the branch name on the remote
    upstream: str         # refs/remotes/<remote>/<branch>


def main_branch() -> str:
    """The repository's main branch on origin. Its one home is `main_branch` in
    tools/deployment/deployment.yaml, read by that tool's reader (DEPLOYMENT_MAIN_BRANCH overrides
    it, `main` without either). The reader is located beside this tool's folder at the time of the
    call, so that a run, which never asks for the main branch, does not depend on it."""
    reader = HERE.parent / "deployment"
    if not (reader / "deployment.py").is_file():
        raise Stop("blad", f"Gałąź główna nieustalona: brak czytnika konfiguracji wdrożenia ({reader}).")
    if str(reader) not in sys.path:
        sys.path.insert(0, str(reader))
    import deployment  # noqa: PLC0415 — located at run time, see above
    try:
        return deployment.main_branch()
    except deployment.DeploymentError as exc:
        raise Stop("blad", f"Gałąź główna nieustalona: {one_line(str(exc))}") from None


def default_upstream_spec(settings: dict | None) -> str:
    """`remote/branch` a session branch that tracks nothing is read against: `default_upstream`
    of the `session_start` settings when they name one, else origin's main branch (`main_branch`).
    One home for the session-start hook (start.py, `upstream_of`) and the heartbeat's signal."""
    spec = str((settings or {}).get("default_upstream") or "").strip()
    return spec or f"origin/{main_branch()}"


def default_upstream(root: Path, cfg: dict | None) -> tuple[str, str] | None:
    """(remote, branch) of the default upstream (`default_upstream_spec`) — what a session branch
    that tracks nothing is read against, as the session-start hook does (start.py, `upstream_of`).
    None when it names a remote this repository does not have."""
    spec = default_upstream_spec((cfg or {}).get("session_start"))
    remote, _, branch = spec.partition("/")
    if remote and branch and remote in git(root, "remote", check=False).stdout.split():
        return remote, branch
    return None


def locate(cwd: Path, cfg: dict | None = None) -> Repo:
    r = git(cwd, "rev-parse", "--show-toplevel", check=False)
    if r.returncode:
        raise Stop("blad", "Synchronizacja niemożliwa: katalog nie leży w repozytorium gita.")
    root = Path(r.stdout.strip())
    git_dir = Path(out(root, "rev-parse", "--absolute-git-dir"))
    common = Path(out(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    b = git(root, "symbolic-ref", "-q", "--short", "HEAD", check=False)
    if b.returncode:
        busy = [n for n in IN_PROGRESS if (git_dir / n).exists()]
        if busy:
            raise Stop("pominiety", f"{SKIPPED}{REASON_GIT_OP} ({busy[0]}).")
        raise Stop("blad", "Synchronizacja niemożliwa: główny katalog stoi na odłączonym HEAD, nie na gałęzi.")
    branch = b.stdout.strip()
    remote = git(root, "config", f"branch.{branch}.remote", check=False).stdout.strip()
    merge = git(root, "config", f"branch.{branch}.merge", check=False).stdout.strip()
    if not remote or not merge or remote == ".":
        # A session in a linked worktree works on a branch that tracks nothing. Only a caller that
        # passes `cfg` — the heartbeat's signal — reads such a branch against the default
        # upstream; a run never synchronises it.
        fallback = default_upstream(root, cfg) if cfg is not None else None
        if fallback is None:
            raise Stop("blad", f"Synchronizacja niemożliwa: gałąź {branch} nie śledzi gałęzi na originie.")
        remote, remote_branch = fallback
    else:
        remote_branch = merge.removeprefix("refs/heads/")
    return Repo(root, git_dir, common, branch, remote, remote_branch, f"refs/remotes/{remote}/{remote_branch}")


def main_checkout(cwd: Path) -> Path:
    """The repository's main working directory, whatever `cwd` is — the main checkout or one of its linked worktrees:
    the first entry of `git worktree list --porcelain`. `bring`, and the `land` of a run `bring` stopped, work there,
    since a session may call them from its own worktree on a branch with no upstream."""
    r = git(cwd, "worktree", "list", "--porcelain", check=False)
    first = next((line[len("worktree "):] for line in r.stdout.splitlines() if line.startswith("worktree ")), None)
    if r.returncode or not first:
        raise Stop("blad", "Synchronizacja niemożliwa: katalog nie leży w repozytorium gita.")
    return Path(first)


# The branch name `bring` accepts — the pattern of `BRANCH_NAME` in `tools/sync-episode/episode.py`. The name goes into sentences and into `handoff.md` as part of a command an agent runs (`sync.py bring
# --branch <name>`), and `git check-ref-format` lets through characters a shell reads (`$`, `(`, `;`, `|`, `&`, a
# backtick, quotes) — so a name outside the pattern is refused before it reaches any of them.
BRING_NAME = re.compile(r"^(?!.*\.\.)(?!.*//)(?!.*/$)(?!.*\.lock$)(?!.*@\{)[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")


def not_brought(name: str) -> str:
    """The words a stop before the branch's merge adds to its sentence: the branch was not brought, and — for a name
    `BRING_NAME` lets through — the command that brings it once the stop is settled. A name outside the pattern is
    never echoed into a command an agent may run."""
    if BRING_NAME.fullmatch(name or ""):
        return (f" Gałąź {name} nie została wprowadzona — po rozstrzygnięciu uruchom "
                f"`sync.py bring --branch {name}` jeszcze raz.")
    return " Gałąź nie została wprowadzona."


def resolve_branch(repo: Repo, name: str) -> tuple[str, str]:
    """(ref, sha) of the branch `bring` brings in: a local branch, then `<remote>/<branch>` named in full, then the
    branch on the repository's remote — the first that exists. Refused with `blad`, before anything moves: a name
    outside `BRING_NAME` or one git takes for no branch name, one nothing answers to, and the current branch or its
    upstream."""
    if not BRING_NAME.fullmatch(name or "") or \
            git(repo.root, "check-ref-format", "--branch", name, check=False).returncode:
        raise Stop("blad", f"Wprowadzenie gałęzi przerwane: „{name}” nie jest nazwą gałęzi.")
    remotes = git(repo.root, "remote", check=False).stdout.split()
    candidates = [f"refs/heads/{name}"]
    if "/" in name and name.split("/", 1)[0] in remotes:
        candidates.append(f"refs/remotes/{name}")
    candidates.append(f"refs/remotes/{repo.remote}/{name}")
    for ref in candidates:
        found = git(repo.root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", check=False)
        sha = found.stdout.strip()
        if found.returncode or not sha:
            continue
        if ref in (f"refs/heads/{repo.branch}", repo.upstream):
            raise Stop("blad", f"Wprowadzenie gałęzi przerwane: {name} to bieżąca gałąź albo jej upstream — do tego "
                               "służy `sync.py run --operator`.")
        return ref, sha
    raise Stop("blad", f"Wprowadzenie gałęzi przerwane: gałąź {name} nie istnieje ani lokalnie, ani na {repo.remote}.")


def fetch_age(root: Path, upstream: str, ref: str, tip: str) -> float | None:
    """Seconds since `ref` last took its value from the remote, told without the network; None
    when that cannot be told. The session-start hook (start.py) fetches then, and the heartbeat's
    `git-state` signal shows no number — one home, so that both read the same age.

    This worktree's FETCH_HEAD tells it while it holds `tip` for the branch: a fetch empties the
    file before it reaches the network, so an empty one is the trace of a fetch that failed, and
    one with another tip predates the ref's last move. A worktree that has never fetched has no
    FETCH_HEAD of its own — git keeps one per worktree, and in a linked worktree `.git` is a file,
    hence `--git-path` — and then the newest entry of the ref's reflog answers, by the time of the
    entry, never by the commit's: a fetch that moved the ref and a push leave one, a fetch that
    brought nothing leaves none, so the reflog can make the reading only older than it is. The
    file is stat'ed before it is read and the clock is read after both, so that a fetch running in
    between can only make the reading older too; a time in the future — a clock set back since —
    tells nothing."""
    if not tip:
        return None
    found = git(root, "rev-parse", "--path-format=absolute", "--git-path", "FETCH_HEAD", check=False)
    where = found.stdout.strip()
    if found.returncode or not where or "\n" in where:
        return None
    path = Path(where)
    if not path.is_absolute():
        path = root / path
    try:
        when: float | None = path.stat().st_mtime
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        # --date=unix makes the reflog selector carry the entry's time: origin/<branch>@{1760530000}
        logged = git(root, "log", "-g", "-1", "--date=unix", "--format=%gd", ref, check=False)
        entry = re.search(r"@\{(\d+)\}$", logged.stdout.strip()) if logged.returncode == 0 else None
        when = float(entry.group(1)) if entry else None
    except OSError:
        return None
    else:
        held = False
        for line in lines:
            sha, _, rest = line.partition("\t")
            held = held or (sha == tip and rest.partition("\t")[2].startswith(f"branch '{upstream}' of "))
        if not held:
            return None
    if when is None:
        return None
    age = time.time() - when
    return age if age >= 0 else None


# ─────────────────────────────── the activity guard ───────────────────────────────

def projects_dirs(root: Path | None = None, cfg: dict | None = None) -> list[Path]:
    """The folders the guard looks for transcripts in. With `root` and `cfg`, the session register's
    (`projects_dirs` of `activity.transcripts_module`): the `projects/` of every config folder of the
    station, so a run sees the sessions of every account, whichever account started it — and a run the
    scheduler started, with no CLAUDE_CONFIG_DIR at all, sees the second account's too. Otherwise, or
    when the configuration names no such module, the one of CLAUDE_CONFIG_DIR, else ~/.claude."""
    if root is not None and cfg is not None:
        try:
            module = transcripts_module(root, cfg)
        except Stop:
            module = None
        if module is not None and hasattr(module, "projects_dirs"):
            return list(module.projects_dirs())
    base = os.environ.get("CLAUDE_CONFIG_DIR")
    return [(Path(base) if base else Path.home() / ".claude") / "projects"]


def transcripts_module(root: Path, cfg: dict):
    """The session register's module the configuration names (`activity.transcripts_module`), or
    None when it names none."""
    spec = cfg["activity"].get("transcripts_module")
    if not spec:
        return None
    path = Path(spec) if Path(spec).is_absolute() else root / spec
    if not path.is_file():
        raise Stop("blad", f"nie ma modułu katalogów transkryptów (activity.transcripts_module): {path.as_posix()}")
    return load_module(path, "sessions_transcripts_for_sync")


def repo_transcript_dirs(root: Path, cfg: dict) -> list[Path] | None:
    """The transcript directories of this repository — its main checkout and every worktree,
    live or gone — from the module the configuration names (`activity.transcripts_module`): the
    session register's, which sweeps by the same boundary, so the harness's naming rule has one
    home. None when the configuration names no module: then every project directory counts."""
    module = transcripts_module(root, cfg)
    return module.repo_dirs(root) if module is not None else None


# A session's end, as its register entry records it, is whole seconds; its transcript's lines are
# milliseconds — the last line of work falls inside the second the entry names.
END_SLACK_S = 1.0


def ended_sessions(root: Path, cfg: dict):
    """When a session ended — `ended(sid, transcript directory)` gives its end, or None — from the module the
    configuration names, when it can answer (`ended_at`). None when it cannot, or the configuration names no module:
    then every fresh transcript counts, as before. A question it fails to answer is no end."""
    module = transcripts_module(root, cfg)
    if module is None or not hasattr(module, "ended_at"):
        return None

    def ended(sid: str, directory: Path) -> float | None:
        try:
            return module.ended_at(root, sid, directory)
        except Exception:  # noqa: BLE001 — no answer means no end: the transcript counts
            return None

    return ended


def last_work_time(path: Path, chunk: int = 1 << 16) -> float | None:
    """When the session behind a transcript last worked: the top-level `timestamp` of the newest
    line that carries one — a prompt, a reply, a tool result, a hook, a queued message. The app
    appends lines with no `timestamp` to an idle session's transcript — the artifact watch's
    ledger (`artifact-autoreact-ledger`, `artifact-comment-monitor`), the cost, the title, the
    mode — and they move the file's time without the session doing anything: on 11.10 a session
    from 10.10 stood the sync down after the move of departments for that alone. None
    when no line carries a time, and the caller falls back on the file's time — the guard errs
    towards standing down. Reads the file from its end, a growing chunk at a time."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            while True:
                start = max(0, size - chunk)
                handle.seek(start)
                lines = handle.read(size - start).split(b"\n")
                if start:
                    lines = lines[1:]          # the first line of a chunk may be cut
                for raw in reversed(lines):
                    if b'"timestamp"' not in raw:
                        continue
                    try:
                        stamp = json.loads(raw).get("timestamp")
                        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
                    except (ValueError, AttributeError, TypeError):
                        continue
                if not start:
                    return None
                chunk *= 4
    except OSError:
        return None


def fresh_transcripts(window_s: float, own: str | None, now: float,
                      dirs: list[Path] | None = None, ended=None) -> list[tuple[str, float]]:
    """Transcripts of other sessions written inside the window, from `dirs` — this repository's
    transcript directories — or from every project directory when `dirs` is None. A session in
    another repository does not write this checkout; a report it appends to one of our task
    files leaves that file dirty, and the files signal sees it there. The own session
    and its subagents (`<own>.jsonl`, `<own>/subagents/…`) do not count. A transcript written
    inside the window counts by the time of its newest line of work (`last_work_time`), so the
    app's bookkeeping in an idle session's transcript does not make it a working one.

    Nor does a session that ended (`ended`, from `ended_sessions`): the end its register entry
    records, with no work in the transcript after it. Before 22.10 its transcript stood the next
    session's run down for the rest of the window (finding 5 of the trial on a client
    repository); a session that worked after the recorded end counts as before."""
    ends: dict[str, float | None] = {}
    found: dict[str, float] = {}
    stack = [d for d in (projects_dirs() if dirs is None else dirs) if d.is_dir()]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if e.is_dir(follow_symlinks=False):
                if e.name != "tool-results":
                    stack.append(Path(e.path))
                continue
            if not e.name.endswith(".jsonl") or (own and own in e.path):
                continue
            try:
                age = now - e.stat().st_mtime
            except OSError:
                continue
            if age <= window_s:
                p = Path(e.path)
                worked = last_work_time(p)
                if worked is not None:
                    age = max(age, now - worked)
                    if age > window_s:
                        continue
                sub = p.parent.name == "subagents"
                sid = p.parent.parent.name if sub else p.stem
                if ended is not None:
                    if sid not in ends:
                        ends[sid] = ended(sid, p.parent.parent.parent if sub else p.parent)
                    # `now - age`: the newest line of work, or the file's time when none has one.
                    if ends[sid] is not None and now - age <= ends[sid] + END_SLACK_S:
                        continue
                found[sid] = min(age, found.get(sid, age))
    return sorted(found.items(), key=lambda kv: kv[1])


def own_written_files(root: Path, own: str | None) -> set[str]:
    """Repository paths the own session wrote with a file-writing tool, read from its
    transcript and its subagents' — so the guard does not stand the run down on its caller's
    own uncommitted work. A file the session wrote from the shell is not seen here, and then
    it does count: the guard errs towards standing down."""
    if not own:
        return set()
    files = [p for base in projects_dirs()
             for p in (*base.glob(f"*/{own}.jsonl"), *base.glob(f"*/{own}/subagents/*.jsonl"))]
    root_norm = path_key(root)
    written: set[str] = set()
    for path in files:
        try:
            handle = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with handle:
            for line in handle:
                if '"tool_use"' not in line or ("file_path" not in line and "notebook_path" not in line):
                    continue
                try:
                    content = json.loads(line).get("message", {}).get("content")
                except (ValueError, AttributeError):
                    continue
                if not isinstance(content, list):
                    continue
                for item in content:
                    if not (isinstance(item, dict) and item.get("type") == "tool_use"
                            and item.get("name") in WRITE_TOOLS):
                        continue
                    inp = item.get("input") or {}
                    target = inp.get("file_path") or inp.get("notebook_path")
                    if not isinstance(target, str):
                        continue
                    absolute = path_key(target)
                    if absolute.startswith(root_norm + os.sep):
                        written.add(rel_key(os.path.relpath(absolute, root_norm)))
    return written


@dataclass
class Dirty:
    path: str
    code: str      # the two-letter porcelain status
    orig: str | None = None

    @property
    def staged(self) -> bool:
        return self.code[0] not in " ?!"


def dirty_files(root: Path) -> list[Dirty]:
    parts = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout.split("\0")
    items: list[Dirty] = []
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path, orig = entry[:2], entry[3:], None
        if code[0] in "RC":
            orig = parts[i] if i < len(parts) else None
            i += 1
        items.append(Dirty(path, code, orig))
    return items


def strip_regions(text: str, markers: list) -> str:
    """The text with the inside of every generated region emptied, so that two versions
    compare equal when they differ only there."""
    text = text.replace("\r\n", "\n")
    for start, end in markers:
        text = re.sub(re.escape(start) + r".*?" + re.escape(end), lambda _m: start + end, text, flags=re.S)
    return text


def generated_dirty(root: Path, dirty: list[Dirty], cfg: dict) -> set[str]:
    """Dirty files that carry no work of their own: a file generated whole (`keep_on_merge`), or
    a file with generated regions (`generated.regions`) that differs from HEAD only inside them.
    The hooks of every commit regenerate them in the main directory from whatever work is in
    progress there, so their date says when somebody last committed, not that somebody is
    writing them — the work they reflect is a file of its own, and the guard sees it there.
    Only a change in the working tree counts as such: a staged one is somebody's commit in the
    making."""
    gen = cfg["generated"]
    whole = list(gen.get("keep_on_merge") or [])
    regions = list(gen.get("regions") or [])
    found = set()
    for d in dirty:
        if d.code != " M":
            continue
        if matches(d.path, whole):
            found.add(d.path)
            continue
        rule = next((r for r in regions if fnmatch.fnmatch(d.path, r["pattern"])), None)
        if rule is None:
            continue
        head = show_blob(root, f"HEAD:{d.path}")
        try:
            work = (root / d.path).read_bytes()
        except OSError:
            continue
        if head is not None and strip_regions(head.decode("utf-8", errors="replace"), rule["markers"]) \
                == strip_regions(work.decode("utf-8", errors="replace"), rule["markers"]):
            found.add(d.path)
    return found


def fresh_dirty(root: Path, dirty: list[Dirty], window_s: float, own_files: set[str], own: str | None,
                ignore: list[str], now: float, generated: set[str] = frozenset()) -> list[tuple[str, float]]:
    found = []
    for d in dirty:
        if rel_key(d.path) in own_files or (own and own in d.path) or matches(d.path, ignore) \
                or d.path in generated:
            continue
        try:
            age = now - (root / d.path).stat().st_mtime
        except OSError:
            continue  # a deletion carries no date
        if age <= window_s:
            found.append((d.path, age))
    return sorted(found, key=lambda kv: kv[1])


# The sentences of a run that stood down. The `stats` mode reads the reasons back from the
# ledger entries, so they are written in one place.
SKIPPED = "Synchronizacja pominięta: "
REASON_GIT_OP = "w głównym katalogu trwa operacja gita"
REASON_SESSIONS = "pracują inne sesje"
REASON_FILES = "świeże zmiany w katalogu roboczym spoza tej sesji"
REASON_LOCK = "trwa inny przebieg synchronizacji"
REASON_MOVED = "gałąź przesuwała się w trakcie"
REASON_GENERATED = "plik generowany z pracy w toku leży na drodze zmian z originu"


def wait_for_index(git_dir: Path, wait_s: float, step: float = 0.1) -> float:
    """Seconds spent waiting, at most `wait_s`, for another git process to release the index. A
    run from the hook starts right after a commit, while the rest of the post-commit hook and
    other sessions' git commands still hold the index for a moment — 488 of 1187 skipped runs
    up to 08.10 found `index.lock`. No wait while a rebase, merge, cherry-pick or
    revert is under way: that one does not end in seconds."""
    lock = git_dir / "index.lock"
    if wait_s <= 0 or not lock.exists() or any((git_dir / n).exists() for n in IN_PROGRESS):
        return 0.0
    started = time.monotonic()
    while lock.exists():
        waited = time.monotonic() - started
        if waited >= wait_s:
            break
        time.sleep(min(step, wait_s - waited))
    return time.monotonic() - started


def guard(repo: Repo, cfg: dict, own: str | None, now: float, *, operator: bool = False) \
        -> tuple[list[str], list[Dirty]]:
    """The reasons to stand down — empty when nothing is writing. An operation that detached
    HEAD already stopped the run in `locate`; another sync run is the lock in `execute`. A held
    index is waited for first, up to `activity.index_lock_wait_s`. With `operator` a person asked
    for this run, so only a git operation under way stops it: other sessions and fresh files say
    somebody is working, and the fast-forward leaves their files alone or refuses."""
    act = cfg["activity"]
    window = float(act["window_minutes"]) * 60
    reasons = []
    waited = wait_for_index(repo.git_dir, float(act.get("index_lock_wait_s") or 0))
    now += waited
    busy = [n for n in ("index.lock", *IN_PROGRESS) if (repo.git_dir / n).exists()]
    if busy:
        after = f" po {waited:.0f} s czekania" if busy[0] == "index.lock" and waited else ""
        reasons.append(f"{REASON_GIT_OP} ({busy[0]}{after})")
    if act.get("transcripts") and not operator:
        sessions = fresh_transcripts(window, own, now, repo_transcript_dirs(repo.root, cfg),
                                     ended_sessions(repo.root, cfg))
        if sessions:
            reasons.append(f"{REASON_SESSIONS} ({listing([(sid[:8], age) for sid, age in sessions])})")
    dirty = dirty_files(repo.root)
    if act.get("files") and not operator:
        fresh = fresh_dirty(repo.root, dirty, window, own_written_files(repo.root, own), own,
                            list(act.get("ignore") or []), now, generated_dirty(repo.root, dirty, cfg))
        if fresh:
            reasons.append(f"{REASON_FILES} ({listing(fresh)})")
    return reasons, dirty


def listing(items: list[tuple[str, float]]) -> str:
    """The three youngest of what the guard found, with their age — the shape `read_skip` reads back."""
    listed = ", ".join(f"{what} {age / 60:.0f} min temu" for what, age in items[:3])
    return listed + (f" i {len(items) - 3} kolejnych" if len(items) > 3 else "")


def os_lock(fd: int, wait_s: float = 0.0) -> bool | None:
    """The operating system's exclusive lock on an open file, tried for at most `wait_s`: held
    while the process lives — asleep with the laptop too — and gone the moment it ends, crash and
    reboot included. True: taken; False: another process holds it; None: this file system has
    no such lock (NFS without locks, some network or FUSE mounts), so the caller falls back to
    the file's age. On Windows it is the file's first byte, read and written through `fd` only."""
    try:
        import fcntl
    except ImportError:  # Windows
        import msvcrt
        fcntl = None
    held = (errno.EACCES, errno.EDEADLK) if fcntl is None else (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES)
    deadline = time.monotonic() + wait_s
    while True:
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError as exc:
            if exc.errno not in held:
                return None
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)


def os_unlock(fd: int) -> None:
    """Let the lock go before the file is closed — Windows frees a lock left at close only after
    a delay of its own, and the next run would find it held meanwhile."""
    try:
        import fcntl
    except ImportError:  # Windows
        import msvcrt
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


HELD_MARK = "os-lock"


class Lock:
    """One run at a time per repository: a file in the shared git dir, held under the operating
    system's lock for the whole run (`os_lock`). Whether its holder lives is the lock, not the
    file's age: a run frozen by the laptop's sleep keeps it, a run that crashed or a machine that
    rebooted lets it go at once, and a dead lock is taken over in place, so two runs that found it
    dead together cannot both hold it. 12.11.2026: a run started in a two-second dark wake at 06:36
    froze until 07:19; the next run took its file, 43 minutes old by the wall clock, for dead,
    both landed the same result at once and the loser stopped the morning's exchange. A file
    without the mark (`HELD_MARK`) comes from a run of the older code or from a file system with
    no such lock, and is aged by its time as before; an empty file is one another run has just
    created."""

    def __init__(self, repo: Repo, stale_minutes: float):
        self.path = repo.common_dir / "sync-mechanical.lock"
        self.stale = stale_minutes * 60
        self.held = False
        self.note = ""
        self.fd: int | None = None
        self.os_locked = False

    def same_file(self, fd: int) -> bool:
        """The path still names the file this descriptor holds — not one unlinked meanwhile. On
        Windows a file another process holds open cannot be removed or replaced, so there is
        nothing to check, and its file ids are not trusted to match (ReFS)."""
        if os.name == "nt":
            return self.path.exists()
        try:
            here, there = os.fstat(fd), os.stat(self.path)
        except OSError:
            return False
        return (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino)

    def take(self, fd: int, os_locked: bool) -> bool:
        self.fd, self.held, self.os_locked = fd, True, os_locked
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        mark = f" {HELD_MARK}" if os_locked else ""
        os.write(fd, f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}{mark}\n".encode("utf-8"))
        return True

    def contents(self, fd: int) -> tuple[str, float]:
        """The file's text, read through the descriptor that holds it, and its age in seconds."""
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            return os.read(fd, 4096).decode("utf-8", errors="replace"), time.time() - os.fstat(fd).st_mtime
        except OSError:
            return "", 0.0

    def let_go(self, fd: int, os_locked: bool | None) -> None:
        if os_locked:
            os_unlock(fd)
        os.close(fd)

    def acquire(self) -> bool:
        for _ in range(3):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                pass
            else:
                # Created here: a run that opened it in the instant since only looks and lets go.
                got = os_lock(fd, 5.0)
                if got is None:
                    return self.take(fd, False)
                if got and self.same_file(fd):
                    return self.take(fd, True)
                if self.same_file(fd):
                    self.path.unlink(missing_ok=True)
                self.let_go(fd, got)
                continue
            try:
                fd = os.open(self.path, os.O_RDWR)
            except FileNotFoundError:
                continue
            except OSError:
                if self.aged_out():
                    continue
                return False
            got = os_lock(fd)
            if got is False:
                os.close(fd)
                return False
            if not self.same_file(fd):
                self.let_go(fd, got)
                continue
            text, age = self.contents(fd)
            if got is None:
                # No lock from this file system: by the file's age, as before it, and replaced.
                self.let_go(fd, got)
                if self.aged_out():
                    continue
                return False
            if HELD_MARK in text.split():
                self.note = "zdjęta blokada synchronizacji po przebiegu, który już nie działa"
                return self.take(fd, True)
            if age < self.stale:
                # Just created by another run, or held by a run of the older code.
                self.let_go(fd, got)
                return False
            self.note = f"zdjęta martwa blokada synchronizacji sprzed {age / 60:.0f} min"
            return self.take(fd, True)
        return False

    def aged_out(self) -> bool:
        """A lock judged by its file's time alone (a file this process cannot open, a file system
        with no lock): removed when it is past the limit — True when it is gone, worth a new try."""
        try:
            age = time.time() - self.path.stat().st_mtime
        except OSError:
            return True
        if age < self.stale:
            return False
        try:
            self.path.unlink()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        self.note = f"zdjęta martwa blokada synchronizacji sprzed {age / 60:.0f} min"
        return True

    def busy(self) -> bool:
        """Whether a live run holds the lock — what the session-start fetch asks before it runs
        beside one. Takes nothing: it holds the lock for an instant and lets it go."""
        try:
            fd = os.open(self.path, os.O_RDWR)
        except FileNotFoundError:
            return False
        except OSError:
            try:
                return time.time() - self.path.stat().st_mtime < self.stale
            except OSError:
                return False
        got = os_lock(fd)
        if got is False:
            os.close(fd)
            return True
        text, age = self.contents(fd)
        self.let_go(fd, got)
        if got and HELD_MARK in text.split():
            return False
        return age < self.stale

    def release(self) -> None:
        if not self.held:
            return
        fd, self.fd, self.held = self.fd, None, False
        if os.name == "nt":
            # Windows does not remove a file somebody holds open, the next run among them.
            self.let_go(fd, self.os_locked)
            try:
                self.path.unlink()
            except OSError:
                pass
            return
        if self.same_file(fd):
            self.path.unlink(missing_ok=True)
        self.let_go(fd, self.os_locked)


# ─────────────────────────────── the run ───────────────────────────────

@dataclass
class Run:
    repo: Repo
    cfg: dict
    run_id: str
    now: datetime
    attempt: int = 1
    push_retried: bool = False
    log: list[str] = field(default_factory=list)
    run_dir: Path | None = None
    worktree: Path | None = None
    tmp: Path | None = None
    before: str | None = None
    after: str | None = None
    operator: bool = False
    # `bring`: {branch, ref, sha, origin} while the branch is being merged in — `origin` is the main branch, level with
    # origin, the merge stands on; what the branch phase landed once the main directory holds it; the state files whose
    # main-branch version was kept.
    bringing: dict | None = None
    brought: dict | None = None
    stale: list[str] = field(default_factory=list)

    def values(self, **extra) -> dict:
        # `{brought}`: the tip of the branch `bring` brings in; outside `bring` it is origin's, as `{upstream}`.
        v = {"root": str(self.repo.root), "upstream": self.repo.upstream,
             "brought": self.bringing["sha"] if self.bringing else self.repo.upstream}
        v.update(extra)
        return v

    def ref(self, name: str) -> str:
        suffix = "" if self.attempt == 1 else f"-{self.attempt}"
        return f"{REF_NS}/{self.run_id}/{name}{suffix}"

    def dir(self) -> Path:
        if self.run_dir is None:
            self.run_dir = self.repo.common_dir / RUN_DIR_NAME / self.run_id
            self.run_dir.mkdir(parents=True, exist_ok=True)
        return self.run_dir


def fetch(run: Run) -> None:
    r = git(run.repo.root, "fetch", run.repo.remote, check=False, timeout=float(run.cfg["network_timeout_s"]))
    if r.returncode:
        raise Stop("blad", f"Synchronizacja przerwana: pobranie z {run.repo.remote} nie powiodło się — {one_line(r.stderr)}")


def counts(root: Path, old: str, up: str, *, own_merges: bool = True) -> tuple[int, int]:
    """(ours, origin's) commits since the fork. `own_merges=False` leaves out merge commits on our
    side — the count the merge commit's subject gives: an unpushed merge of an earlier pass (a push
    raced) is no commit of ours."""
    return (int(out(root, "rev-list", "--count", *([] if own_merges else ["--no-merges"]), f"{up}..{old}")),
            int(out(root, "rev-list", "--count", f"{old}..{up}")))


def changed_between(root: Path, a: str, b: str) -> set[str]:
    raw = git(root, "diff", "--name-only", "-z", "--no-renames", a, b).stdout
    return {p for p in raw.split("\0") if p}


def show_blob(cwd: Path, spec: str) -> bytes | None:
    # `--`: `<rev>:<path>` is a revision only — an absent path with `[`, `?` or `*` in it read as a pathspec gave
    # an empty file and exit 0, not None (the review of 11.11).
    r = subprocess.run(["git", "show", spec, "--"], cwd=str(cwd), capture_output=True, env=child_env(),
                       creationflags=NO_WINDOW)
    return r.stdout if r.returncode == 0 else None


def save_version(base: Path, sub: str, path: str, data: bytes | None) -> str:
    if data is None:
        return "—"
    target = base / sub / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return f"{sub}/{path}"


def push(run: Run, sha: str) -> tuple[bool, str]:
    r = git(run.repo.root, "push", run.repo.remote, f"{sha}:refs/heads/{run.repo.remote_branch}", check=False,
            timeout=float(run.cfg["network_timeout_s"]))
    if r.returncode == 0:
        return True, ""
    rejected = any(s in r.stderr for s in ("rejected", "non-fast-forward", "fetch first"))
    return False, ("odrzucony" if rejected else one_line(r.stderr))


def run_tool(run: Run, spec, cwd: Path, **values) -> subprocess.CompletedProcess:
    return run_cmd(script_cmd(spec, cwd, run.values(**values)), cwd, timeout=600)


# ── hand-off ──

def land_command(wt: Path) -> str:
    return f"tools/py tools/sync-mechanical/sync.py land --worktree {wt.as_posix()}"


def conflict(run: Run, why: str, *, old: str, new: str | None = None, up: str | None = None,
             files: list | None = None, tool_output: tuple[str, str] | None = None) -> Stop:
    """Write everything the agent needs to finish or abandon the run into one file and return
    the Stop that ends the run on it. The refs it names are set here, so they always exist."""
    base = run.dir()
    repo = run.repo
    files = files or []
    git(repo.root, "update-ref", run.ref("ours"), old, check=False)
    if up:
        git(repo.root, "update-ref", run.ref("upstream"), up, check=False)
    if new:
        git(repo.root, "update-ref", run.ref("result"), new, check=False)
    refs = [f"`{run.ref('ours')}` (nasze commity sprzed przebiegu)"]
    bringing = run.bringing
    if up:
        refs.append(f"`{run.ref('upstream')}` ({'wprowadzana gałąź' if bringing else 'origin z pobrania'})")
    if new:
        refs.append(f"`{run.ref('result')}` (wynik)")
    if bringing:
        # A stop of `bring` merging another branch in: the main directory is level with origin, and nothing of the
        # branch went anywhere.
        branch_line = (f"- **Gałąź:** `{repo.branch}` ← `{bringing['ref']}` (wprowadzana gałąź, "
                       f"`{short(bringing['sha'])}`); origin `{repo.upstream}` zgodny z gałęzią przed scaleniem.")
        main_line = (f"- **Główny katalog:** zgodny z originem (`{short(bringing['origin'])}`) — wprowadzenie gałęzi go "
                     "nie zmieniło i niczego z niej nie wypchnęło.")
    else:
        branch_line = f"- **Gałąź:** `{repo.branch}` ↔ `{repo.upstream}`."
        main_line = ("- **Główny katalog:** nietknięty — gałąź, indeks i pliki są takie jak przed przebiegiem. "
                     "Nic nie wypchnięto.")
    lines = [
        "---",
        f"description: Przebieg synchronizacji mechanicznej {run.run_id} zatrzymany — co się zderzyło, "
        "gdzie leżą obie wersje i jak dokończyć.",
        "---",
        "",
        f"# Synchronizacja mechaniczna {run.run_id} — zatrzymana",
        "",
        f"- **Powód:** {why}.",
        branch_line,
        main_line,
        "- **Refy:** " + ", ".join(refs) + ".",
    ]
    wt = run.worktree
    merging = wt is not None and merge_in_progress(wt)
    # A run stopped before 11.10 rebased; its worktree may still stand with a rebase under way.
    rebasing = wt is not None and not merging and rebase_in_progress(wt)
    if wt is not None:
        label = ("z trwającym scaleniem" if merging else "z trwającym rebase'em" if rebasing
                 else "z wynikiem przebiegu")
        lines.append(f"- **Worktree {label}:** `{wt.as_posix()}`")
    if files:
        lines += ["", "## Pliki", "", "| Plik | Co się zderzyło | Wersje (w tym katalogu) |", "|---|---|---|"]
        for path, what, versions in files:
            lines.append(f"| `{path}` | {what} | {' · '.join(v if v == '—' else f'`{v}`' for v in versions)} |")
        lines += ["", "`ours/` — nasza strona, `theirs/` — origin, `base/` — wspólny przodek, "
                      "`working/` — plik z głównego katalogu, `result/` — wynik scalenia."]
    if tool_output:
        lines += ["", f"## Wyjście: {tool_output[0]}", "", "```", tool_output[1][:6000], "```"]
    lines += ["", "## Jak dokończyć", "",
              "Kiedy — teraz w tym czacie czy w nowym — rozstrzyga reguła R12 z doprecyzowaniem R17 "
              "(rejestr decyzji): konflikt zawsze dostaje decyzję, kiedy go rozwiązać. Doktryna rozstrzygania: "
              "skill `sa-sync-git`, kroki 5–8.", ""]
    if merging:
        lines.append(f"- **Dokończ w worktree:** rozstrzygnij pliki z tabeli w `{wt.as_posix()}`, potem "
                     f"`git -C {wt.as_posix()} add <files>` i `git -C {wt.as_posix()} commit --no-edit --cleanup=strip` "
                     "(temat commita scalającego zostaje, lista konfliktów z opisu znika); po scaleniu "
                     f"`{land_command(wt)}` (krok 8 skilla).")
        if any(MOVED_AND_CHANGED in what for _path, what, _versions in files):
            lines.append("- **Zadanie z rezerwacji przeniesione po jednej stronie, a zmienione po drugiej** — nie "
                         "`add`: rozstrzygnij je tak, jak mówi jego wiersz w tabeli (`git rm` starej ścieżki, zmianę "
                         "przenieś ręcznie); `add` starej ścieżki zostawi zadanie pod dwiema ścieżkami.")
    elif rebasing:
        lines.append(f"- **Dokończ w worktree:** rozstrzygnij pliki z tabeli w `{wt.as_posix()}`, potem "
                     f"`git -C {wt.as_posix()} add <files>` i `git -C {wt.as_posix()} rebase --continue`; po rebase'ie "
                     f"`{land_command(wt)}` (krok 8 skilla).")
    elif wt is not None:
        lines.append(f"- **Wynik czeka w worktree** `{wt.as_posix()}` — po usunięciu przyczyny "
                     f"`{land_command(wt)}` (krok 8 skilla).")
    if bringing:
        lines.append(f"- **Albo od nowa:** po porzuceniu worktree "
                     f"`tools/py tools/sync-mechanical/sync.py bring --branch {bringing['branch']}`.")
    else:
        lines.append("- **Albo od nowa:** `/sa-sync-git` — przebieg ręczny zaczyna od stanu gałęzi, nie od tego worktree.")
    if wt is not None:
        abort = (f"`git -C {wt.as_posix()} merge --abort`, potem " if merging
                 else f"`git -C {wt.as_posix()} rebase --abort`, potem " if rebasing else "")
        lines.append(f"- **Porzucenie worktree** (nic nie ginie — refy zostają): {abort}"
                     f"`git worktree remove --force {wt.as_posix()}`. Dopóki worktree istnieje, "
                     "kolejne przebiegi czekają na ten.")
    path = base / "handoff.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    state = {"run": run.run_id, "why": why, "old": old, "new": new, "upstream": up,
             "worktree": str(wt) if wt is not None else None,
             "files": [f[0] for f in files]}
    if bringing:
        # What `land` and the helper's episode read: this run brought a branch, and origin stood at `origin`.
        state["bring"] = {key: bringing[key] for key in ("branch", "ref", "sha", "origin")}
    (base / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    left = (f"gałąź {bringing['branch']} nie wprowadzona — nic z niej nie wypchnięto" if bringing
            else "główny katalog nietknięty, nic nie wypchnięto")
    sentence = f"Synchronizacja zatrzymana: {why} — {left}; do rozstrzygnięcia: {path.as_posix()}"
    return Stop("konflikt", sentence, path)


def live_worktrees(repo: Repo) -> set[str]:
    return {path_key(line[len("worktree "):])
            for line in git(repo.root, "worktree", "list", "--porcelain").stdout.splitlines()
            if line.startswith("worktree ")}


def stopped_worktree(state: Path) -> str | None:
    try:
        return json.loads(state.read_text(encoding="utf-8")).get("worktree")
    except (OSError, ValueError):
        return None


def pending_handoff(repo: Repo) -> Path | None:
    """A stopped run whose worktree still exists is waiting for the agent; a new run would only
    stop on the same thing again and leave a second worktree."""
    base = repo.common_dir / RUN_DIR_NAME
    if not base.is_dir():
        return None
    live = live_worktrees(repo)
    for state in sorted(base.glob("*/state.json"), reverse=True):
        wt = stopped_worktree(state)
        if wt and path_key(wt) in live:
            return state.parent / "handoff.md"
    return None


def run_state_for(repo, wt) -> dict | None:
    """The `state.json` of the stopped run whose worktree is `wt` — the newest one, and among them one a `bring`
    stopped (with the key `bring`) first; None when no run names it. `repo`: a Repo, or the git common directory."""
    common = repo.common_dir if isinstance(repo, Repo) else Path(repo)
    base = common / RUN_DIR_NAME
    if not base.is_dir():
        return None
    want = path_key(str(wt))
    first = None
    for state in sorted(base.glob("*/state.json"), reverse=True):
        try:
            data = json.loads(state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not data.get("worktree") or path_key(data["worktree"]) != want:
            continue
        if isinstance(data.get("bring"), dict):
            return data
        first = first or data
    return first


def prune(repo: Repo, keep_days: float, now: datetime) -> None:
    """Drop this tool's own refs and run directories past the retention — never a run whose
    worktree is still waiting."""
    cutoff = now - timedelta(days=keep_days)
    for ref in git(repo.root, "for-each-ref", "--format=%(refname)", REF_NS, check=False).stdout.split():
        when = run_time(ref[len(REF_NS) + 1:])
        if when and when < cutoff:
            git(repo.root, "update-ref", "-d", ref, check=False)
    base = repo.common_dir / RUN_DIR_NAME
    if not base.is_dir():
        return
    live = live_worktrees(repo)
    for d in base.iterdir():
        when = run_time(d.name)
        if not when or when >= cutoff:
            continue
        wt = stopped_worktree(d / "state.json")
        if wt and path_key(wt) in live:
            continue
        rmtree(d)


# ── the main directory ──

def staged_entries(root: Path, dirty: list[Dirty]) -> str:
    """The index entries of staged paths, as `update-index -z --index-info` input: a file taken
    out of the way of the fast-forward goes back with its staged version, which may exist nowhere
    else."""
    lines = []
    for d in dirty:
        if not d.staged:
            continue
        if d.code[0] == "D":
            lines.append(f"0 {'0' * 40}\t{d.path}")
            continue
        for entry in git(root, "ls-files", "-s", "-z", "--", d.path, check=False).stdout.split("\0"):
            if entry:
                lines.append(entry)
        if d.orig and d.code[0] == "R":
            lines.append(f"0 {'0' * 40}\t{d.orig}")
    return "".join(line + "\0" for line in lines)


def dirty_in_the_way(root: Path, dirty: list[Dirty], old: str, new: str) -> list[str]:
    changed = changed_between(root, old, new)
    return sorted({d.path for d in dirty if d.path in changed or (d.orig and d.orig in changed)})


@dataclass
class Cleared:
    """What `clear_the_way` took out of the way of the fast-forward."""
    copies: dict[str, bytes] = field(default_factory=dict)   # every cleared file, as it was
    tails: dict[str, bytes] = field(default_factory=dict)    # what an append-only file gets back
    stamps: dict[str, list[str]] = field(default_factory=dict)  # lines an automaton writes again, as they were on disk
    generated: list[str] = field(default_factory=list)       # what the generators write again
    staged: list[str] = field(default_factory=list)          # staged versions the move replaces
    index_info: str = ""


def clean_tail(root: Path, d: Dirty) -> bytes | None:
    """What an append-only file gained after HEAD — empty when the disk holds HEAD itself — or None when
    its change is anything else: a line edited or removed, a staged version that is neither a stage of the
    same appending nor an older version of the file (a beginning of HEAD, whose whole content HEAD holds)."""
    if d.code[0] not in " M" or d.code[1] not in " M":
        return None
    head = show_blob(root, f"HEAD:{d.path}")
    try:
        work = (root / d.path).read_bytes()
    except OSError:
        return None
    if head is None or not work.startswith(head) or (head and not head.endswith(b"\n")):
        return None
    if d.staged:
        index = show_blob(root, f":0:{d.path}")
        if index is None or not work.startswith(index) or not (index.startswith(head) or head.startswith(index)):
            return None
    return work[len(head):]


def differing_lines(root: Path, d: Dirty) -> list[tuple[str, str]] | None:
    """The pairs of lines (HEAD, disk) that differ in a file with as many lines on both sides, `\\r\\n`
    read as `\\n`; None when HEAD has no such file, the file cannot be read or is no strict UTF-8 on
    either side, or the number of lines differs."""
    head = show_blob(root, f"HEAD:{d.path}")
    if head is None:
        return None
    try:
        work = (root / d.path).read_bytes()
        head_lines = head.decode("utf-8").replace("\r\n", "\n").split("\n")
        work_lines = work.decode("utf-8").replace("\r\n", "\n").split("\n")
    except (OSError, UnicodeDecodeError):
        return None
    if len(head_lines) != len(work_lines):
        return None
    return [(h, w) for h, w in zip(head_lines, work_lines) if h != w]


def stamp_only(root: Path, d: Dirty, rules: list[dict]) -> bool:
    """Whether a file's whole change against HEAD is lines an automaton rewrites and nobody commits
    (`stamp_lines`): a change in the working tree only, of a path some rule's `pattern` matches, with as
    many lines as HEAD, at least one pair of lines differing and both sides of every differing pair
    matching (`re.match`) one of the expressions of the matching rules. A staged change, a renamed file,
    a line added or removed, any other line changed — False, and the fast-forward refuses as before."""
    if d.code != " M" or d.orig is not None:
        return False
    exprs = [e for rule in rules if fnmatch.fnmatch(d.path, rule["pattern"]) for e in (rule.get("lines") or [])]
    if not exprs:
        return False
    try:
        compiled = [re.compile(e) for e in exprs]
    except re.error:
        return False
    pairs = differing_lines(root, d)
    if not pairs:
        return False
    return all(any(c.match(h) for c in compiled) and any(c.match(w) for c in compiled) for h, w in pairs)


def clear_the_way(run: Run, old: str, new: str) -> Cleared:
    """Take off the path of the fast-forward what carries no work of its own: an append-only file
    (`append_only`) with a clean tail, which the new version takes on unchanged; a file that differs
    from HEAD only in lines an automaton rewrites (`stamp_lines`), which goes back to HEAD for good,
    since the automaton's next run writes the line again — in every mode, as nobody commits it; and —
    for a person's run, which does not wait for the commit that would regenerate them — generated
    files. All or nothing: with any other file in the way nothing is touched and the fast-forward
    refuses on all of them as they are."""
    root = run.repo.root
    dirty = dirty_files(root)
    in_way = dirty_in_the_way(root, dirty, old, new)
    cleared = Cleared()
    if not in_way:
        return cleared
    by_path = {d.path: d for d in dirty}
    generated = generated_dirty(root, dirty, run.cfg) if run.operator else set()
    patterns = list(run.cfg.get("append_only") or [])
    rules = list(run.cfg.get("stamp_lines") or [])
    for path in in_way:
        d = by_path.get(path)
        tail = clean_tail(root, d) if d is not None and matches(path, patterns) else None
        if tail is not None:
            cleared.tails[path] = tail
        elif d is not None and stamp_only(root, d, rules):
            cleared.stamps[path] = [w.replace("\r", "") for _h, w in differing_lines(root, d) or []]
        elif path in generated:
            cleared.generated.append(path)
        else:
            return Cleared()
    paths = [*cleared.tails, *cleared.stamps, *cleared.generated]
    for path in paths:
        cleared.copies[path] = (root / path).read_bytes()
        save_version(run.dir(), "cleared", path, cleared.copies[path])
    cleared.staged = [p for p in paths if by_path[p].staged]
    cleared.index_info = staged_entries(root, [by_path[p] for p in cleared.staged])
    restored = git(root, "restore", "--source=HEAD", "--staged", "--worktree", "--", *paths, check=False)
    if restored.returncode:
        put_back(run, cleared)
        return Cleared()
    return cleared


def put_back(run: Run, cleared: Cleared) -> None:
    """The fast-forward did not happen: every cleared file as it was, staged version included."""
    root = run.repo.root
    for path, data in cleared.copies.items():
        (root / path).write_bytes(data)
    if cleared.index_info:
        restored = git(root, "update-index", "-z", "--index-info", check=False, input=cleared.index_info)
        if restored.returncode:
            run.log.append(f"uwaga: nie przywrócono zastagowania ({one_line(restored.stderr)}) — treść plików została")


def after_the_move(run: Run, cleared: Cleared) -> None:
    """The fast-forward happened: the tails on the new versions, the generated files written again.
    A staged version of an append-only file has no place on the new version — its content is in the
    file — so the run says which ones lost their staging. A line an automaton rewrites (`stamp_lines`)
    is not written back — its next run writes it — and the note is the only trace of what it said,
    since the run's directory goes once the run succeeds."""
    root = run.repo.root
    for path, tail in cleared.tails.items():
        with open(root / path, "ab") as f:
            f.write(tail)
    for path in cleared.staged:
        run.log.append(f"uwaga: zdjęto zastagowanie pliku {path} — cała jego treść została w pliku")
    for path, lines in cleared.stamps.items():
        run.log.append(f"uwaga: zdjęto z pliku {path} wiersz, który pisze automat (stamp_lines) — zapisze go jego "
                       f"następny przebieg: {one_line(' | '.join(lines), 160)}")
    if cleared.generated:
        for item in run.cfg["generated"].get("regen") or []:
            spec, when = (item.get("run"), item.get("when_both_sides_change")) if isinstance(item, dict) else (item, None)
            if when is not None and not any(matches(p, when) for p in cleared.generated):
                continue
            r = run_tool(run, spec, root)
            if r.returncode:
                run.log.append(f"uwaga: przeliczenie {Path(spec[0]).name} w głównym katalogu zakończyło się błędem — "
                               f"przeliczy je następny commit ({one_line(r.stderr or r.stdout)})")


def move_branch(run: Run, old: str, new: str, up: str) -> None:
    """The one change to the main directory: a fast-forward to the result. It moves the branch only
    forward, refuses rather than overwrite a dirty file and leaves every staged entry alone, so a
    commit landed in the meantime or somebody's file in the way stops it with nothing changed. A
    branch that moved is no conflict — a commit landed — so the run starts again (`execute`). An
    index another git process holds is waited for, up to `activity.index_lock_wait_s`, before the
    fast-forward and once more after a refusal over it (10.11 and 12.11.2026: the run reached this
    step as the laptop woke and its scheduled jobs ran git, and stopped the morning's exchange)."""
    root = run.repo.root
    branch = f"refs/heads/{run.repo.branch}"
    wait_s = float(run.cfg["activity"].get("index_lock_wait_s") or 0)
    for attempt in (1, 2):
        # The guard waited for the index once, minutes ago; the run's own work took time since,
        # and the moment a laptop wakes is the moment its scheduled jobs and sessions all run git.
        # The branch is read after the wait: the process holding the index may be the one moving
        # it — a reset to an older commit would let the fast-forward bring back what it dropped.
        wait_for_index(run.repo.git_dir, wait_s)
        if out(root, "rev-parse", branch) != old:
            raise Moved()
        cleared = clear_the_way(run, old, new)
        # A station's `merge.autoStash` would hide somebody's files, which the whole design forbids.
        r = git(root, "merge", "--ff-only", "--no-autostash", "--no-stat", "-q", new, check=False)
        if not r.returncode:
            break
        put_back(run, cleared)
        if out(root, "rev-parse", branch) != old:
            raise Moved()
        # A refusal over a held index changed nothing — git takes the index first — so it is
        # waited out once more; a refusal over somebody's file is not a matter of waiting.
        if attempt == 1 and wait_s > 0 and "index.lock" in r.stderr:
            run.log.append(f"indeks gita zajęty przez inny proces przy przenoszeniu wyniku — "
                           f"czekam do {wait_s:.0f} s i próbuję jeszcze raz")
            continue
        rows = []
        base = run.dir()
        for path in dirty_in_the_way(root, dirty_files(root), old, new):
            working = (root / path).read_bytes() if (root / path).is_file() else None
            rows.append((path, "praca w toku w głównym katalogu na drodze zmian z originu",
                         [save_version(base, "working", path, working),
                          save_version(base, "ours", path, show_blob(root, f"{old}:{path}")),
                          save_version(base, "result", path, show_blob(root, f"{new}:{path}"))]))
        raise conflict(run, f"`git merge --ff-only` odmówił przeniesienia wyniku do głównego katalogu "
                            f"({one_line(r.stderr, 120)})", old=old, new=new, up=up, files=rows)
    after_the_move(run, cleared)


def check_collisions(run: Run, against: str | None = None) -> list[tuple[str, str]]:
    """Identifier collisions announced before the merge: (tool, its output) for each that found one. `against`: the
    side about to be merged when it is not origin (`{upstream}` — the branch `bring` brings in)."""
    found = []
    extra = {"upstream": against} if against else {}
    for spec in run.cfg["tools"].get("collisions") or []:
        r = run_tool(run, spec, run.repo.root, **extra)
        name = Path(spec[0] if isinstance(spec, list) else spec).name
        if r.returncode == 1:
            found.append((name, (r.stdout + r.stderr).strip()))
        elif r.returncode:
            raise Stop("blad", f"Synchronizacja przerwana: sprawdzenie kolizji numerów ({name}) zakończyło się "
                               f"błędem — {one_line(r.stderr or r.stdout)}")
    return found


def new_duplicates(run: Run, result: str, old: str, up: str, brought: str | None = None) -> list[tuple[str, str]]:
    """The guard before a result moves the main directory or goes to origin: a task id the result holds under two
    paths that neither our side (`old`) nor origin (`up`) already held so — what the configured checks
    (`tools.duplicates`, with `{result}`, `{ours}` and `{upstream}`) find; (tool, its output) for each that found one.
    The rule for a moved reservation copy settles the case it knows; this catches what it cannot — a task moved to two
    different places, one on each side, or a copy whose content changed before either side moved it — which went to
    origin with only `task_ids.py verify` to see it afterwards (the review of 12.11). A check that fails stops: a
    result nobody could check is not sent. Exit 1 counts as a duplicate only with a line that names one
    (`DUPLIKAT <id>: <paths>`): an uncaught exception exits 1 too, and was taken for a duplicate nobody had (the
    independent review of 12.11)."""
    found = []
    for spec in run.cfg["tools"].get("duplicates") or []:
        # `{brought}`: a third side the result may hold a number as — the tip of the branch `bring` brought in; outside
        # `bring` it is `up`, so the check is the same as with two sides.
        r = run_tool(run, spec, run.repo.root, result=result, ours=old, upstream=up, brought=brought or up)
        name = Path(spec[0] if isinstance(spec, list) else spec).name
        text = (r.stdout + r.stderr).strip()
        if r.returncode == 1 and any(line.startswith("DUPLIKAT ") for line in text.splitlines()):
            found.append((name, text))
        elif r.returncode:
            raise Stop("blad", f"Synchronizacja przerwana: sprawdzenie podwójnych numerów zadań ({name}) zakończyło się "
                               f"błędem — {one_line(r.stderr or r.stdout)}; nic nie wypchnięto.")
    return found


def duplicates_line(found: list[tuple[str, str]], limit: int = 3) -> str:
    """The duplicate lines the checks printed (`DUPLIKAT <id>: <paths>`), at most `limit`, for one sentence."""
    rows = [line.strip() for _name, text in found for line in text.splitlines() if line.startswith("DUPLIKAT ")]
    return "; ".join(rows[:limit]) + (f" i {len(rows) - limit} kolejnych" if len(rows) > limit else "")


# ── the merge path ──

def worktree_path_ok(repo: Repo, wt: Path) -> bool:
    if os.name != "nt":
        return True
    longest = max((len(p) for p in git(repo.root, "ls-files", "-z").stdout.split("\0")), default=0)
    return len(str(wt)) + 1 + longest < 260


def open_worktree(run: Run, old: str) -> Path:
    """A detached worktree outside the repository, with no hooks of the repository in it: they
    attribute a commit to the calling session (the session register, its events stream) and
    regenerate station-local files, so inside a scratch worktree they would put the caller's
    bookkeeping into the run's commits and make the fast-forward refuse on paths the main
    directory holds in progress."""
    repo = run.repo
    # The worktree gets an empty directory of its own, so that removing the worktree removes
    # everything it left in the temporary directory; its helper files live in the run
    # directory, which a run with nothing to hand over deletes.
    run.tmp = Path(tempfile.mkdtemp(prefix="sm-"))
    wt = run.tmp
    if not worktree_path_ok(repo, wt):
        raise Stop("blad", f"Synchronizacja przerwana: ścieżka worktree {wt} z najdłuższą ścieżką repozytorium "
                           "przekracza 260 znaków — ustaw krótszy katalog tymczasowy (TMP).")
    scratch = run.dir() / "scratch"
    hooks = scratch / "no-hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    if git(repo.root, "config", "--bool", "--get", "extensions.worktreeConfig", check=False).stdout.strip() != "true":
        git(repo.root, "config", "extensions.worktreeConfig", "true")
    git(repo.root, "-c", f"core.hooksPath={hooks.as_posix()}", "worktree", "add", "--detach", str(wt), old)
    run.worktree = wt
    attributes = scratch / "attributes"
    keep = run.cfg["generated"].get("keep_on_merge") or []
    attributes.write_text("".join(f"{p} merge=keepgenerated\n" for p in keep), encoding="utf-8")
    for key, value in (("core.hooksPath", hooks.as_posix()), ("merge.keepgenerated.driver", "true"),
                       ("core.attributesFile", attributes.as_posix()), ("rerere.enabled", "false")):
        git(wt, "config", "--worktree", key, value)
    return wt


def close_worktree(run: Run) -> None:
    """Remove the scratch worktree and, when nothing waits for the agent, the run directory. A merge still under way
    there — a run that failed between `git merge --no-commit` and its commit, with nothing handed over — is
    abandoned first: a worktree with a merge under way cannot be removed, and each failed run left one behind (the
    review of 11.11)."""
    if run.worktree is not None:
        try:
            merging = run.worktree.exists() and merge_in_progress(run.worktree)
        except Stop:
            merging = False
        if merging:
            git(run.worktree, "merge", "--abort", check=False)
        r = git(run.repo.root, "worktree", "remove", str(run.worktree), check=False)
        if r.returncode:
            run.log.append(f"uwaga: worktree {run.worktree.as_posix()} nie dał się usunąć ({one_line(r.stderr)})")
            return
        run.worktree = None
    for path in (run.tmp, run.run_dir):
        if path is None or not path.exists() or (path == run.run_dir and (path / "handoff.md").exists()):
            continue
        try:
            rmtree(path)
        except OSError:
            pass
    run.tmp = None
    if run.run_dir is not None and not run.run_dir.exists():
        run.run_dir = None


def rebase_in_progress(wt: Path) -> bool:
    gd = Path(out(wt, "rev-parse", "--absolute-git-dir"))
    return (gd / "rebase-merge").exists() or (gd / "rebase-apply").exists()


def merge_in_progress(wt: Path) -> bool:
    return (Path(out(wt, "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").exists()


def unmerged(wt: Path) -> list[str]:
    raw = git(wt, "diff", "--name-only", "-z", "--diff-filter=U").stdout
    return sorted({p for p in raw.split("\0") if p})


def has_markers(path: Path) -> bool:
    try:
        return MARKER in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def content_conflict(stages: set[int], path: Path) -> bool:
    """A conflict `resolve.py auto` may settle: both sides hold the file (stages 2 and 3) and it carries markers.
    A file one side deleted holds no marker git wrote — only, perhaps, one its text quotes (a test of these tools,
    a note about a conflict) — and resolve.py, finding no hunk in it, would call it settled: one side would win
    silently, so it goes to a person (the review of 11.11)."""
    return {2, 3} <= stages and has_markers(path)


def merge(run: Run, wt: Path, old: str, up: str, *, message: str | None = None, prepare=None) \
        -> tuple[int, list[str]]:
    """Merge origin into our commits in the worktree, which stands on `old`: our commits stay the
    objects they are — same hash, same committer date — and one merge commit comes on top, with
    `old` as its first parent and origin as its second. A file a local copy of a reservation or
    of an OS-task claim explains is merged again on the copy as its base first; every conflicted
    file left goes through `resolve.py auto`; what it does not settle goes to the agent with the
    merge left under way. Git never commits the merge itself (`--no-commit`): before the run's own
    commit a task a local copy added and one side moved is settled in the merge (`moved_into_conflicts`)
    — the old path dropped, or, changed by the side that kept it, made a conflict for a person — so
    no merge commit stands with both paths (the review of 11.11: a run that stopped after its commit
    left a result `land` sent to origin with the task twice). Returns (how many conflicted files were
    settled mechanically, the paths of moved copies dropped)."""
    # `message` (bring): the merge commit's message, whose first line is the subject; without it the run's subject.
    if message:
        subject = message.split("\n", 1)[0]
    else:
        ahead, behind = counts(wt, old, up, own_merges=False)
        subject = merge_subject(ahead, behind)
    # -m: the subject stands in MERGE_MSG, which the hand-off's commands and the helper's `finish` commit.
    r = git(wt, "merge", "--no-ff", "--no-commit", "--no-edit", "-m", subject, up, check=False)
    if not merge_in_progress(wt):
        raise Stop("blad", f"Synchronizacja przerwana: scalenie nie ruszyło — {one_line(r.stderr or r.stdout)}")
    # Whether git stopped with no conflict of content is read before `prepare`: a rule that settled every conflict
    # would otherwise look like such a stop.
    started = unmerged(wt)
    if r.returncode and not started:
        raise conflict_in_merge(run, wt, old, up, [], "scalenie zatrzymało się bez konfliktu treści "
                                f"({one_line(r.stderr or r.stdout, 120)})")
    if prepare is not None:
        # `bring`'s rule for state files, on the merge under way; it may return the commit's whole message.
        given = prepare(wt)
        if isinstance(given, str) and given:
            message = given
    files = unmerged(wt)
    settled_copies, copy_bases = settle_reservation_copies(run, wt, old, up, files) if files else (set(), {})
    stages = unmerged_stages(wt)
    left = []
    for path in files:
        if path in settled_copies:
            continue
        if not content_conflict(stages.get(path, set()), wt / path) or not run.cfg["tools"].get("resolve"):
            left.append(path)
            continue
        # resolve.py tells a merge from a rebase by the worktree's git dir: in a merge HEAD — the
        # part above `=======` — is our side, and the other one is origin.
        if run_tool(run, [run.cfg["tools"]["resolve"], "auto", path], wt).returncode != 0:
            left.append(path)
    # What the run did settle is staged before anything else, so that only the files it hands over stay unmerged:
    # the hand-off's commands and the helper's `finish` then go through once those files are resolved. Left
    # unstaged, a settled file stayed unmerged with no conflict marker in it — no hunk for the helper to resolve,
    # and `finish` refused (the runs of 6.11, 9.11, 10.11 and 11.11). -A: a file our side deleted, whose origin side
    # the copy explains, is settled as deleted. Paths are taken literally: a settled `g[1].md` is no pattern that
    # stages `g1.md` with it, markers and all.
    settled = [p for p in files if p not in left]
    if settled:
        git(wt, "--literal-pathspecs", "add", "-A", "--", *settled)
    # On the staged result, as git and the run merged it.
    dropped, moved = moved_into_conflicts(wt, old, up, task_dir_name(wt, run.cfg))
    if left:
        raise conflict_in_merge(run, wt, old, up, left,
                                f"konflikt, którego narzędzie nie rozstrzyga ({', '.join(left[:3])}"
                                f"{' …' if len(left) > 3 else ''})", bases=copy_bases, moved=moved)
    if moved:
        raise conflict_in_merge(run, wt, old, up, [],
                                "zadanie z rezerwacji numeru przeniesione po jednej stronie, a zmienione po drugiej "
                                f"({', '.join(list(moved)[:3])}{' …' if len(moved) > 3 else ''})", moved=moved)
    # The message given, not the one git prepared: that one lists the conflicts under the subject.
    c = git(wt, "commit", "-q", "-F", "-", check=False, input=(message or subject) + "\n")
    if c.returncode:
        raise conflict_in_merge(run, wt, old, up, [], f"commit scalenia odmówił — {one_line(c.stderr, 120)}")
    return len(files), dropped


def settle_reservation_copies(run: Run, wt: Path, old: str, up: str, files: list[str]) \
        -> tuple[set[str], dict[str, bytes]]:
    """`settle_copies` for a run: its scratch directory, origin named by the upstream's ref."""
    label = run.bringing["ref"] if run.bringing else run.repo.upstream
    settled, bases = settle_copies(wt, old, up, files, run.dir() / "scratch" / "copies", label,
                                   task_dir_name(wt, run.cfg))
    return set(settled), bases


def unmerged_stages(wt: Path) -> dict[str, set[int]]:
    """The stages each conflicted path has in the index: 1 the merge base, 2 ours, 3 origin's."""
    stages: dict[str, set[int]] = {}
    for entry in git(wt, "ls-files", "-u", "-z").stdout.split("\0"):
        if "\t" in entry:
            info, path = entry.split("\t", 1)
            stages.setdefault(path, set()).add(int(info.split()[2]))
    return stages


def local_copies(wt: Path, old: str, up: str) -> dict[str, str]:
    """Every path a local copy changed, with the newest copy that changed it. A copy is a commit
    of ours whose patch origin already has (`git cherry`: `- <sha>`) — what a task-number
    reservation (tools/task-reserve/)
    leaves on a branch that was ahead of origin's tip. A failure of `git cherry` gives no copies:
    without a base the files go on as before, to resolve.py and the agent."""
    cherry = git(wt, "cherry", up, old, check=False)
    found: dict[str, str] = {}
    if cherry.returncode:
        return found
    for line in cherry.stdout.splitlines():   # oldest first, so a later copy of a path wins
        if not line.startswith("- "):
            continue
        sha = line[2:].strip()
        listed = git(wt, "diff-tree", "-r", "--root", "--no-commit-id", "--name-only", "--no-renames", "-z",
                     sha, check=False)
        for path in listed.stdout.split("\0"):
            if path:
                found[path] = sha
    return found


def added_task_files(wt: Path, rng: str, task_dir: str) -> dict[tuple[str, str], str]:
    """{(path, blob): the newest commit of `rng` that added it} for every task file a commit of `rng` added, read from
    git's own list of additions (`git log --raw`, merges left out: a merge adds nothing its parents' commits did not)."""
    raw = git(wt, "log", "-z", "--raw", "--no-renames", "--no-abbrev", "--diff-filter=A", "--format=%x01%H", rng,
              check=False).stdout
    found: dict[tuple[str, str], str] = {}
    for chunk in raw.split("\x01")[1:]:   # newest first, so the newest commit that added a path wins
        sha, _, rest = chunk.partition("\0")
        fields = rest.lstrip("\n").split("\0")
        for meta, path in zip(fields[0::2], fields[1::2]):
            parts = meta.split()
            if meta.startswith(":") and len(parts) == 5 and is_task_file(path, task_dir):
                found.setdefault((path, parts[3]), sha.strip())
    return found


def added_copies(wt: Path, old: str, up: str, task_dir: str = "tasks") -> dict[str, str]:
    """Every task file both sides added since the fork with the same content, {path: a commit that added it, ours
    preferred} — one task reserved by number. The reservation (tools/task-reserve/) puts the file on origin and its
    copy on the branch: a commit of the identical patch, or — when `reserve.py` could not make one and exits 1,
    „zacommituj plik sam” — the agent's own commit, with the files the commit hook stages beside the task, which
    `git cherry` pairs with nothing (the review of 12.11). The evidence is the one `task_ids.py collisions --against`
    calls „one task, not a collision” by — the same path added with the same content on both sides — so the two never
    disagree on what a copy is. Only task files (`is_task_file`, the folder `task_dir_name` gives, no hidden folder,
    and an `id:` in the front matter): a note origin added and deleted that our side brought back by cherry-picking
    is no moved task (the review of 11.11), nor a tasks folder's README or seed (the review of 12.11)."""
    ours = added_task_files(wt, f"{up}..{old}", task_dir)
    theirs = added_task_files(wt, f"{old}..{up}", task_dir)
    found: dict[str, str] = {}
    for path, blob in sorted(ours.keys() & theirs.keys()):
        if path not in found and has_task_id(show_blob(wt, blob)):
            found[path] = ours[(path, blob)]
    return found


def renamed_from(wt: Path, fork: str, side: str) -> dict[str, str]:
    """{new path: old path} for every file `side` renamed since `fork`, found the way a merge
    finds renames — an OS task archived on our side is merged at its new path."""
    fields = git(wt, "diff", "--name-status", "-z", "-M", fork, side, check=False).stdout.split("\0")
    found: dict[str, str] = {}
    i = 0
    while i < len(fields) and fields[i]:
        if fields[i][0] in "RC":
            found[fields[i + 2]] = fields[i + 1]
            i += 3
        else:
            i += 2
    return found


def settle_copies(wt: Path, old: str, up: str, files: list[str], scratch: Path, label: str,
                  task_dir: str = "tasks") -> tuple[dict[str, str], dict[str, bytes]]:
    """Merge again, on the right base, a conflicted file a local copy explains: the copy of a
    task-number reservation or of an OS-task claim — a commit of ours with the patch of a commit
    origin already has — followed by more work on the same file before the merge. Git merges
    against the fork, which lacks the copy: an added file merges against an empty base, so every
    line conflicts; a claimed OS task conflicts where origin's claim lines meet our closing of
    the task (the night of 21.10: nine files). Their real common ancestor is the copy's content — the copy
    `git cherry` finds (`local_copies`), or a task file both sides added with the same content (`added_copies`: a
    reservation committed by hand, the one check of what a reservation copy is).
    A rebase dropped the copy as already upstream (`git cherry`) and replayed the work cleanly;
    here `git merge-file` with the copy's content as the base does the same, at the path the copy
    changed or the one either side renamed it from. A clean result is written and settled; one
    that still conflicts is written with its markers in git's orientation (ours above) and left
    to `resolve.py auto` and then the agent. A file our side deleted is settled as deleted when
    origin's version is the copy's own content. Nothing is staged here. Returns ({settled path:
    how}, the base found for each path)."""
    stages = unmerged_stages(wt)
    candidates = [p for p in files if 3 in stages.get(p, set())]
    if not candidates:
        return {}, {}
    copies = {**added_copies(wt, old, up, task_dir), **local_copies(wt, old, up)}
    if not copies:
        return {}, {}
    renames: list[dict[str, str]] | None = None
    settled: dict[str, str] = {}
    bases: dict[str, bytes] = {}
    for n, path in enumerate(candidates):
        source = path if path in copies else None
        if source is None:
            if renames is None:
                fork = git(wt, "merge-base", old, up, check=False).stdout.strip()
                renames = [renamed_from(wt, fork, side) for side in (old, up)] if fork else []
            source = next((r[path] for r in renames if r.get(path) in copies), None)
        if source is None:
            continue   # no copy changed this file: both sides' own work
        base = show_blob(wt, f"{copies[source]}:{source}")
        if base is None:
            continue   # the copy deleted the file: nothing to merge on
        theirs = show_blob(wt, f":3:{path}")
        if 2 not in stages[path]:
            # Our side deleted it — an archived task whose rename git did not see — and origin
            # holds nothing beyond the copy: the deletion stands.
            if theirs == base:
                (wt / path).unlink(missing_ok=True)
                settled[path] = "usunięty po naszej stronie, origin niesie tylko kopię"
            continue
        scratch.mkdir(parents=True, exist_ok=True)
        sides = {}
        for name, data in (("ours", show_blob(wt, f":2:{path}")), ("base", base), ("theirs", theirs)):
            sides[name] = scratch / f"{name}-{n}"
            sides[name].write_bytes(data or b"")
        r = subprocess.run(["git", "merge-file", "-p", "-L", "HEAD", "-L", "kopia rezerwacji albo zajęcia", "-L", label,
                            str(sides["ours"]), str(sides["base"]), str(sides["theirs"])],
                           cwd=str(wt), capture_output=True, env=child_env(), creationflags=NO_WINDOW)
        if 0 <= r.returncode < 128:   # the number of conflicts; an error (a binary file) is 255
            (wt / path).write_bytes(r.stdout)
            bases[path] = base
            if r.returncode == 0:
                settled[path] = "scalony na treść lokalnej kopii rezerwacji albo zajęcia"
    return settled, bases


MOVED_AND_CHANGED = "przeniesione albo usunięte po jednej stronie, zmienione po drugiej; `base/` to treść kopii rezerwacji"


def moved_copies(wt: Path, old: str, up: str, result, task_dir: str = "tasks") \
        -> tuple[list[str], list[str], dict[str, str]]:
    """A file a local copy added that one side has since moved or deleted — a task reserved by number and closed
    into the archive on either side. The fork lacks the file, so git sees two added paths and keeps both: one task
    under two paths, its id twice in the registry (the task on the repair role, 11.10). Read against
    `result(path)` — the merged content of a path, None when the result lacks it — for a file a local copy added,
    kept by one side and moved or deleted by the other. `old` is the side the merge stands on, `up` the side it
    merges; the copy may lie on either. Returns (the paths to drop — the side that kept the path left it as the copy
    put it, so the move stands; the paths changed by the side that kept them — a conflict for a person, never a
    silent loss; every copy found, {path: a commit that added it}). A copy is what `added_copies` finds — a task file
    both sides added since the fork with the same content, whatever else the commits carry: the reservation's own
    pair of commits, or a reservation committed by hand with the hook's files beside it (the review of 12.11). The
    side that kept the path changed it when its content or its mode differs from the copy's."""
    copies = added_copies(wt, old, up, task_dir)
    drop, changed = [], []
    for path, sha in sorted(copies.items()):
        added = tree_entry(wt, sha, path)
        if added is None or tree_entry(wt, f"{sha}^", path) is not None:
            continue   # the copy changed a file that existed: the merge saw both sides of it
        ours, theirs = tree_entry(wt, old, path), tree_entry(wt, up, path)
        kept = result(path)
        if kept is None or (ours is None) == (theirs is None):
            continue   # gone from the result, or both sides kept or both moved it: git did the right thing
        same = kept == show_blob(wt, f"{sha}:{path}") and (ours or theirs)[0] == added[0]
        (drop if same else changed).append(path)
    return drop, changed, copies


def is_task_file(path: str, task_dir: str = "tasks") -> bool:
    """A Markdown file in a folder named `task_dir`, at any depth — where a reservation puts a task (tools/task-reserve/:
    the tasks folder of an entity or of the registry, its archive below it) — outside a hidden folder, where the
    template keeps its fictional entity: the files `task_ids.py` reads as the registry."""
    folders = PurePosixPath(path).parts[:-1]
    return path.endswith(".md") and task_dir in folders and not any(f.startswith(".") for f in folders)


TASK_HEADER_ID = re.compile(rb"\A---\r?\n(?:(?!---\r?\n).*\r?\n)*?id:[ \t]*\S")


def has_task_id(data: bytes | None) -> bool:
    """Whether a file's front matter carries an `id:` — what makes a Markdown file in a tasks folder a task, not the
    folder's README or a seed (the independent review of 12.11)."""
    return bool(data) and TASK_HEADER_ID.match(data) is not None


def task_dir_name(wt: Path, cfg: dict) -> str:
    """The name of the folder a reservation puts a task in: `entity_dir_name` of the task contract the config names
    (`tasks_contract`), read from the commit the worktree stands on — never from its files, which a merge under way
    may have left with markers — so the code knows no path of the repository; `tasks` without one, or when it
    cannot be read or parsed (the review of 11.11: a YAML error stopped every run)."""
    rel = cfg.get("tasks_contract")
    data = show_blob(wt, f"HEAD:{rel}") if rel else None
    if data is None:
        return "tasks"
    try:
        import yaml
        name = (yaml.safe_load(data.decode("utf-8")) or {}).get("entity_dir_name")
        return str(name) if isinstance(name, str) and name else "tasks"
    except Exception:  # noqa: BLE001 — a contract that cannot be read leaves the default, never a stopped run
        return "tasks"


def tree_entry(wt: Path, commit: str, path: str) -> tuple[str, str] | None:
    """(mode, blob) of `path` in `commit`, None when it lacks the path; read literally, so `t[2].md` is no pattern."""
    listed = git(wt, "--literal-pathspecs", "ls-tree", "-z", commit, "--", path, check=False).stdout.split("\0")[0]
    meta, _, name = listed.partition("\t")
    if name != path:
        return None
    mode, _kind, blob = meta.split()   # "<mode> blob <sha>"
    return mode, blob


def moved_to(wt: Path, copy: str, side: str, path: str) -> str | None:
    """Where `side` moved a task a copy added: the rename git finds between the copy and that side, anywhere in the
    tree — its archive, or another entity's tasks folder when the task was handed over; None when that side deleted
    it."""
    fields = git(wt, "diff", "--name-status", "-z", "-M", "--diff-filter=R", copy, side, check=False).stdout.split("\0")
    for i in range(0, len(fields) - 2, 3):
        if fields[i].startswith("R") and fields[i + 1] == path:
            return fields[i + 2]
    return None


def moved_and_changed_note(path: str, dest: str | None, mover: str) -> str:
    """What a person needs to settle a task moved on one side and changed on the other: `git add` of the old path
    keeps the task under two paths (the review of 11.11)."""
    where = f"{mover} przeniosła je do `{dest}`" if dest else f"{mover} je usunęła"
    keep = (f"żeby przeniesienie zostało: `git rm {path}` i zmianę drugiej strony przenieś ręcznie do `{dest}`"
            if dest else f"żeby usunięcie zostało: `git rm {path}`")
    return f"{MOVED_AND_CHANGED}; {where} — {keep}; samo `git add` zostawi zadanie pod dwiema ścieżkami"


WORKING_COPY_CHANGED = object()   # a result no copy's content equals: the file's working copy differs from the index


def moved_into_conflicts(wt: Path, old: str, up: str, task_dir: str = "tasks", *, working_tree: bool = False) \
        -> tuple[list[str], dict[str, str | None]]:
    """`moved_copies` applied to a merge under way, before anything commits it — the run's own commit, the
    hand-off's commands, the helper's `finish` or its catch-up: a path to drop leaves the index and the worktree;
    a path the side that kept it changed becomes a conflict of git's own shape — stage 1 the copy's content, stage
    2 or 3 the side that kept it, nothing from the side that moved it — which none of them can commit unresolved,
    and the helper leaves to a person (a file deleted on one side). The result is read at stage 0, so the files
    the merge settled are staged first. Applied twice, it finds nothing the second time. `working_tree`: the merge
    lies in a person's own checkout (`settle`), not in a scratch worktree — a path whose working copy differs from
    the index, or is gone from disk, counts as changed and becomes a conflict with the file left as it is, since
    `git rm -f` would take an edit nobody committed (the independent review of 12.11). Returns (the paths dropped,
    {each path made a conflict: where the other side moved it, None when it deleted it})."""
    def result(path: str):
        staged = show_blob(wt, f":0:{path}")
        if working_tree and staged is not None and \
                git(wt, "--literal-pathspecs", "diff", "--quiet", "--", path, check=False).returncode:
            return WORKING_COPY_CHANGED
        return staged

    drop, changed, copies = moved_copies(wt, old, up, result, task_dir)
    if drop:
        # -f: in a merge under way the dropped path is staged from origin's side, which differs from our HEAD.
        git(wt, "--literal-pathspecs", "rm", "-q", "-f", "--", *drop)
    destinations: dict[str, str | None] = {}
    for path in changed:
        entries = []
        for stage, commit in ((1, copies[path]), (2, old), (3, up)):
            found = tree_entry(wt, commit, path)
            if found is not None:
                entries.append(f"{found[0]} {found[1]} {stage}\t{path}")
        null = "0" * len(entries[0].split()[1])
        info = "\0".join([f"0 {null}\t{path}", *entries]) + "\0"
        git(wt, "update-index", "-z", "--index-info", input=info)
        destinations[path] = moved_to(wt, copies[path], up if tree_entry(wt, old, path) else old, path)
    return drop, destinations


def conflict_in_merge(run: Run, wt: Path, old: str, up: str, files: list[str], why: str,
                      bases: dict[str, bytes] | None = None, moved: dict[str, str | None] | None = None) -> Stop:
    """The stop of a run with its merge under way. `moved`: the paths `merge` already made conflicts by the
    moved-copy rule, each with where the other side moved it. The rule is applied here once more, so that every stop leaves the merge with one path of a task
    a local copy added and one side moved, whichever finishes it — the hand-off's commands, the helper's `finish`
    (the review of 11.11: both paths landed on origin); on a merge `merge` already settled it finds nothing."""
    base = run.dir()
    moved = dict(moved or {})
    if merge_in_progress(wt):
        for path, dest in moved_into_conflicts(wt, old, up, task_dir_name(wt, run.cfg))[1].items():
            moved.setdefault(path, dest)
    files = [*files, *[p for p in moved if p not in files]]
    rows = []
    for path in files:
        last = git(wt, "log", "-1", "--format=%h %s", f"{up}..{old}", "--", path, check=False).stdout.strip()
        what = f"konflikt przy scaleniu; nasz ostatni commit pliku „{last}”" if last else "konflikt przy scaleniu"
        common = show_blob(wt, f":1:{path}")
        if bases and path in bases:
            what += ("; plik dodany po obu stronach — wspólnym" if common is None else "; wspólnym")
            what += (" przodkiem (`base/`) jest treść lokalnej kopii rezerwacji albo zajęcia, a plik w worktree "
                     "jest scalony na nią")
            common = bases[path]
        if path in moved:
            # Stage 2 is the side the worktree stands on: kept there, origin moved it.
            mover = "strona originu" if show_blob(wt, f":2:{path}") is not None else "nasza strona"
            what += f"; {moved_and_changed_note(path, moved[path], mover)}"
        # In a merge stage 2 is the side the worktree stands on — our HEAD — and stage 3 origin.
        rows.append((path, what,
                     [save_version(base, "ours", path, show_blob(wt, f":2:{path}")),
                      save_version(base, "theirs", path, show_blob(wt, f":3:{path}")),
                      save_version(base, "base", path, common)]))
    return conflict(run, why, old=old, up=up, files=rows)


def integrity(run: Run, wt: Path, old: str, up: str) -> None:
    """A merge only adds a commit on top, so our commits cannot change: the merge commit's first
    parent is our HEAD from before the run, and both that HEAD and origin are its ancestors."""
    head = out(wt, "rev-parse", "HEAD")
    problems = []
    first = git(wt, "rev-parse", "-q", "--verify", "HEAD^1", check=False).stdout.strip()
    if first != old:
        problems.append(f"pierwszym rodzicem wyniku jest {short(first) or '—'}, nie nasz HEAD {short(old)}")
    for sha, what in ((old, "nasz HEAD sprzed przebiegu"), (up, "origin z pobrania")):
        if git(wt, "merge-base", "--is-ancestor", sha, head, check=False).returncode:
            problems.append(f"{what} ({short(sha)}) nie jest przodkiem wyniku")
    if problems:
        raise conflict(run, "kontrola integralności po scaleniu: " + "; ".join(problems), old=old, new=head, up=up)


def scope_of(path: str, rules: list[dict]) -> str | None:
    """The scope of a regenerated file's commit: `{parent}` is the folder the file lies in, `{grandparent}` the
    folder above it — a decisions view lies at `<entity>/data/rejestr-decyzji.md`, so its entity is the grandparent."""
    for rule in rules:
        if fnmatch.fnmatch(path, rule["pattern"]):
            p = Path(path)
            return rule["scope"].replace("{parent}", p.parent.name).replace("{grandparent}", p.parent.parent.name)
    return None


def regenerate(run: Run, wt: Path, old: str, up: str, both_sides: set[str]) -> int:
    """Recompute the generated files in the worktree and commit the result, one commit per
    scope. Returns the number of commits made.

    A generator runs only when a file it owns changed on both sides since the merge base:
    only then can the keep-one-side driver (our side, in a merge) or `resolve.py` (origin's side
    of a generated region) have dropped somebody's rows. Run unconditionally, a generator that
    stamps the date (the tech-stack index does) would add a commit to every run with both sides,
    with nothing in it but the date."""
    gen = run.cfg["generated"]
    for item in gen.get("regen") or []:
        spec, when = (item.get("run"), item.get("when_both_sides_change")) if isinstance(item, dict) else (item, None)
        if when is not None and not any(matches(p, when) for p in both_sides):
            continue
        r = run_tool(run, spec, wt)
        if r.returncode:
            raise conflict(run, f"przeliczenie plików generowanych ({Path(spec[0]).name}) zakończyło się błędem",
                           old=old, new=out(wt, "rev-parse", "HEAD"), up=up,
                           tool_output=(Path(spec[0]).name, (r.stdout + r.stderr).strip()))
    groups: dict[str, list[str]] = {}
    for d in dirty_files(wt):
        scope = scope_of(d.path, gen.get("scopes") or [])
        if scope is None:
            raise conflict(run, f"przeliczenie zmieniło plik bez reguły scope'u ({d.path})",
                           old=old, new=out(wt, "rev-parse", "HEAD"), up=up)
        groups.setdefault(scope, []).append(d.path)
    for scope, paths in sorted(groups.items()):
        msg = (f"chore({scope}): sekcje generowane przeliczone po scaleniu z originem\n\n"
               "Zgodne z plikami obu stron (synchronizacja mechaniczna).\n")
        git(wt, "add", "--", *paths)
        r = git(wt, "commit", "-q", "-F", "-", "--", *paths, check=False, input=msg)
        if r.returncode:
            raise conflict(run, f"commit przeliczenia ({scope}) odmówił — {one_line(r.stderr, 120)}",
                           old=old, new=out(wt, "rev-parse", "HEAD"), up=up)
    return len(groups)


# ── bring: the state files ──

def is_state_path(path: str, cfg: dict) -> bool:
    """Whether a path is one of the state files `bring` takes from the main branch when it is newer there: it matches
    `bring.state_files` and is no file generated whole (`generated.keep_on_merge` — the OS tasks' index). Whether it is
    a task — an `id:` in its front matter — `keep_main_state` reads from its versions (the person's answer of 27.11 in
    task example-department-9057, variant B)."""
    patterns = list((cfg.get("bring") or {}).get("state_files") or [])
    keep = list((cfg.get("generated") or {}).get("keep_on_merge") or [])
    return bool(patterns) and matches(path, patterns) and not matches(path, keep)


def last_author_time(wt: Path, rng: str, path: str) -> int | None:
    """The author date (Unix seconds) of the newest commit of `rng` that touched `path`, None when none did."""
    found = git(wt, "--literal-pathspecs", "log", "-1", "--format=%at", rng, "--", path, check=False).stdout.strip()
    return int(found) if found.isdigit() else None


def utc_stamp(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def keep_main_state(run: Run, wt: Path, fork: str, main: str, branch: str) -> list[dict]:
    """The rule of variant B, applied to the merge under way in `wt` before anything commits it: a state file
    (`is_state_path`, an `id:` in its version at the fork, on the main branch or on the branch) both sides changed since
    the fork is taken whole from the main branch when the main branch's last commit in it has a strictly newer author
    date than the branch's — with every path either side moved it to (`renamed_from`): a path the main branch holds is
    checked out from it (stage 0, the conflict gone), one it does not hold leaves the result. Equal dates, a newer
    branch or a side with no commit in it — the ordinary merge. Returns [{path, main_at, branch_at, paths}]."""
    candidates = sorted(p for p in changed_between(wt, fork, main) & changed_between(wt, fork, branch)
                        if is_state_path(p, run.cfg))
    if not candidates:
        return []
    renames = [renamed_from(wt, fork, main), renamed_from(wt, fork, branch)]
    kept = []
    for path in candidates:
        if not any(has_task_id(show_blob(wt, f"{commit}:{path}")) for commit in (fork, main, branch)):
            continue
        main_at = last_author_time(wt, f"{fork}..{main}", path)
        branch_at = last_author_time(wt, f"{fork}..{branch}", path)
        if main_at is None or branch_at is None or not main_at > branch_at:
            continue
        moved = sorted({new for found in renames for new, old in found.items() if old == path and new != path})
        paths = [path, *moved]
        for target in paths:
            if tree_entry(wt, main, target) is not None:
                git(wt, "--literal-pathspecs", "checkout", main, "--", target)
            elif git(wt, "--literal-pathspecs", "ls-files", "-s", "-z", "--", target, check=False).stdout.strip("\0"):
                git(wt, "--literal-pathspecs", "rm", "-q", "-f", "--", target)
            elif os.path.lexists(wt / target):
                (wt / target).unlink()
        kept.append({"path": path, "main_at": utc_stamp(main_at), "branch_at": utc_stamp(branch_at), "paths": paths})
    return kept


# ── a merge started by hand ──

def settle(cwd: Path, cfg: dict) -> dict:
    """The `settle` mode: the conflicts of a merge started by hand in this working tree — the
    merge of origin's main branch with which a session in the cloud ends — settled the way a run
    settles them in its worktree: a file a local copy explains on the copy as its base, a file
    generated whole (`generated.keep_on_merge`) on our side, as the merge driver a run sets up
    keeps it (the cloud has no such driver), and the rest through `resolve.py auto`. A settled
    file is staged; then the moved-copy rule of a run (`moved_into_conflicts`) is applied to the
    staged result, before anything commits it — a task reserved by number and moved on one side
    leaves its old path, or, changed by the side that kept it, becomes a conflict for a person
    (the review of 11.11: the end of a night in the cloud brought both paths back). Nothing is
    committed, so the caller finishes the merge with `git commit --no-edit` — the pre-commit hook
    regenerates the generated files from what the commit holds — or abandons it with `git merge
    --abort`. A file left unsettled stays unmerged in the index. Never raises: every path ends in
    a result dict, `wynik` ok when no conflict is left."""
    lines: list[str] = []
    try:
        top = git(cwd, "rev-parse", "--show-toplevel", check=False)
        if top.returncode:
            raise Stop("blad", "Rozstrzyganie przerwane: katalog nie leży w repozytorium gita.")
        root = Path(top.stdout.strip())
        if not merge_in_progress(root):
            raise Stop("blad", "Rozstrzyganie przerwane: w tym katalogu nie trwa scalenie — najpierw git merge.")
        files = unmerged(root)
        old, up = out(root, "rev-parse", "HEAD"), out(root, "rev-parse", "MERGE_HEAD")
        task_dir = task_dir_name(root, cfg)
        how: dict[str, str] = {}
        if files:
            scratch = Path(tempfile.mkdtemp(prefix="sm-settle-"))
            try:
                how, _bases = settle_copies(root, old, up, files, scratch, short(up) or "MERGE_HEAD", task_dir)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        stages = unmerged_stages(root)
        keep = list(cfg["generated"].get("keep_on_merge") or [])
        resolve = cfg["tools"].get("resolve")
        left = []
        for path in files:
            if path in how:
                continue
            ours = show_blob(root, f":2:{path}") if 2 in stages.get(path, set()) else None
            if matches(path, keep) and ours is not None:
                (root / path).write_bytes(ours)
                how[path] = "plik generowany — nasza strona, przeliczy go hak przed commitem"
            elif content_conflict(stages.get(path, set()), root / path) and resolve and \
                    run_cmd(script_cmd([resolve, "auto", path], root, {"root": str(root), "upstream": up}),
                            root, timeout=600).returncode == 0:
                how[path] = "rozstrzygnięty przez resolve.py auto"
            else:
                left.append(path)
        if how:
            git(root, "--literal-pathspecs", "add", "-A", "--", *sorted(how))
        # On the staged result, as git and the settling above left it — the same rule a run applies before its commit.
        dropped, moved = moved_into_conflicts(root, old, up, task_dir, working_tree=True)
        lines += [f"rozstrzygnięty: {path} — {why}" for path, why in sorted(how.items())]
        lines += [f"usunięty: {path} — zadanie z rezerwacji numeru, które druga strona przeniosła; ta strona zostawiła "
                  "je takim, jak położyła rezerwacja" for path in dropped]
        lines += [f"zostaje: {path}" for path in left]
        for path, dest in sorted(moved.items()):
            mover = "strona originu" if show_blob(root, f":2:{path}") is not None else "nasza strona"
            lines.append(f"zostaje: {path} — {moved_and_changed_note(path, dest, mover)}")
            if path not in left:
                left.append(path)
        if left:
            sentence = (f"Zostaje {len(left)} z {len({*files, *moved})} plików z konfliktem — rozstrzyga je człowiek "
                        "albo agent; scalenie trwa (git merge --abort je porzuca).")
        elif files:
            sentence = (f"Rozstrzygnięto wszystkie {len(files)} plików z konfliktem i dodano je do indeksu — "
                        "zostaje zacommitować scalenie (git commit --no-edit).")
        else:
            sentence = "Scalenie nie ma konfliktów — zostaje je zacommitować (git commit --no-edit)."
        if dropped:
            sentence += f" Kopie rezerwacji przeniesione po jednej stronie, usunięte: {len(dropped)}."
        return {"result": "konflikt" if left else "ok", "sentence": sentence, "resolved": how,
                "remaining": left, "dropped": dropped, "lines": lines}
    except Stop as stop:
        return {"result": stop.result, "sentence": stop.sentence, "resolved": {}, "remaining": [], "dropped": [],
                "lines": lines}
    except Exception as exc:  # noqa: BLE001 — the caller reads a result, never a traceback
        return {"result": "blad", "sentence": f"Rozstrzyganie przerwane nieoczekiwanym błędem: {one_line(repr(exc))}",
                "resolved": {}, "remaining": [], "dropped": [], "lines": lines}


# ── the whole pass ──

def sync_once(run: Run) -> tuple[str, str]:
    """One fetch-decide-act pass. Returns (result, sentence); a push rejected because origin
    moved raises Retry the first time, a branch moved by a commit during the pass raises Moved."""
    repo = run.repo
    fetch(run)
    old = out(repo.root, "rev-parse", f"refs/heads/{repo.branch}")
    up = out(repo.root, "rev-parse", repo.upstream)
    run.before = run.before or old
    ahead, behind = counts(repo.root, old, up)
    if behind and not run.operator:
        # The guard does not count a generated file, so one may lie where origin's changes go,
        # and the fast-forward would refuse it. It is no collision for the agent: the commit of
        # the work it was generated from regenerates it, and the next run passes. A person's run
        # does not wait for that commit: `clear_the_way` regenerates the file itself.
        dirty = dirty_files(repo.root)
        regenerated = generated_dirty(repo.root, dirty, run.cfg)
        blocked = dirty_in_the_way(repo.root, [d for d in dirty if d.path in regenerated],
                                   out(repo.root, "merge-base", old, up), up)
        if blocked:
            raise Stop("pominiety", f"{SKIPPED}{REASON_GENERATED} ({', '.join(blocked[:3])}"
                                    f"{f' i {len(blocked) - 3} kolejnych' if len(blocked) > 3 else ''}) — "
                                    "przeliczy go commit tej pracy; nic nie zmieniono.")

    def pushed_or_retry(sha: str, done: str) -> None:
        ok, err = push(run, sha)
        if ok:
            return
        if err == "odrzucony" and not run.push_retried:
            raise Retry()
        raise Stop("blad", f"{done}, ale push się nie powiódł ({err}) — nic nie zginęło, następny przebieg "
                           "spróbuje ponownie.")

    if ahead == 0 and behind == 0:
        run.after = old
        return "ok", f"Gałąź {repo.branch} zgodna z {repo.remote} ({short(old)}) — nic do zrobienia."

    if behind == 0:
        pushed_or_retry(old, f"Gałąź ma {ahead} naszych commitów")
        run.after = old
        return "ok", f"Wypchnięto {ahead} naszych commitów na {repo.remote} ({short(old)}); origin nie miał nic nowego."

    if ahead == 0:
        move_branch(run, old, up, up)
        run.after = up
        return "ok", (f"Zaciągnięto {behind} commitów z {repo.remote} ({short(old)} → {short(up)}); "
                      "nie było czego wypychać, praca w toku została nietknięta.")

    git(repo.root, "update-ref", run.ref("ours"), old)
    git(repo.root, "update-ref", run.ref("upstream"), up)
    found = check_collisions(run)
    if found:
        raise conflict(run, "zapowiedziana kolizja numerów — renumeracja z przepisaniem odwołań i commitami per "
                            "scope należy do agenta (skill `sa-sync-git`, krok 5c)", old=old, up=up,
                       tool_output=("kolizje numerów", "\n\n".join(f"$ {n}\n{t}" for n, t in found)))
    fork = out(repo.root, "merge-base", old, up)
    both_sides = changed_between(repo.root, fork, old) & changed_between(repo.root, fork, up)
    wt = open_worktree(run, old)
    settled, dropped = merge(run, wt, old, up)
    integrity(run, wt, old, up)
    # No plan of commit numbers written into files: a merge leaves every commit of ours with the
    # hash it had (the tool that rewrote them after a rebase is gone).
    regen_commits = regenerate(run, wt, old, up, both_sides)
    if git(wt, "status", "--porcelain").stdout.strip():
        raise conflict(run, "worktree po przebiegu ma niezacommitowane zmiany",
                       old=old, new=out(wt, "rev-parse", "HEAD"), up=up)
    new = out(wt, "rev-parse", "HEAD")
    twice = new_duplicates(run, new, old, up)
    if twice:
        raise conflict(run, "wynik scalenia niesie numer zadania pod dwiema ścieżkami, którego ani nasza strona, ani "
                            f"origin tak nie miały ({duplicates_line(twice)}) — zadanie przeniesione po obu stronach w "
                            "różne miejsca albo kopia rezerwacji, której reguła nie rozpoznała; jedno zadanie zostawia "
                            "się pod jedną ścieżką, dwa różne dostają różne numery (skill `sa-sync-git`, krok 5c)",
                       old=old, new=new, up=up,
                       tool_output=("podwójne numery zadań", "\n\n".join(f"$ {n}\n{t}" for n, t in twice)))
    git(repo.root, "update-ref", run.ref("result"), new)
    move_branch(run, old, new, up)
    close_worktree(run)
    done = f"Scalono {ahead} naszych commitów z {behind} z {repo.remote}"
    pushed_or_retry(new, done)
    run.after = new
    extra = []
    if settled:
        extra.append(f"konflikty rozstrzygnięte mechanicznie: {settled}")
    if dropped:
        extra.append(f"kopie rezerwacji przeniesione po jednej stronie, usunięte: {len(dropped)}")
    if regen_commits:
        extra.append(f"commity przeliczenia: {regen_commits}")
    tail = f"; {', '.join(extra)}" if extra else ""
    return "ok", f"{done} i wypchnięto ({short(old)} → {short(new)}{tail}); praca w toku została nietknięta."


def append_event(run: Run, result: str, sentence: str) -> str | None:
    """One ledger entry per run. Returns a warning when the entry could not be written."""
    spec = run.cfg["events"].get("append")
    if not spec:
        return None
    import yaml
    entry = {"typ": "przebieg_synchronizacji", "encja": run.cfg["events"].get("entity", "."),
             "system": f"git/{run.repo.remote}", "wynik": result}
    if run.before:
        entry["przed"] = short(run.before)
    if run.after:
        entry["po"] = short(run.after)
    entry["co"] = one_line(sentence, 300)
    cmd = script_cmd(spec, run.repo.root, run.values())
    stream = event_stream(run)
    if stream:
        cmd += ["--stream", stream]  # an automaton's stream: script + run
    r = run_cmd(cmd, run.repo.root, input=yaml.safe_dump(entry, allow_unicode=True, sort_keys=False), timeout=120)
    if r.returncode:
        return f"uwaga: wpis do dziennika zdarzeń nie powstał — {one_line(r.stderr or r.stdout, 200)}"
    return None


def event_stream(run: Run) -> str | None:
    """The stream a run's entry goes into: None leaves it to append.py — $EVENTS_STREAM, else the calling
    session's own — or `sync-mechanical-<run>`, an automaton's stream, which no session's branch carries
    and the pre-commit hook stages with any commit of that working tree.

    The automaton's when no session calls, and when the session works in another checkout than the one the run
    synchronises — a worktree session landing its result in the main directory (`land`, `run --operator`): its
    entry written there under the session's name is a second file of the session's stream beside the one its
    branch carries, and while it lies there untracked the main directory's `git merge --ff-only` refuses (11.11,
    commit 0c4f677ac5). Whether the session works here is the session register's rule — its transcript lies in a
    directory this checkout owns (`owned_dirs` of `activity.transcripts_module`). Without that module, the
    session's stream, as before; a module that cannot answer, or a session id that is no plain stream name, the
    automaton's. `entry["sesja"]` names the session in either stream (append.py). Never raises."""
    if os.environ.get("EVENTS_STREAM"):
        return None
    automaton = f"sync-mechanical-{run.run_id}"
    session = os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", session):
        return automaton
    try:
        module = transcripts_module(run.repo.root, run.cfg)
        if module is None:
            return None
        owned = module.owned_dirs(run.repo.root)
        return None if any((Path(d) / f"{session}.jsonl").is_file() for d in owned) else automaton
    except Exception:  # noqa: BLE001 — the entry is written all the same, in the stream no session's branch carries
        return automaton


def execute(cwd: Path, cfg: dict, *, now: datetime | None = None, operator: bool = False) -> dict:
    """The `run` mode. Never raises: every path ends in a result dict."""
    now = now or datetime.now(timezone.utc)
    run: Run | None = None
    lock: Lock | None = None
    handoff: Path | None = None
    try:
        repo = locate(cwd)
        run = Run(repo, cfg, new_run_id(now), now, operator=operator)
        lock = Lock(repo, float(cfg["activity"]["lock_stale_minutes"]))
        if not lock.acquire():
            raise Stop("pominiety", f"{SKIPPED}{REASON_LOCK} w tym repozytorium.")
        if lock.note:
            run.log.append(lock.note)
        prune(repo, float(cfg["keep_days"]), now)
        pending = pending_handoff(repo)
        if pending:
            raise Stop("konflikt", f"Synchronizacja wstrzymana: czeka nierozstrzygnięty przebieg — {pending.as_posix()}",
                       pending)
        reasons, _ = guard(repo, cfg, os.environ.get("CLAUDE_CODE_SESSION_ID"), time.time(), operator=operator)
        if reasons:
            raise Stop("pominiety", SKIPPED + "; ".join(reasons) + " — nic nie zmieniono.")
        restarts = 0
        while True:
            try:
                result, sentence = sync_once(run)
                break
            except Retry:
                if run.push_retried:
                    raise Stop("blad", "Push odrzucony dwa razy, bo origin rusza się w trakcie — nic nie zginęło, "
                                       "następny przebieg spróbuje ponownie.")
                run.push_retried = True
                run.log.append("push odrzucony, bo origin ruszył się w trakcie — drugi przebieg")
            except Moved:
                close_worktree(run)
                if restarts == MAX_RESTARTS:
                    raise Stop("pominiety", f"{SKIPPED}{REASON_MOVED} "
                                            f"{MAX_RESTARTS + 1} podejść z rzędu — trwa praca, której commit uruchomi "
                                            f"własny przebieg; nic nie zginęło (refy {REF_NS}/{run.run_id}/).")
                restarts += 1
                run.log.append("gałąź przesunęła się w trakcie przebiegu (nowy commit) — przebieg od nowa")
            run.attempt += 1
    except Stop as stop:
        result, sentence, handoff = stop.result, stop.sentence, stop.handoff
    except Exception as exc:  # noqa: BLE001 — a hook must get a result, never a traceback
        result, sentence = "blad", f"Synchronizacja przerwana nieoczekiwanym błędem: {one_line(repr(exc))}"
    finally:
        if lock is not None:
            lock.release()
    if run is not None and handoff is None and (run.worktree is not None or run.tmp is not None
                                                or run.run_dir is not None):
        close_worktree(run)  # nothing waits for the agent, so the scratch worktree goes
    warning = append_event(run, result, sentence) if run is not None else None
    return {"result": result, "sentence": sentence, "before": run.before if run else None,
            "after": run.after if run else None, "handoff": handoff.as_posix() if handoff else None,
            "notes": (run.log if run else []) + ([warning] if warning else []),
            "run": run.run_id if run else None}


# ─────────────────────────────── bring ───────────────────────────────

def brought_sentence(run: Run) -> str:
    """The `ok` sentence of a branch brought in, from what the branch phase landed."""
    b = run.brought
    extra = [f"stan z gałęzi głównej w plikach stanu: {len(run.stale)}"]
    if b["settled"]:
        extra.append(f"konflikty rozstrzygnięte mechanicznie: {b['settled']}")
    if b["regen"]:
        extra.append(f"commity przeliczenia: {b['regen']}")
    return (f"Wprowadzono gałąź {b['ref']} ({b['count']} commitów) na {run.repo.branch} i wypchnięto "
            f"({short(b['from'])} → {short(run.after or b['to'])}; {', '.join(extra)}); "
            "praca w toku została nietknięta.")


def bring_once(run: Run, name: str) -> tuple[str, str]:
    """One pass of `bring`: the ordinary pass of the main branch with origin, then the branch merged into the main
    branch, level with origin, in a separate worktree — the run's merge path with the branch as the other side and the
    rule for state files (`keep_main_state`) — the main directory fast-forwarded and the result pushed. A push rejected
    because origin moved raises Retry the first time, a branch moved by a commit raises Moved."""
    repo = run.repo
    fetch(run)
    resolve_branch(repo, name)          # a wrong name stops here, before the ordinary pass moves anything
    try:
        result, sentence = sync_once(run)
    except Stop as stop:
        if stop.result in ("konflikt", "blad"):
            stop.sentence += not_brought(name)
        raise
    if not sentence.endswith("nic do zrobienia."):
        run.log.append(sentence)
    ref, sha = resolve_branch(repo, name)   # again: the fetch may have moved it
    main = out(repo.root, "rev-parse", f"refs/heads/{repo.branch}")
    up = out(repo.root, "rev-parse", repo.upstream)
    if main != up:
        raise Stop("blad", f"Wprowadzenie gałęzi przerwane: po zwykłym przebiegu gałąź {repo.branch} ({short(main)}) "
                           f"nie jest zgodna z {repo.upstream} ({short(up)}) — uruchom `sync.py bring --branch {name}` "
                           "jeszcze raz; nic z gałęzi nie wypchnięto.")
    if git(repo.root, "merge-base", "--is-ancestor", sha, main, check=False).returncode == 0:
        run.after = main
        if run.brought:
            return "ok", brought_sentence(run)
        return "ok", f"Gałąź {ref} jest już w gałęzi {repo.branch} ({short(main)}) — nic do wprowadzenia."
    run.bringing = {"branch": name, "ref": ref, "sha": sha, "origin": main}
    run.stale = []
    git(repo.root, "update-ref", run.ref("ours"), main)
    git(repo.root, "update-ref", run.ref("upstream"), sha)
    found = check_collisions(run, against=sha)
    if found:
        raise conflict(run, f"zapowiedziana kolizja numerów z gałęzią {ref} — renumeracja z przepisaniem odwołań i "
                            "commitami per scope należy do agenta (skill `sa-sync-git`, krok 5c)", old=main, up=sha,
                       tool_output=("kolizje numerów", "\n\n".join(f"$ {n}\n{t}" for n, t in found)))
    fork = out(repo.root, "merge-base", main, sha)
    both_sides = changed_between(repo.root, fork, main) & changed_between(repo.root, fork, sha)
    wt = open_worktree(run, main)
    count = int(out(repo.root, "rev-list", "--count", "--no-merges", f"{main}..{sha}"))
    subject = bring_subject(name, count)

    def prepare(tree: Path) -> str | None:
        kept = keep_main_state(run, tree, fork, main, sha)
        run.stale = [k["path"] for k in kept]
        if not kept:
            return None
        message = "\n".join([subject, "", f"Stan z gałęzi głównej (nowszy niż na {ref}) w plikach stanu:",
                             *(f"- {k['path']} — {repo.branch}: {k['main_at']} > {ref}: {k['branch_at']}"
                               for k in kept)])
        # Into MERGE_MSG too, so the hand-off's commands and the helper's `finish` (`commit --no-edit`) keep it.
        msg = Path(out(tree, "rev-parse", "--path-format=absolute", "--git-path", "MERGE_MSG"))
        msg.write_bytes((message + "\n").encode("utf-8"))
        return message

    settled, _dropped = merge(run, wt, main, sha, message=subject, prepare=prepare)
    integrity(run, wt, main, sha)
    regen_commits = regenerate(run, wt, main, sha, both_sides)
    if git(wt, "status", "--porcelain").stdout.strip():
        raise conflict(run, "worktree po wprowadzeniu gałęzi ma niezacommitowane zmiany",
                       old=main, new=out(wt, "rev-parse", "HEAD"), up=sha)
    new = out(wt, "rev-parse", "HEAD")
    twice = new_duplicates(run, new, main, up, brought=sha)
    if twice:
        raise conflict(run, "wynik wprowadzenia gałęzi niesie numer zadania pod dwiema ścieżkami, którego ani gałąź "
                            f"główna, ani wprowadzana gałąź tak nie miały ({duplicates_line(twice)}) — jedno zadanie "
                            "zostawia się pod jedną ścieżką, dwa różne dostają różne numery (skill `sa-sync-git`, "
                            "krok 5c)", old=main, new=new, up=sha,
                       tool_output=("podwójne numery zadań", "\n\n".join(f"$ {n}\n{t}" for n, t in twice)))
    git(repo.root, "update-ref", run.ref("result"), new)
    move_branch(run, main, new, sha)
    run.brought = {"ref": ref, "sha": sha, "from": main, "to": new, "count": count, "settled": settled,
                   "regen": regen_commits}
    close_worktree(run)
    ok, err = push(run, new)
    if not ok:
        if err == "odrzucony" and not run.push_retried:
            raise Retry()
        raise Stop("blad", f"Wprowadzono gałąź {ref} do gałęzi {repo.branch} ({short(new)}), ale push się nie powiódł "
                           f"({err}) — nic nie zginęło, następny przebieg spróbuje ponownie.")
    run.after = new
    return "ok", brought_sentence(run)


def bring(cwd: Path, cfg: dict, name: str, *, now: datetime | None = None) -> dict:
    """The `bring` mode: another branch brought into the main branch on the main checkout, whatever checkout `cwd` is.
    The skeleton of `execute` — the lock, the retention, a stopped run waiting, the guard of a person's run, the
    restarts. Never raises: every path ends in a result dict, with `branch`, `ref`, `stage` (`sync` — stopped in the
    ordinary pass; `branch` — stopped merging the branch; `done`) and `stale` beside the keys of `execute`."""
    now = now or datetime.now(timezone.utc)
    run: Run | None = None
    lock: Lock | None = None
    handoff: Path | None = None
    try:
        repo = locate(main_checkout(cwd))
        run = Run(repo, cfg, new_run_id(now), now, operator=True)
        main = main_branch()
        if repo.branch != main:
            raise Stop("blad", f"Wprowadzenie gałęzi przerwane: bring wprowadza tylko na gałąź główną ({main}); "
                               f"główny katalog stoi na {repo.branch}.")
        lock = Lock(repo, float(cfg["activity"]["lock_stale_minutes"]))
        if not lock.acquire():
            raise Stop("pominiety", f"{SKIPPED}{REASON_LOCK} w tym repozytorium.")
        if lock.note:
            run.log.append(lock.note)
        prune(repo, float(cfg["keep_days"]), now)
        pending = pending_handoff(repo)
        if pending:
            # The ordinary pass would stop on it too (`stage: sync`): the branch is not brought, and the sentence says so.
            raise Stop("konflikt", f"Synchronizacja wstrzymana: czeka nierozstrzygnięty przebieg — {pending.as_posix()}."
                       + not_brought(name), pending)
        reasons, _ = guard(repo, cfg, os.environ.get("CLAUDE_CODE_SESSION_ID"), time.time(), operator=True)
        if reasons:
            raise Stop("pominiety", SKIPPED + "; ".join(reasons) + " — nic nie zmieniono.")
        restarts = 0
        while True:
            run.bringing = None
            try:
                result, sentence = bring_once(run, name)
                break
            except Retry:
                if run.push_retried:
                    raise Stop("blad", "Push odrzucony dwa razy, bo origin rusza się w trakcie — nic nie zginęło, "
                                       "następny przebieg spróbuje ponownie.")
                run.push_retried = True
                run.log.append("push odrzucony, bo origin ruszył się w trakcie — drugi przebieg")
            except Moved:
                close_worktree(run)
                if restarts == MAX_RESTARTS:
                    raise Stop("pominiety", f"{SKIPPED}{REASON_MOVED} "
                                            f"{MAX_RESTARTS + 1} podejść z rzędu — trwa praca, której commit uruchomi "
                                            f"własny przebieg; nic nie zginęło (refy {REF_NS}/{run.run_id}/).")
                restarts += 1
                run.log.append("gałąź przesunęła się w trakcie przebiegu (nowy commit) — przebieg od nowa")
            run.attempt += 1
    except Stop as stop:
        result, sentence, handoff = stop.result, stop.sentence, stop.handoff
    except Exception as exc:  # noqa: BLE001 — the caller reads a result, never a traceback
        result, sentence = "blad", f"Wprowadzenie gałęzi przerwane nieoczekiwanym błędem: {one_line(repr(exc))}"
    finally:
        if lock is not None:
            lock.release()
    if run is not None and handoff is None and (run.worktree is not None or run.tmp is not None
                                                or run.run_dir is not None):
        close_worktree(run)  # nothing waits for the agent, so the scratch worktree goes
    warning = append_event(run, result, sentence) if run is not None else None
    bringing = run.bringing if run is not None else None
    ref = bringing["ref"] if bringing else (run.brought["ref"] if run is not None and run.brought else None)
    return {"result": result, "sentence": sentence, "before": run.before if run else None,
            "after": run.after if run else None, "handoff": handoff.as_posix() if handoff else None,
            "notes": (run.log if run else []) + ([warning] if warning else []),
            "run": run.run_id if run else None, "branch": name, "ref": ref,
            "stage": "done" if result == "ok" else ("branch" if bringing else "sync"),
            "stale": sorted(run.stale) if run is not None else []}


# ─────────────────────────────── land ───────────────────────────────

def land(cwd: Path, cfg: dict, worktree: Path, scratch: Path | None = None, *, now: datetime | None = None) -> dict:
    """The `land` mode: the result of a worktree settled by hand into the main directory, then to
    origin. Each step goes only when the one before it succeeded, and the worktree is removed only
    once the branch holds its result, so a stop never costs a resolved conflict. Never raises."""
    now = now or datetime.now(timezone.utc)
    run: Run | None = None
    lock: Lock | None = None
    handoff: Path | None = None
    try:
        wt = worktree.resolve()
        # A run `bring` stopped (its state carries `bring`) lands on the main checkout: the session that settled it
        # may work in its own worktree on a branch with no upstream. Any other run — from `cwd`, as before.
        home = main_checkout(cwd)
        common = Path(out(home, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        state = run_state_for(common, wt) or {}
        bringing = state.get("bring") if isinstance(state.get("bring"), dict) else None
        repo = locate(home if bringing else cwd)
        run = Run(repo, cfg, new_run_id(now), now, operator=True)
        lock = Lock(repo, float(cfg["activity"]["lock_stale_minutes"]))
        if not lock.acquire():
            raise Stop("pominiety", f"Lądowanie pominięte: {REASON_LOCK} w tym repozytorium; nic nie zmieniono.")
        if path_key(str(wt)) not in live_worktrees(repo) or path_key(str(wt)) == path_key(str(repo.root)):
            raise Stop("blad", f"Lądowanie przerwane: {wt.as_posix()} nie jest osobnym worktree tego repozytorium.")
        if merge_in_progress(wt) or rebase_in_progress(wt) or git(wt, "status", "--porcelain").stdout.strip():
            raise Stop("konflikt", f"Lądowanie wstrzymane: worktree {wt.as_posix()} ma niezacommitowane zmiany albo "
                                   "trwające scalenie — dokończ je tam; główny katalog nietknięty, nic nie wypchnięto.")
        reasons, _ = guard(repo, cfg, os.environ.get("CLAUDE_CODE_SESSION_ID"), time.time(), operator=True)
        if reasons:
            raise Stop("pominiety", "Lądowanie pominięte: " + "; ".join(reasons) + " — nic nie zmieniono.")
        fetch(run)
        branch_ref = f"refs/heads/{repo.branch}"
        old = out(repo.root, "rev-parse", branch_ref)
        new = out(wt, "rev-parse", "HEAD")
        up = out(repo.root, "rev-parse", repo.upstream)
        run.before = old

        def lacks(what: str, sha: str, ref: str) -> Stop:
            n = out(repo.root, "rev-list", "--count", f"{new}..{sha}")
            return Stop("konflikt", f"Lądowanie wstrzymane: {what} ma commity, których wynik nie ma ({n}) — scal `{ref}` "
                                    f"w worktree {wt.as_posix()} (skill sa-sync-git, krok 8) i uruchom land jeszcze raz; "
                                    "główny katalog nietknięty, nic nie wypchnięto.")

        if git(repo.root, "merge-base", "--is-ancestor", old, new, check=False).returncode:
            raise lacks(f"gałąź {repo.branch}", old, repo.branch)
        if git(repo.root, "merge-base", "--is-ancestor", up, new, check=False).returncode:
            raise lacks(repo.remote, up, f"{repo.remote}/{repo.remote_branch}")
        twice = new_duplicates(run, new, old, up, brought=bringing.get("sha") if bringing else None)
        if twice:
            raise Stop("konflikt", f"Lądowanie wstrzymane: wynik niesie numer zadania pod dwiema ścieżkami, którego ani "
                                   f"gałąź {repo.branch}, ani {repo.remote} tak nie mają ({duplicates_line(twice)}) — "
                                   f"zostaw jedno zadanie pod jedną ścieżką albo daj dwóm różnym różne numery w worktree "
                                   f"{wt.as_posix()} (skill sa-sync-git, krok 5c) i uruchom land jeszcze raz; główny "
                                   "katalog nietknięty, nic nie wypchnięto.")
        run.worktree = wt  # for the hand-off a refusal writes
        try:
            move_branch(run, old, new, up)
        except Moved:
            raise lacks(f"gałąź {repo.branch}", out(repo.root, "rev-parse", branch_ref), repo.branch) from None
        run.after = new
        close_worktree(run)
        if scratch is not None and run.worktree is None:
            remove_scratch(repo, wt, scratch.resolve(), run)
        ok, err = push(run, new)
        if not ok:
            raise Stop("blad", f"Wynik jest w gałęzi {repo.branch} ({short(new)}), ale push się nie powiódł ({err}) — nic "
                               "nie zginęło; `sync.py run --operator` scali origin i wypchnie.")
        result, sentence = "ok", (f"Wynik wylądował w głównym katalogu i wypchnięto ({short(old)} → {short(new)}); "
                                  "praca w toku została nietknięta.")
    except Stop as stop:
        result, sentence, handoff = stop.result, stop.sentence, stop.handoff
    except Exception as exc:  # noqa: BLE001 — the caller reads a result, never a traceback
        result, sentence = "blad", f"Lądowanie przerwane nieoczekiwanym błędem: {one_line(repr(exc))}"
    finally:
        if lock is not None:
            lock.release()
    warning = append_event(run, result, sentence) if run is not None else None
    return {"result": result, "sentence": sentence, "before": run.before if run else None,
            "after": run.after if run else None, "handoff": handoff.as_posix() if handoff else None,
            "notes": (run.log if run else []) + ([warning] if warning else []),
            "run": run.run_id if run else None}


def remove_scratch(repo: Repo, wt: Path, scratch: Path, run: Run) -> None:
    """The directory the agent made for the worktree, once nothing registered lies in it. Only a
    directory the landed worktree lay under, so a wrong argument deletes nothing else."""
    if not wt.is_relative_to(scratch) or scratch == wt:
        run.log.append(f"uwaga: {scratch.as_posix()} nie zawierał tego worktree — zostaje")
        return
    if any(Path(p).is_relative_to(scratch) for p in
           (line[len("worktree "):] for line in git(repo.root, "worktree", "list", "--porcelain").stdout.splitlines()
            if line.startswith("worktree "))):
        run.log.append(f"uwaga: w {scratch.as_posix()} leży jeszcze inny worktree — katalog zostaje")
        return
    try:
        rmtree(scratch)
    except OSError as exc:
        run.log.append(f"uwaga: katalog {scratch.as_posix()} nie dał się usunąć ({one_line(str(exc))})")


# ─────────────────────────────── check ───────────────────────────────

def inspect(cwd: Path, cfg: dict, *, do_fetch: bool = True) -> dict:
    """The `check` mode: what a run would find, changing nothing but remote-tracking refs (and
    the loose objects a trial merge writes, which nothing references)."""
    lines: list[str] = []
    try:
        repo = locate(cwd)
    except Stop as stop:
        return {"result": stop.result, "sentence": "Przebieg: " + stop.sentence, "lines": lines}
    run = Run(repo, cfg, "check", datetime.now(timezone.utc))
    try:
        reasons, dirty = guard(repo, cfg, os.environ.get("CLAUDE_CODE_SESSION_ID"), time.time())
    except Stop as stop:
        return {"result": stop.result, "sentence": "Przebieg: " + stop.sentence, "lines": lines}
    lines.append("strażnik: " + ("; ".join(reasons) if reasons else "nic nie pisze"))
    pending = pending_handoff(repo)
    if pending:
        lines.append(f"czeka zatrzymany przebieg: {pending.as_posix()}")
    if do_fetch:
        try:
            fetch(run)
        except Stop as stop:
            return {"result": "blad", "sentence": "Przebieg: " + stop.sentence, "lines": lines}
    old = out(repo.root, "rev-parse", f"refs/heads/{repo.branch}")
    up = out(repo.root, "rev-parse", repo.upstream)
    ahead, behind = counts(repo.root, old, up)
    lines.append(f"gałąź {repo.branch}: naszych {ahead}, z {repo.remote} {behind} ({short(old)} / {short(up)})")
    lines.append(f"brudne pliki w głównym katalogu: {len(dirty)}")
    stops = bool(pending)
    fork = out(repo.root, "merge-base", old, up)
    if behind:
        # What origin brings is what changed from the fork to origin; measured from our HEAD it
        # would also list the files of our own unpushed commits.
        in_way = dirty_in_the_way(repo.root, dirty, fork, up)
        regenerated = generated_dirty(repo.root, dirty, cfg)
        generated_in_way = [p for p in in_way if p in regenerated]
        in_way = [p for p in in_way if p not in regenerated]
        lines.append("brudne na drodze zmian z originu: " + (", ".join(in_way) if in_way else "brak"))
        if generated_in_way:
            lines.append("generowane z pracy w toku na drodze zmian z originu: " + ", ".join(generated_in_way))
            reasons.append(f"{REASON_GENERATED} ({', '.join(generated_in_way)})")
        stops = stops or bool(in_way)
    if ahead and behind:
        both = sorted(changed_between(repo.root, fork, old) & changed_between(repo.root, fork, up))
        lines.append("pliki zmienione po obu stronach: "
                     + ((", ".join(both[:20]) + (" …" if len(both) > 20 else "")) if both else "brak"))
        mt = git(repo.root, "merge-tree", "--write-tree", "--name-only", "--no-messages", old, up, check=False)
        conflicted = [p for p in mt.stdout.splitlines()[1:] if p] if mt.returncode == 1 else []
        keep = cfg["generated"].get("keep_on_merge") or []
        lines.append("przewidywane konflikty (scalenie próbne): " + (", ".join(conflicted) if conflicted else "brak"))
        try:
            found = check_collisions(run)
        except Stop as stop:
            found = [("sprawdzenie kolizji", stop.sentence)]
        lines.append("kolizje numerów: " + ("; ".join(n for n, _ in found) if found else "brak"))
        stops = stops or bool(found) or any(p not in keep for p in conflicted)
    if reasons:
        result, sentence = "pominiety", "Przebieg: zostałby pominięty — " + "; ".join(reasons) + "."
    elif stops:
        result, sentence = "konflikt", ("Przebieg: zatrzymałby się i oddał sprawę agentowi — "
                                        + ("czeka nierozstrzygnięty przebieg." if pending
                                           else "przewidywany konflikt, kolizja numerów albo brudny plik na drodze."))
    elif not ahead and not behind:
        result, sentence = "ok", "Przebieg: nic do zrobienia — gałąź zgodna z originem."
    elif not behind:
        result, sentence = "ok", f"Przebieg: wypchnąłby {ahead} naszych commitów."
    elif not ahead:
        result, sentence = "ok", f"Przebieg: zaciągnąłby {behind} commitów z originu."
    else:
        result, sentence = "ok", f"Przebieg: scaliłby {ahead} naszych commitów z {behind} z originu i wypchnął."
    return {"result": result, "sentence": sentence, "lines": lines}


# ─────────────────────────────── the post-commit hook ───────────────────────────────

def spawn_run(root: Path, config: Path) -> None:
    """`run` in a process nobody waits for: the hook must not hold the commit for the tens of
    seconds a merge takes. Detached with no console on Windows (its git children carry
    NO_WINDOW), in a session of its own elsewhere; git's hook variables stripped."""
    command = [sys.executable, str(Path(__file__).resolve()), "run", "--config", str(config)]
    env = {k: v for k, v in os.environ.items() if k not in GIT_HOOK_ENV and k != RUNNING_ENV}
    env["PYTHONUTF8"] = "1"
    if os.name == "nt":
        flags = {"creationflags": 0x00000008 | 0x00000200}  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        flags = {"start_new_session": True}
    try:
        subprocess.Popen(command, cwd=str(root), env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **flags)
    except OSError:
        pass


def code_paths(root: Path, config: Path, cfg: dict) -> list[str]:
    """What a run starts and reads as code, as repository paths: this tool's directory, its
    configuration, and every script and settings file the configuration names — a script with
    the directory it lies in, whose neighbours it loads. Paths outside the repository are left
    out: nothing the repository's commits hold."""
    base = root.resolve()
    found: set[str] = set()

    def add(path: Path) -> None:
        try:
            found.add(path.resolve().relative_to(base).as_posix())
        except (ValueError, OSError):
            pass

    def walk(value) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and value.endswith((".py", ".yaml", ".yml")) and not set(value) & set("{*?["):
            path = Path(value) if Path(value).is_absolute() else root / value
            if path.is_file():
                add(path)
                if value.endswith(".py"):
                    add(path.parent)

    add(HERE)
    add(config)
    walk(cfg)
    return sorted(found)


def code_out_of_step(root: Path, paths: list[str]) -> bool:
    """Whether any of `paths` differs on the disk from HEAD — changed, staged and not
    committed, deleted or untracked; a `git status` that fails counts as a difference."""
    if not paths:
        return False
    r = git(root, "status", "--porcelain", "--no-renames", "--untracked-files=all", "--", *paths, check=False)
    return r.returncode != 0 or bool(r.stdout.strip())


def hook(cwd: Path, config: Path) -> int:
    """The post-commit hook's call. Never fails and never waits: it decides in a few git calls
    whether a run makes sense for this commit and hands it to a detached process.

    No run — and no ledger entry — when synchronisation is switched off, when the call comes
    from inside a run, in a linked worktree (synchronisation is the main directory's), on a
    commit a rebase, cherry-pick, merge or revert is replaying, and on a branch with nothing to
    synchronise with. A stopped run waiting for the agent is said in one sentence instead: a
    new run would only stop on it again.

    Nor when the code a run starts differs on the disk from HEAD (`code_paths`), said in one
    sentence: the run pushes to origin and starts the scripts the configuration names from the
    working tree, so another session's uncommitted change to one of them would go out under
    somebody else's commit. The detached run outlives the hook, so it cannot run from
    a copy of HEAD the way the hook's other parts do; the next commit with the code in step
    attempts it again. The post-commit hook checks this file's own directory before starting it.

    On a station where the events ledger cannot tell who writes (`writer_unknown`), one sentence
    on stderr says so with the command that fixes it, and the run starts all the same."""
    if os.environ.get(OFF_ENV) or os.environ.get(RUNNING_ENV):
        return 0
    try:
        repo = locate(cwd)
    except Stop:
        return 0
    if os.path.normcase(os.path.abspath(repo.git_dir)) != os.path.normcase(os.path.abspath(repo.common_dir)):
        return 0
    if any((repo.git_dir / n).exists() for n in IN_PROGRESS):
        return 0
    try:
        pending = pending_handoff(repo)
    except Stop:
        return 0
    if pending:
        print(f"Synchronizacja z {repo.remote} wstrzymana: czeka zatrzymany przebieg — {pending.as_posix()}. "
              "Kiedy go rozstrzygnąć, decydujesz sam (reguły R12 i R17); jak — skill sa-sync-git.",
              file=sys.stderr)
        return 0
    try:
        cfg = load_config(config)
        out_of_step = code_out_of_step(repo.root, code_paths(repo.root, config, cfg))
    except Exception:  # noqa: BLE001 — a configuration that cannot be read is the run's to report
        cfg, out_of_step = None, False
    if out_of_step:
        print(f"Synchronizacja z {repo.remote} pominięta: kod, który uruchamia przebieg, różni się na dysku "
              "od ostatniego commita (czyjaś praca w toku) — przebieg ruszy przy następnym commicie "
              "z kodem zgodnym z commitem.", file=sys.stderr)
        return 0
    if cfg is not None and writer_unknown(repo.root, cfg):
        print(NO_WRITER, file=sys.stderr)
    spawn_run(repo.root, config)
    return 0


# Said by the hook, which the person or agent who committed sees; the run itself is detached with
# its output thrown away, so the entry it could not write was lost without a word.
NO_WRITER = ("Dziennik zdarzeń: nie wiadomo, kto pisze na tej stacji, więc wpis tego przebiegu synchronizacji "
             "i inne wpisy stąd nie powstaną — ustaw tożsamość stacji: "
             "tools/py tools/people/identity.py --init <id> (id osoby z rejestru osób).")


def writer_unknown(root: Path, cfg: dict) -> bool:
    """Whether the events ledger cannot tell who writes on this station, so it refuses the run's
    entry — and every other entry written here (`events: cannot tell who is writing`): finding 2
    of the observability trial on a client repository, where the onboarding step that names the
    station's person came after the first commit. Asked of the ledger's own module (`events.ledger`,
    its `resolve_writer`), which is the one home of who writes; the identity is never guessed here.
    False when the configuration names no ledger or its module cannot be read — nothing to say then."""
    if not cfg["events"].get("append") or not cfg["events"].get("ledger"):
        return False
    try:
        ledger_module(root, cfg).resolve_writer(None, root)
    except SystemExit:
        return True
    except Exception:  # noqa: BLE001 — a ledger that cannot be read is the run's to report
        return False
    return False


# ─────────────────────────────── heartbeat signals ───────────────────────────────

def ledger_module(root: Path, cfg: dict):
    """The events ledger's own module, from the path in the configuration — the format of the
    streams and who is writing on this station have one home, and it is not here."""
    spec = cfg["events"].get("ledger")
    if not spec:
        raise Stop("blad", "konfiguracja nie wskazuje modułu dziennika zdarzeń (events.ledger)")
    path = Path(spec) if Path(spec).is_absolute() else root / spec
    if not path.is_file():
        raise Stop("blad", f"nie ma modułu dziennika zdarzeń: {path.as_posix()}")
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    return load_module(path, "events_ledger_for_sync")


def load_module(path: Path, name: str):
    """Another tool's module from its file, loaded once per process under `name`."""
    if name in sys.modules:
        return sys.modules[name]
    loaded = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(loaded)
    sys.modules[name] = module  # dataclasses look their module up by name
    loaded.loader.exec_module(module)
    return module


def local_stamp(moment: datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def this_station(L, root: Path):
    """(this station's person, its name or None, a test of whether an entry was made here).

    An entry names its station (`stacja`); one that names another station was not made
    here, even when its writer is this station's person. An entry naming no station — written
    before the field existed, or on a station whose identity file names none — counts for the
    station of its writer's person: the person is the closest thing it says about where it was
    made. So on a station with no name the test takes that person's unnamed entries."""
    try:
        person = L.resolve_writer(None, root)
    except SystemExit as exc:
        raise Stop("blad", f"nie wiadomo, kto pisze na tej stacji — {exc}")
    # A ledger module older than the field (another checkout read by `stats`) knows no station.
    station = L.resolve_station(root) if hasattr(L, "resolve_station") else None
    field = getattr(L, "STATION_FIELD", "stacja")
    mine = re.compile(r"^EV-[0-9T.]+Z-" + re.escape(person) + r"(-[0-9a-z]{4})?$")

    def here(e) -> bool:
        named = e.data.get(field)
        return named == station if named else bool(mine.match(str(e.data.get("id", ""))))

    return person, station, here


# The age past which a dirty file counts as left behind, where the configuration names none.
STALE_DIRTY_HOURS = 24


def signal_last_sync(root: Path, cfg: dict, now: datetime) -> dict:
    """Whole days since this station last synchronised with a git remote and it worked — from
    the ledger, where every run, the hook's and the skill's, leaves an entry; which entries are
    this station's says `this_station`."""
    L = ledger_module(root, cfg)
    person, station, here = this_station(L, root)
    runs = [e for e in L.read_all(root).entries
            if e.data.get("typ") == "przebieg_synchronizacji"
            and str(e.data.get("system", "")).startswith("git/") and here(e)]
    ok = [e for e in runs if e.data.get("wynik") == "ok"]
    if not ok:
        who = f"stacji {station} (osoba {person})" if station else f"osoby {person} na stacji bez nazwy"
        raise Stop("blad", f"w dzienniku nie ma udanej synchronizacji z gitem {who} — "
                           "sygnał ruszy po pierwszym przebiegu z wynikiem ok")
    last_ok = L.id_time(ok[-1].data["id"])
    last = runs[-1]
    try:
        handoff = pending_handoff(locate(root))
    except Stop:
        handoff = None
    return {"value": int((now - last_ok).total_seconds() // 86400),
            "details": {"station": station or "bez nazwy", "person": person, "last_ok": local_stamp(last_ok),
                        "last_result": last.data.get("wynik"), "last_at": local_stamp(L.id_time(last.data["id"])),
                        "handoff": handoff.as_posix() if handoff else "—"},
            "items": []}


def signal_git_state(root: Path, cfg: dict, now: datetime) -> dict:
    """Our commits origin does not have yet, from the refs of the last fetch — the heartbeat
    never waits on the network — with what that reading is worth beside it. The age of the
    reading is `fetch_age`'s, the session-start hook's; one it cannot tell is shown as no number.
    It is measured against the clock when the files are read, not against `now`, which is taken
    before: the heartbeat runs beside the hook's fetch at the start of a session."""
    repo = locate(root, cfg)
    old = out(repo.root, "rev-parse", f"refs/heads/{repo.branch}")
    up = git(repo.root, "rev-parse", "-q", "--verify", repo.upstream, check=False).stdout.strip()
    if not up:
        raise Stop("blad", f"gałąź {repo.branch} nie ma jeszcze pobranego {repo.upstream}")
    ahead, behind = counts(repo.root, old, up)
    dirty = dirty_files(repo.root)
    age = fetch_age(repo.root, repo.remote_branch, repo.upstream, up)
    fetched = int(age // 60) if age is not None else None
    handoff = pending_handoff(repo)
    return {"value": ahead,
            "details": {"behind": behind, "fetched_minutes": fetched if fetched is not None else "—",
                        "changed": sum(1 for d in dirty if d.code != "??"),
                        "untracked": sum(1 for d in dirty if d.code == "??"),
                        "handoff": handoff.as_posix() if handoff else "—",
                        "upstream": f"{repo.remote}/{repo.remote_branch}"},
            "items": []}


def signal_stale_dirty_files(root: Path, cfg: dict, now: datetime) -> dict:
    """Changed or untracked files nothing has touched for `stale_dirty_hours` — the one reading
    that does not depend on knowing how they got stuck. What the system writes by itself leaves
    with the next commit and work in progress is touched, so a file that sits this long is either
    a clean-up that stopped working or work nobody finished: on 6.11.2026 such files had waited
    two days, one of them a lesson nobody committed, and no signal said so. Oldest first. A
    deleted file has no date and is passed over."""
    repo = locate(root, cfg)
    hours = int(cfg.get("stale_dirty_hours", STALE_DIRTY_HOURS))
    stale = []
    for item in dirty_files(repo.root):
        try:
            age = (now.timestamp() - (repo.root / item.path).stat().st_mtime) / 3600
        except OSError:
            continue
        if age >= hours:
            stale.append({"path": item.path, "hours": int(age)})
    stale.sort(key=lambda s: -s["hours"])
    return {"value": len(stale),
            "details": {"hours": hours, "oldest_hours": stale[0]["hours"] if stale else "—"},
            "items": stale}


SIGNALS = {"last-sync": signal_last_sync, "git-state": signal_git_state,
           "stale-dirty-files": signal_stale_dirty_files}


def signal(name: str, root: Path, cfg: dict, *, now: datetime | None = None) -> int:
    """Print one signal as the heartbeat's `command` kind reads it: JSON with `value`. A signal
    that cannot be counted ends with a non-zero code and one sentence — the heartbeat records
    it as a problem, which is the honest reading, not a zero."""
    try:
        payload = SIGNALS[name](Path(root), cfg, now or datetime.now(timezone.utc))
    except Stop as stop:
        print(stop.sentence, file=sys.stderr)
        return 3
    print(json.dumps(payload, ensure_ascii=False))
    return 0


# ─────────────────────────────── stats — the runs in the ledger ───────────────────────────────

ITEM = re.compile(r"^(?P<what>.+) (?P<age>\d+) min temu(?: i (?P<more>\d+) kolejnych)?$")
# Reasons that list what they found (youngest first), and reasons that do not.
LISTED = {REASON_SESSIONS: "sessions", REASON_FILES: "files", REASON_GENERATED: "generated-in-the-way"}
PLAIN = {REASON_GIT_OP: "git-operation", REASON_LOCK: "another-run", REASON_MOVED: "branch-moving"}
WRITER = re.compile(r"^EV-[0-9T.]+Z-(?P<writer>[a-z][a-z0-9-]*?)(?:-[0-9a-z]{4})?$")


def read_skip(sentence: str) -> dict[str, dict]:
    """The guard's reasons read back from the sentence of a run that stood down: kind → the
    items it listed (what, age in whole minutes, youngest first), how many more it named
    without listing them, and whether the list was read whole. The ledger keeps 300
    characters of the sentence, so the last reason of a long one is often cut."""
    text = sentence.removeprefix(SKIPPED)
    cut = text.endswith("…")
    text = text.rstrip("…").split(" — ")[0].rstrip(".")
    parts = text.split("; ")
    found: dict[str, dict] = {}
    for n, part in enumerate(parts):
        plain = next((kind for prefix, kind in PLAIN.items() if part.startswith(prefix)), None)
        prefix = next((p for p in LISTED if part.startswith(p)), None)
        if plain or prefix is None:
            found[plain or "other"] = {"items": [], "more": 0, "whole": True}
            continue
        inner = part[len(prefix):].strip()
        whole = inner.startswith("(") and inner.endswith(")") and not (cut and n == len(parts) - 1)
        items, more = [], 0
        for raw in inner.strip("()").split(", ") if inner.strip("()") else []:
            m = ITEM.match(raw)
            if not m:
                whole = False
                continue
            items.append((m["what"], int(m["age"])))
            more = int(m["more"] or 0)
        found[LISTED[prefix]] = {"items": items, "more": more, "whole": whole}
    return found


def generated_path(path: str, cfg: dict) -> bool:
    """A path the guard no longer counts when its change is generated: a file generated whole, or
    a file with generated regions. After the fact the ledger cannot tell whether a board changed
    only inside its regions, so a board counts here as generated — an upper bound."""
    gen = cfg["generated"]
    return matches(path, list(gen.get("keep_on_merge") or [])) or \
        any(fnmatch.fnmatch(path, r["pattern"]) for r in gen.get("regions") or [])


def would_pass(reasons: dict[str, dict], window: float, cfg: dict, count_generated: bool) -> bool:
    """Whether a run that stood down would have gone on with the guard's window at `window`
    minutes, counting generated files or not. Anything the sentence does not settle — a reason
    with no age, a list cut before its youngest file of somebody's work — stands down, so the
    answer is a lower bound on what a change lets through."""
    if any(kind not in ("sessions", "files") for kind in reasons):
        return False
    sessions = reasons.get("sessions")
    if sessions and (not sessions["items"] or sessions["items"][0][1] <= window):
        return False
    files = reasons.get("files")
    if files:
        items = files["items"]
        counted = [i for i in items if count_generated or not generated_path(i[0], cfg)]
        if counted and counted[0][1] <= window:
            return False
        if files["whole"] and not files["more"]:
            return True
        # What the sentence did not list is older than the oldest file it did.
        return bool(items) and items[-1][1] > window
    return True


PLACE_HERE = "ten katalog"
PLACE_TREE = "drzewo robocze albo podkatalog tego katalogu"
PLACE_ELSEWHERE = "inny katalog (inne repozytorium)"
PLACE_UNKNOWN = "nieznana na tej stacji"


def session_places(root: Path, cfg: dict | None = None) -> dict[str, str]:
    """Where each session of this station worked, by the first eight characters of its id — the
    part the guard's sentence keeps: the harness names a transcript's directory after the
    session's working directory, every character but a letter or a digit turned into `-`. Every
    config folder of the station counts (`projects_dirs`)."""
    key = (lambda name: name.lower()) if os.name == "nt" else (lambda name: name)
    slug = key(re.sub(r"[^A-Za-z0-9]", "-", str(Path(root).resolve())))
    places: dict[str, str] = {}
    for d in (d for base in projects_dirs(root, cfg) if base.is_dir() for d in base.iterdir()):
        if not d.is_dir():
            continue
        name = key(d.name)
        place = PLACE_HERE if name == slug else PLACE_TREE if name.startswith(slug + "-") else PLACE_ELSEWHERE
        for f in d.iterdir():
            places.setdefault((f.stem if f.suffix == ".jsonl" else f.name)[:8], place)
    return places


def stats(root: Path, cfg: dict, *, since: datetime | None = None, until: datetime | None = None,
          windows: tuple[float, ...] = (60, 30, 15, 5), refs: list[str] | None = None) -> dict:
    """What the ledger says about the git synchronisation runs between two moments, and how many
    commits the history has from the same time. Reads the ledger with its own module and git,
    changes nothing."""
    L = ledger_module(root, cfg)
    runs = [e for e in L.read_all(root).entries
            if e.data.get("typ") == "przebieg_synchronizacji" and str(e.data.get("system", "")).startswith("git/")]
    runs = [e for e in runs if (since is None or L.id_time(e.id) >= since) and (until is None or L.id_time(e.id) < until)]
    since = since or (L.id_time(runs[0].id) if runs else None)
    until = until or datetime.now(timezone.utc)
    by: dict[str, dict[str, dict[str, int]]] = {"writer": {}, "station": {}}
    reasons_count: dict[str, int] = {}
    only: dict[str, int] = {}
    files = {"total": 0, "with_generated": 0, "only_generated": 0, "with_work": 0, "undetermined": 0}
    passing = {w: {"with_generated": 0, "without_generated": 0} for w in windows}
    skipped = 0
    try:
        _person, _station, here = this_station(L, root)
    except Stop:
        here = None
    places = session_places(root, cfg) if here else {}
    where: dict[str, int] = {}
    none_here = 0
    for e in runs:
        result = str(e.data.get("wynik"))
        m = WRITER.match(e.id)
        for key, value in (("writer", m["writer"] if m else "?"), ("station", e.data.get("stacja") or "bez pola")):
            row = by[key].setdefault(value, {})
            row[result] = row.get(result, 0) + 1
        if result != "pominiety":
            continue
        skipped += 1
        reasons = read_skip(str(e.data.get("co", "")))
        for kind in reasons:
            reasons_count[kind] = reasons_count.get(kind, 0) + 1
        if len(reasons) == 1:
            kind = next(iter(reasons))
            only[kind] = only.get(kind, 0) + 1
        sessions = reasons.get("sessions")
        if here and here(e) and sessions and sessions["items"]:
            # Transcripts stay on the station that wrote them, so only this station's runs say
            # where their sessions worked.
            found = [places.get(sid, PLACE_UNKNOWN) for sid, _age in sessions["items"]]
            where[found[0]] = where.get(found[0], 0) + 1
            none_here += sessions["whole"] and not sessions["more"] and \
                all(f in (PLACE_ELSEWHERE, PLACE_UNKNOWN) for f in found)
        listed = reasons.get("files")
        if listed:
            files["total"] += 1
            files["with_generated"] += any(generated_path(p, cfg) for p, _age in listed["items"])
            if any(not generated_path(p, cfg) for p, _age in listed["items"]):
                files["with_work"] += 1
            elif listed["whole"] and not listed["more"] and listed["items"]:
                files["only_generated"] += 1
            else:
                files["undetermined"] += 1
        for w in windows:
            passing[w]["with_generated"] += would_pass(reasons, w, cfg, True)
            passing[w]["without_generated"] += would_pass(reasons, w, cfg, False)
    commits: dict[str, int] = {}
    if since is not None:
        if refs is None:
            refs = ["HEAD"]
            try:
                refs.append(locate(root).upstream)
            except Stop:
                pass
        log = git(root, "log", "--no-merges", f"--since={since.isoformat()}", f"--until={until.isoformat()}",
                  "--format=%an", *refs, check=False).stdout.splitlines()
        for author in log:
            commits[author] = commits.get(author, 0) + 1
    return {"since": since.isoformat() if since else None, "until": until.isoformat(), "runs": len(runs),
            "by_writer": by["writer"], "by_station": by["station"], "skipped": skipped,
            "reasons": reasons_count, "only_reason": only, "files": files,
            "windows": [{"window_min": w, **passing[w]} for w in windows],
            "youngest_session": where, "no_session_here": none_here,
            "commits": sum(commits.values()), "commits_by_author": commits, "refs": refs or []}


def render_stats(report: dict) -> str:
    def results(row: dict) -> str:
        return ", ".join(f"{k} {v}" for k, v in sorted(row.items(), key=lambda kv: -kv[1]))

    lines = [f"Przebiegi synchronizacji z gitem w dzienniku od {report['since']} do {report['until']}: {report['runs']}."]
    lines += [f"  piszący {w}: {results(r)}" for w, r in sorted(report["by_writer"].items())]
    lines += [f"  stacja {w}: {results(r)}" for w, r in sorted(report["by_station"].items())]
    lines.append(f"Commity w tym czasie ({' '.join(report['refs'])}, bez scaleń): {report['commits']} — "
                 + ", ".join(f"{a} {n}" for a, n in sorted(report["commits_by_author"].items(), key=lambda kv: -kv[1])))
    lines.append(f"Pominięte: {report['skipped']}. Powody (przebieg może mieć kilka): "
                 + ", ".join(f"{k} {v}" for k, v in sorted(report["reasons"].items(), key=lambda kv: -kv[1])) + ".")
    lines.append("  jedyny powód: " + (", ".join(f"{k} {v}" for k, v in sorted(report["only_reason"].items(),
                                                                                key=lambda kv: -kv[1])) or "—"))
    f = report["files"]
    lines.append(f"Powód „świeże pliki”: {f['total']} — wśród wypisanych plik generowany {f['with_generated']}; "
                 f"plik czyjejś pracy {f['with_work']}, "
                 f"same pliki generowane (albo tablice z sekcją generowaną) {f['only_generated']}, "
                 f"nie do ustalenia (lista ucięta albo niepełna) {f['undetermined']}.")
    if report["youngest_session"]:
        lines.append("Najmłodsza inna sesja w przebiegach tej stacji, pominiętych przez sesje: "
                     + ", ".join(f"{k} {v}" for k, v in sorted(report["youngest_session"].items(), key=lambda kv: -kv[1]))
                     + f"; pełna lista sesji bez żadnej z tego repozytorium: {report['no_session_here']}.")
    lines.append("Przeszłyby przy innym oknie strażnika (dolna granica — czego zdanie nie rozstrzyga, wstrzymuje):")
    for row in report["windows"]:
        lines.append(f"  okno {row['window_min']:g} min: licząc pliki generowane {row['with_generated']}, "
                     f"bez nich {row['without_generated']}")
    return "\n".join(lines)


# ─────────────────────────────── entry point ───────────────────────────────

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=["check", "run", "land", "settle", "hook", "signal", "stats", "bring"])
    ap.add_argument("name", nargs="?", choices=sorted(SIGNALS), help="signal: which one")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--root", default=None, help="signal, stats: the repository (default: the current directory)")
    ap.add_argument("--since", default=None, help="stats: from this moment (ISO; default: the first run in the ledger)")
    ap.add_argument("--until", default=None, help="stats: up to this moment (ISO; default: now)")
    ap.add_argument("--windows", default="60,30,15,5", help="stats: the guard windows to weigh, in minutes")
    ap.add_argument("--ref", action="append", default=None,
                    help="stats: whose commits to count (default: HEAD and the branch's upstream)")
    ap.add_argument("--no-fetch", action="store_true", help="check: do not fetch first")
    ap.add_argument("--operator", action="store_true",
                    help="run: a person asked for it — other sessions and fresh files do not stop it")
    ap.add_argument("--worktree", default=None, help="land: the settled worktree whose result goes into the branch")
    ap.add_argument("--scratch", default=None, help="land: the directory made for the worktree, removed with it")
    ap.add_argument("--branch", default=None, help="bring: the branch to bring into the main branch")
    ap.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    a = ap.parse_args(argv)
    if a.mode == "hook":
        return hook(Path.cwd(), Path(a.config).resolve())
    if a.mode == "signal":
        if not a.name:
            ap.error("signal needs a name: " + ", ".join(sorted(SIGNALS)))
        return signal(a.name, Path(a.root or Path.cwd()), load_config(Path(a.config)))
    if a.mode == "stats":
        def moment(value: str | None) -> datetime | None:
            return datetime.fromisoformat(value).astimezone(timezone.utc) if value else None
        try:
            report = stats(Path(a.root or Path.cwd()), load_config(Path(a.config)), since=moment(a.since),
                           until=moment(a.until), windows=tuple(float(w) for w in a.windows.split(",")), refs=a.ref)
        except Stop as stop:
            print(stop.sentence, file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False) if a.json else render_stats(report))
        return 0
    if a.mode == "settle":
        result = settle(Path.cwd(), load_config(Path(a.config)))
        print(json.dumps(result, ensure_ascii=False) if a.json else "\n".join(result["lines"] + [result["sentence"]]))
        return EXIT[result["result"]]
    if os.environ.get(RUNNING_ENV):
        print("Synchronizacja pominięta: wywołanie z wnętrza przebiegu synchronizacji.")
        return 0
    cfg = load_config(Path(a.config))
    if a.mode == "check":
        report = inspect(Path.cwd(), cfg, do_fetch=not a.no_fetch)
        if a.json:
            print(json.dumps(report, ensure_ascii=False))
        else:
            print("\n".join(report["lines"] + [report["sentence"]]))
        return EXIT.get(report["result"], 2)
    if a.mode == "land":
        if not a.worktree:
            ap.error("land needs --worktree")
        result = land(Path.cwd(), cfg, Path(a.worktree), Path(a.scratch) if a.scratch else None)
    elif a.mode == "bring":
        if not a.branch:
            ap.error("bring needs --branch")
        result = bring(Path.cwd(), cfg, a.branch)
    else:
        result = execute(Path.cwd(), cfg, operator=a.operator)
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print("\n".join(result["notes"] + [result["sentence"]]))
    return EXIT[result["result"]]


if __name__ == "__main__":
    sys.exit(main())
