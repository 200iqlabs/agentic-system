#!/usr/bin/env python3
"""A Claude Code session in the cloud keeps to the main branch by itself.

`start` (SessionStart hook) fetches the main branch from the remote and merges it into the
session branch when no tracked file is changed; on a conflict it aborts the merge and
names the files, without the network it says the branch may be stale. `stop` (Stop hook)
reminds the agent, once per state of the branch, that the branch carries commits the
remote main branch does not have. Both do nothing outside a cloud session
(CLAUDE_CODE_REMOTE=true): on a station the mechanical synchronisation and `/sa-sync-git`
keep the working tree in step.

    tools/py tools/cloud-session/master.py start --root <repo>   # hook input JSON on stdin
    tools/py tools/cloud-session/master.py stop --root <repo>

Neither ever fails the session: every outcome exits 0. Description and decisions:
tools/cloud-session/README.md.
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

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parent.parent
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}
# Variables through which git points a process at one repository; a hook started from a git
# hook (tests run from pre-commit) would otherwise act on that repository, not on --root.
GIT_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_COMMON_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX")
OPERATIONS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")
LIST_MAX = 5
TAG = "Sesja w chmurze"


def in_cloud(env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    return (env.get("CLAUDE_CODE_REMOTE") or "").strip().lower() == "true"


# --- configuration ------------------------------------------------------------------------

@dataclass
class Settings:
    remote: str
    branch: str
    fetch_attempts: int
    fetch_timeout: float
    fetch_pause: float
    fetch_deadline: float
    merge_timeout: float
    events_append: str


def load_settings() -> Settings:
    reader_dir = next((d for d in (REPO_ROOT / "tools" / "deployment",)
                       if (d / "deployment.py").is_file()), None)
    if reader_dir is None:
        raise RuntimeError("brak czytnika konfiguracji wdrożenia (tools/deployment/)")
    if str(reader_dir) not in sys.path:
        sys.path.insert(0, str(reader_dir))
    import deployment  # noqa: PLC0415 — located at run time, see above

    def get(key: str, var: str, default: str | None = None) -> str:
        extra = {} if default is None else {"default": default}
        return deployment.resolve(TOOL_DIR, key, var, **extra)

    return Settings(
        remote=get("remote", "CLOUD_SESSION_REMOTE"),
        # The main branch has one home for every tool (`main_branch` beside the deployment
        # reader); CLOUD_SESSION_BRANCH overrides it for the cloud session alone.
        branch=get("branch", "CLOUD_SESSION_BRANCH", deployment.main_branch()),
        fetch_attempts=max(1, int(get("fetch_attempts", "CLOUD_SESSION_FETCH_ATTEMPTS"))),
        fetch_timeout=float(get("fetch_timeout_seconds", "CLOUD_SESSION_FETCH_TIMEOUT")),
        fetch_pause=float(get("fetch_pause_seconds", "CLOUD_SESSION_FETCH_PAUSE")),
        fetch_deadline=float(get("fetch_deadline_seconds", "CLOUD_SESSION_FETCH_DEADLINE")),
        merge_timeout=float(get("merge_timeout_seconds", "CLOUD_SESSION_MERGE_TIMEOUT")),
        events_append=get("events_append", "CLOUD_SESSION_EVENTS_APPEND"),
    )


# --- git ----------------------------------------------------------------------------------

@dataclass
class Run:
    code: int
    out: str
    err: str
    timed_out: bool = False


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in GIT_REPO_VARS}
    env.update(LC_ALL="C", LANGUAGE="C", GIT_TERMINAL_PROMPT="0")
    return env


def git(root: Path, *args: str, timeout: float | None = None) -> Run:
    """Run git; on a timeout end it with SIGTERM first, so that it removes its own lock
    files (a killed git leaves `index.lock` behind and every next command fails)."""
    proc = subprocess.Popen(["git", "-C", str(root), *args], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=_env(),
                            text=True, encoding="utf-8", errors="replace", **NO_WINDOW)
    try:
        out, err = proc.communicate(timeout=timeout)
        # rstrip only: the first line of `status --porcelain` starts with a meaningful space
        return Run(proc.returncode, out.rstrip(), err.strip())
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            proc.kill()
        else:
            proc.send_signal(signal.SIGTERM)
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        return Run(proc.returncode if proc.returncode is not None else -1,
                   (out or "").rstrip(), (err or "").strip(), timed_out=True)


def _last_line(text: str, limit: int = 160) -> str:
    """The line of git's stderr that says what went wrong: its first `fatal:` or `error:`
    line, else the last line that is not a hint (LC_ALL=C keeps the prefixes in English)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("hint:")]
    line = next((ln for ln in lines if ln.startswith(("fatal:", "error:"))), lines[-1] if lines else "")
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _listing(paths: list[str]) -> str:
    shown = ", ".join(f"`{p}`" for p in paths[:LIST_MAX])
    rest = len(paths) - LIST_MAX
    return shown + (f" i {rest} innych" if rest > 0 else "")


def _plural(n: int, one: str, few: str, many: str) -> str:
    """Polish noun form for a count: 1 commit, 2 commity, 5 commitów, 22 commity."""
    if n == 1:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


def _commits(n: int) -> str:
    return _plural(n, "commit", "commity", "commitów")


def _count(root: Path, spec: str, *extra: str) -> int:
    r = git(root, "rev-list", "--count", *extra, spec)
    return int(r.out) if r.code == 0 and r.out.isdigit() else 0


def _git_dir(root: Path, flag: str) -> Path | None:
    r = git(root, "rev-parse", "--path-format=absolute", flag)
    return Path(r.out) if r.code == 0 and r.out else None


# --- start --------------------------------------------------------------------------------

@dataclass
class Outcome:
    result: str      # ok | scalone | pominiety | konflikt | blad
    line: str
    before: str = ""
    after: str = ""


def _fetch(root: Path, cfg: Settings) -> tuple[bool, str]:
    refspec = f"+refs/heads/{cfg.branch}:refs/remotes/{cfg.remote}/{cfg.branch}"
    started = time.monotonic()
    reason = ""
    tries = 0
    for attempt in range(cfg.fetch_attempts):
        left = cfg.fetch_deadline - (time.monotonic() - started)
        if left <= 0:
            break
        tries += 1
        r = git(root, "-c", "gc.auto=0", "-c", "maintenance.auto=false", "fetch", "--quiet",
                "--no-tags", cfg.remote, refspec, timeout=min(cfg.fetch_timeout, left))
        if r.code == 0 and not r.timed_out:
            return True, ""
        reason = (f"przekroczony czas {min(cfg.fetch_timeout, left):.0f} s" if r.timed_out
                  else _last_line(r.err) or f"git zakończył się kodem {r.code}")
        if attempt + 1 < cfg.fetch_attempts:
            left = cfg.fetch_deadline - (time.monotonic() - started)
            if left <= 0:
                break
            time.sleep(min(cfg.fetch_pause * (2 ** attempt), left))
    took = time.monotonic() - started
    return False, f"{_plural(tries, 'próba', 'próby', 'prób')} w {took:.0f} s, ostatnia: {reason}"


def _merge(root: Path, cfg: Settings, upstream: str, message: list[str]) -> Run:
    args = ["-c", "gc.auto=0", "-c", "maintenance.auto=false", "merge", "--ff", "--no-edit"]
    for paragraph in message:
        args += ["-m", paragraph]
    r = Run(1, "", "")
    for _ in range(3):  # other start hooks run git at the same moment and hold index.lock
        r = git(root, *args, upstream, timeout=cfg.merge_timeout)
        if r.timed_out or "index.lock" not in r.err:
            return r
        time.sleep(1)
    return r


def start(root: Path, cfg: Settings, session_id: str | None = None) -> Outcome:
    up_name = f"{cfg.remote}/{cfg.branch}"
    top = git(root, "rev-parse", "--show-toplevel")
    if top.code != 0:
        return Outcome("pominiety", f"{TAG}: `{root}` nie jest repozytorium gita — nie scalam {up_name}.")
    root = Path(top.out)
    head = git(root, "rev-parse", "HEAD").out
    branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    if branch.code != 0:
        return Outcome("pominiety", f"{TAG}: HEAD jest odłączony — nie scalam {up_name}; "
                       "zrób to sam przed pracą, jeśli pracujesz na gałęzi.", head)
    name = branch.out
    git_dir = _git_dir(root, "--git-dir")
    busy = [op for op in OPERATIONS if git_dir and (git_dir / op).exists()]
    if busy:
        return Outcome("pominiety", f"{TAG}: w katalogu trwa operacja gita ({', '.join(busy)}) — "
                       f"nie scalam {up_name}; dokończ ją albo przerwij, potem scal.", head)

    ok, why = _fetch(root, cfg)
    if not ok:
        return Outcome("blad", f"{TAG}: nie pobrałem {up_name} ({why}) — gałąź `{name}` może być "
                       f"nieaktualna. Ponów pobranie i scalenie, gdy sieć wróci (reguła "
                       "`sesja-w-chmurze-pobiera-master-na-starcie-i-po-wznowieniu`).", head)

    upstream = f"refs/remotes/{cfg.remote}/{cfg.branch}"
    behind = _count(root, f"HEAD..{upstream}")
    if behind == 0:
        return Outcome("ok", f"{TAG}: gałąź `{name}` ma już wszystko z {up_name} (pobrane przy starcie).",
                       head, head)

    status = git(root, "status", "--porcelain=v1", "--untracked-files=no", "--ignore-submodules=dirty")
    entries = [(ln[0], ln[3:]) for ln in status.out.splitlines() if ln.strip()]
    changed = [path for _, path in entries]
    # The session's own files — its register entry, its events stream — carry the session id in their
    # path and are rewritten by the other start hooks at every resume; counted, they would block every
    # resume after the session's first commit. The same rule as the activity guard
    # of the mechanical synchronisation. Git still refuses a merge that would overwrite one of them.
    own_staged: list[str] = []
    if session_id:
        changed = [path for path in changed if session_id not in path]
        own_staged = [path for index_state, path in entries if session_id in path and index_state not in " ?"]
    if changed:
        return Outcome("pominiety", f"{TAG}: {up_name} ma {_commits(behind)} spoza gałęzi `{name}`, "
                       f"ale nie scalam — zmienione pliki śledzone ({len(changed)}): "
                       f"{_listing(changed)}. Zacommituj je, potem `git merge {up_name}` "
                       "(reguła `sesja-w-chmurze-pobiera-master-na-starcie-i-po-wznowieniu`).", head)

    fast_forward = _count(root, f"{upstream}..HEAD") == 0
    if not fast_forward and git(root, "var", "GIT_COMMITTER_IDENT").code != 0:
        return Outcome("blad", f"{TAG}: nie scalam {up_name} do gałęzi `{name}` — scalenie wymaga "
                       "commita, a git nie zna tożsamości jego autora (`user.name`, `user.email`).", head)

    # A commit with paths leaves the register entry, which the commit hook staged, in the index, and
    # git refuses a true merge while the index differs from HEAD, even for a file the merge does not
    # touch. Unstaging keeps the content on disk; the next commit hook
    # stages the entry again.
    unstaged = ""
    if own_staged and git(root, "reset", "-q", "--", *own_staged).code == 0:
        unstaged = f"; z indeksu zdjęty plik tej sesji ({_listing(own_staged)}), treść na dysku bez zmian"
    message = [f"Merge remote-tracking branch '{up_name}' into {name}",
               "Scalone hakiem startu sesji w chmurze (tools/cloud-session/master.py start)."]
    r = _merge(root, cfg, upstream, message)
    in_merge = bool(git_dir and (git_dir / "MERGE_HEAD").exists())
    if r.code == 0 and not r.timed_out and not in_merge:
        after = git(root, "rev-parse", "HEAD").out
        how = "przesunięcie wskaźnika" if fast_forward else f"commit scalenia {after[:9]}"
        return Outcome("scalone", f"{TAG}: scaliłem {up_name} do gałęzi `{name}` — {_commits(behind)} "
                       f"z originu ({head[:9]}..{after[:9]}, {how}){unstaged}; gałąź nie jest jeszcze "
                       "wypchnięta.", head, after)

    conflicted = git(root, "diff", "--name-only", "--diff-filter=U").out.splitlines() if in_merge else []
    if in_merge:
        git(root, "merge", "--abort")
    if conflicted:
        return Outcome("konflikt", f"{TAG}: scalenie {up_name} ({_commits(behind)}) do gałęzi `{name}` "
                       f"koliduje w {_plural(len(conflicted), 'pliku', 'plikach', 'plikach')}: {_listing(conflicted)} — przerwałem je, "
                       "gałąź stoi tam, gdzie stała. Zanim zaczniesz pracę: `git merge "
                       f"{up_name}`, pliki generowane przelicz ich generatorem, konflikt w treści pokaż "
                       "operatorowi (reguła `sesja-w-chmurze-pobiera-master-na-starcie-i-po-wznowieniu`).",
                       head)
    if r.timed_out:
        return Outcome("blad", f"{TAG}: scalenie {up_name} do gałęzi `{name}` przekroczyło "
                       f"{cfg.merge_timeout:.0f} s — przerwałem je, gałąź stoi tam, gdzie stała.", head)
    if not in_merge and ("would be overwritten" in r.err or "untracked working tree" in r.err):
        # git lists the files indented: a tab from the working-tree check, two spaces from the
        # index check of the ort strategy (git 2.43)
        files = [ln.strip() for ln in r.err.splitlines() if ln.startswith(("\t", "  ")) and ln.strip()]
        return Outcome("konflikt", f"{TAG}: git odmówił scalenia {up_name} do gałęzi `{name}` — "
                       f"nadpisałby pliki nieśledzone albo zmienione: {_listing(files) or _last_line(r.err)}. "
                       "Przenieś je i scal sam przed pracą.", head)
    return Outcome("blad", f"{TAG}: scalenie {up_name} do gałęzi `{name}` nie powiodło się "
                   f"({_last_line(r.err) or f'kod {r.code}'}) — gałąź stoi tam, gdzie stała.", head)


def record(root: Path, cfg: Settings, outcome: Outcome, stream: str | None) -> str:
    """Leave a failed start in the events ledger — in the cloud the container dies with the
    session, so the repository is the only place a trace outlives it. Returns a note for the
    agent when the trace could not be written, else ''."""
    script = root / cfg.events_append
    if not script.is_file():
        return f"Śladu w dzienniku zdarzeń nie zapisałem: brak `{cfg.events_append}`."
    what = outcome.line.split(": ", 1)[-1]
    entry = {
        "typ": "przebieg_synchronizacji",
        "encja": ".",
        "system": f"git/{cfg.remote}"[:120],
        "wynik": "blad",
        "co": ("start sesji w chmurze: " + what)[:300],
    }
    if outcome.before:
        entry["przed"] = outcome.before[:12]
    cmd = [sys.executable, str(script), "--root", str(root)]
    if stream:
        cmd += ["--stream", stream]
    try:
        r = subprocess.run(cmd, input=json.dumps(entry, ensure_ascii=False), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=15, env=_env(),
                           cwd=str(root), **NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Śladu w dzienniku zdarzeń nie zapisałem: {exc}."
    if r.returncode != 0:
        return f"Śladu w dzienniku zdarzeń nie zapisałem: {_last_line(r.stderr) or f'kod {r.returncode}'}."
    return ""


# --- stop ---------------------------------------------------------------------------------

def reminder(root: Path, cfg: Settings) -> str:
    """The reason to hand back to the agent, or '' when there is nothing to remind of."""
    branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    upstream = f"refs/remotes/{cfg.remote}/{cfg.branch}"
    if branch.code != 0 or git(root, "rev-parse", "--verify", "--quiet", upstream).code != 0:
        return ""
    ahead = _count(root, f"{upstream}..HEAD", "--no-merges")
    if ahead == 0:
        return ""
    head = git(root, "rev-parse", "HEAD").out
    common = _git_dir(root, "--git-common-dir")
    marker = common / "cloud-session" / "reminded" if common else None
    if marker and marker.is_file() and marker.read_text(encoding="utf-8").strip() == head:
        return ""
    if marker:
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(head + "\n", encoding="utf-8")
        except OSError:
            pass  # without the marker the reminder may come again next turn; it never loops
    name, up_name = branch.out, f"{cfg.remote}/{cfg.branch}"
    # The push of the main branch uses `git push <remote> <branch>`, not `HEAD:<branch>`, and the
    # local main branch is set to the result first, `git branch -f`: in the cloud it comes from an old snapshot of a shallow clone,
    # so git would not see it as an ancestor of the result and a plain move forward would fail.
    return (f"{TAG}: gałąź `{name}` ma {_commits(ahead)} spoza {up_name} (według "
            "ostatniego pobrania). Reguła `sesja-w-chmurze-scala-z-master-na-koniec`: zanim oddasz "
            f"turę, `git fetch {cfg.remote} {cfg.branch}`, `git merge {up_name}`, "
            f"`git push -u {cfg.remote} {name}`, `git branch -f {cfg.branch} HEAD` (przesuwa tylko "
            "lokalną nazwę gałęzi, to nie push z `--force`) "
            f"i `git push {cfg.remote} {cfg.branch}`. Gdy "
            "commity mają zostać na gałęzi — praca niedokończona, akt czeka na zgodę osoby, linter "
            "zgłasza błąd, konflikt w treści — powiedz to operatorowi. Przypomnienie pada raz na "
            "stan gałęzi.")


# --- entry --------------------------------------------------------------------------------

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
    ap.add_argument("command", choices=["start", "stop"])
    ap.add_argument("--root", default=".", help="repository of the session (default: cwd)")
    args = ap.parse_args(argv)
    if not in_cloud():
        return 0
    data = read_hook_input()
    root = Path(args.root).resolve()
    try:
        cfg = load_settings()
    except Exception as exc:  # noqa: BLE001 — a hook never fails the session
        if args.command == "start":
            print(f"{TAG}: nie scalam — konfiguracja wdrożenia (tools/cloud-session/deployment.yaml, "
                  f"gałąź główna z tools/deployment/deployment.yaml): {exc}")
        return 0
    if args.command == "stop":
        if data.get("stop_hook_active"):
            return 0
        reason = reminder(root, cfg)
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
        return 0
    if data.get("source") == "compact":
        return 0
    session_id = data.get("session_id") or os.environ.get("CLAUDE_CODE_SESSION_ID")
    outcome = start(root, cfg, session_id)
    line = outcome.line
    if outcome.result == "blad":
        note = record(root, cfg, outcome, session_id)
        line += (" " + note) if note else " Ślad zapisany w dzienniku zdarzeń."
    # The harness does not add a start hook's output again when it equals an earlier one (on
    # resumes, in the cloud and on a station), so the line carries the time of its run.
    print(f"{line} [{time.strftime('%H:%M', time.gmtime())} UTC]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
