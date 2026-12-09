"""Where a session's transcript is, which transcripts belong to this repository, and which
earlier session a fork was split from.

Claude Code keeps transcripts outside the repository, in `<config>/projects/<dir>/<id>.jsonl`,
one directory per checkout: `<dir>` is the checkout's absolute path with every character
other than a letter, digit or hyphen replaced by a hyphen. A worktree under
`.claude/worktrees/<name>` is therefore a directory of its own. The absolute path contains
the station's user name, so it is used to find files and never written into the repository
(design, decision 3).

Which checkout handles which transcript: every checkout its own directory; the main
checkout also the directories of worktrees that no longer exist. A transcript of a live
worktree belongs to that worktree.

Several config folders: a station may run Claude Code with more than one — a second account's
`~/.claude-team`, started with CLAUDE_CONFIG_DIR. Every function
here that looks for transcripts reads the `projects/` of each one (`projects_dirs`), so a run
sees the sessions of every account whichever account started it — the scheduler starts its runs
with no CLAUDE_CONFIG_DIR at all. Which folders count is `config_dirs`, this rule's one home; the
same checkout has a
directory of the same name in each, so a directory's name, not its path, says whose it is.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Iterable, Mapping

CONFIG_ENV = "CLAUDE_CONFIG_DIR"
DEFAULT_CONFIG = ".claude"   # Claude Code's folder in the home folder when CLAUDE_CONFIG_DIR is unset
# The names in the home folder a config folder of this station has: the default one, and every other
# account's, started with CLAUDE_CONFIG_DIR pointing at a sibling (`~/.claude-team`).
CONFIG_DIR_PATTERNS = (".claude", ".claude-*")
PROJECTS = "projects"


def _env_get(env: Mapping[str, str], name: str) -> str | None:
    """Windows variable names ignore case, and Python presents them upper-cased — a plain lookup in a
    dict copied from the environment by the documented spelling may find nothing."""
    if env.get(name):
        return env[name]
    folded = name.casefold()
    return next((v for k, v in env.items() if k.casefold() == folded and v), None)


def _real(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.path.realpath(path)))


def config_dir() -> Path:
    """The config folder this process runs with: CLAUDE_CONFIG_DIR, else `~/.claude`."""
    env = os.environ.get(CONFIG_ENV)
    return Path(env) if env else Path.home() / DEFAULT_CONFIG


def projects_dir() -> Path:
    """The transcripts folder of the config folder this process runs with — the one its own
    session writes to. To look for other sessions use `projects_dirs`."""
    return config_dir() / PROJECTS


def config_dirs(patterns: Iterable[str] | None = None, env: Mapping[str, str] | None = None,
                home: Path | None = None, *, with_projects: bool = True) -> list[Path]:
    """Every Claude Code config folder of the station: the home folder's entries matching the patterns
    (`CONFIG_DIR_PATTERNS` by default), in the patterns' order, then CLAUDE_CONFIG_DIR of `env` (the
    process's environment by default). With `with_projects` only a folder holding `projects/` counts — a
    folder named like one that Claude Code never wrote transcripts into is not a config folder (the
    desktop app's own `~/.claude-desktop-team`). Two names of one folder (a link) count once."""
    home = home or Path.home()
    env = os.environ if env is None else env
    found: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        if not path.is_dir() or (with_projects and not (path / PROJECTS).is_dir()):
            return
        key = _real(path)
        if key not in seen:
            seen.add(key)
            found.append(path)

    for pattern in (CONFIG_DIR_PATTERNS if patterns is None else patterns):
        for path in sorted(home.glob(pattern), key=lambda p: p.name.casefold()):
            add(path)
    explicit = _env_get(env, CONFIG_ENV)
    if explicit:
        add(Path(explicit).expanduser())
    return found


def is_station_config(path: Path, home: Path | None = None) -> bool:
    """True when `path` is one of the home folder's config folders (`CONFIG_DIR_PATTERNS`) — whether or
    not Claude Code has written a transcript into it yet."""
    home = home or Path.home()
    if _real(path.parent) != _real(home):
        return False
    return any(fnmatch.fnmatch(path.name.casefold(), p.casefold()) for p in CONFIG_DIR_PATTERNS)


def projects_dirs() -> list[Path]:
    """Every transcripts folder this process looks for sessions in: the `projects/` of every config
    folder of the station (`config_dirs`), so the sessions of every account are seen whichever
    account — or no account, a scheduled run — started this one.

    A CLAUDE_CONFIG_DIR that is not one of the home folder's config folders is a world of its own and
    is read alone: a test's throwaway folder, or a harness probe started with one to stay a stranger
    to the station. Read together with the station's folders, it would mix the station's real
    sessions into the test's or the probe's. With no folder found, the own one — the callers ask
    whether it exists."""
    own = config_dir()
    if os.environ.get(CONFIG_ENV) and not is_station_config(own):
        return [own / PROJECTS]
    dirs = [d / PROJECTS for d in config_dirs()]
    return dirs or [own / PROJECTS]


def checkout_dirs(path: str | Path) -> list[Path]:
    """The transcript directories of the checkout at `path` that exist — one per config folder its
    sessions ran under."""
    name = munge(path)
    return [base / name for base in projects_dirs() if (base / name).is_dir()]


def munge(path: str | Path) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "-", os.path.abspath(str(path)))


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console window on Windows


def _git(root: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                       creationflags=NO_WINDOW)
    return r.stdout.strip() if r.returncode == 0 else ""


def main_root(root: Path) -> Path:
    common = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common).parent if common else Path(root)


def live_worktrees(root: Path) -> list[Path]:
    """The checkouts git lists for this repository, main included — minus a worktree whose
    directory is gone. Git keeps listing one deleted by hand (as `prunable`) until
    `git worktree prune`; counted as live, its sessions would belong to no checkout at all."""
    out = []
    for line in _git(root, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):])
            if path.is_dir():
                out.append(path)
    return out


def repo_dirs(root: Path) -> list[Path]:
    """Every transcript directory of this repository on this station: the main checkout and
    all worktrees, live or gone — plus a live worktree placed outside `.claude/worktrees/`,
    which only git's list can name. One of each per config folder (`projects_dirs`)."""
    bases = [b for b in projects_dirs() if b.is_dir()]
    if not bases:
        return []
    main = munge(main_root(root))
    listed = {munge(w) for w in live_worktrees(root)}
    return sorted(d for base in bases for d in base.iterdir()
                  if d.is_dir() and (d.name == main or d.name.startswith(main + "--claude-worktrees-")
                                     or d.name in listed))


def owned_dirs(root: Path) -> list[Path]:
    """The directories whose transcripts this checkout registers (see module docstring)."""
    own = munge(root)
    main = munge(main_root(root))
    out = checkout_dirs(root)
    if own == main:
        live = {munge(w) for w in live_worktrees(root)}
        out += [d for d in repo_dirs(root) if d.name != main and d.name not in live]
    return out


def foreign_dirs(root: Path) -> set[str]:
    """Names of the transcript directories that belong to another checkout of this repository
    — every repository directory this checkout does not own. A session whose transcript is in
    one of them is that checkout's to recompute: derived from here, every file path outside
    this root drops out and the entry comes back with an empty file list."""
    return {d.name for d in repo_dirs(root)} - {d.name for d in owned_dirs(root)}


def belongs_elsewhere(root: Path, sid: str, foreign: set[str] | None = None,
                      owned: set[str] | None = None) -> bool:
    """True when the session's transcript lies in another checkout's directory and in none of
    this checkout's own — judged over every copy, not the first one a search turns up. A
    caller asking about many sessions passes `foreign` and `owned` (directory names) once:
    each costs a few git calls."""
    dirs = {p.parent.name for base in projects_dirs() if base.is_dir() for p in base.glob(f"*/{sid}.jsonl")}
    if not dirs:
        return False
    foreign = foreign_dirs(root) if foreign is None else foreign
    owned = {d.name for d in owned_dirs(root)} if owned is None else owned
    return bool(dirs & foreign) and not dirs & owned


def session_checkout(root: Path, transcript: str | None = None, cwd: str | None = None) -> Path:
    """The checkout a running session's hooks work on: the live checkout of this repository
    whose transcript directory holds the session's transcript; without a match, the one its
    working directory lies in; `root` when neither names one — a gone worktree's session passes
    to the checkout the hook was called from.

    The hook's own root is not enough: the desktop app runs a worktree session's hooks with
    CLAUDE_PROJECT_DIR set to the main checkout, so the main checkout's script gets the main
    root, and an entry written there is the second copy the module docstring warns about."""
    name = Path(transcript).parent.name if transcript else None
    if name == munge(root) or not (name or cwd):
        return root  # the common case costs no git call: the start hook has a budget of a second
    live = live_worktrees(root)
    if name:
        for w in live:
            if munge(w) == name:
                return w
    if cwd:
        top = _git(Path(cwd), "rev-parse", "--show-toplevel")
        key = os.path.normcase(os.path.abspath(top)) if top else None
        for w in live:
            if os.path.normcase(os.path.abspath(w)) == key:
                return w
    return root




def live_worktree_dirs(root: Path) -> list[Path]:
    """Transcript directories of live worktrees other than this checkout."""
    own = munge(root)
    live = {munge(w) for w in live_worktrees(root)} - {own}
    return [d for d in repo_dirs(root) if d.name in live]


def transcripts_in(dirs: list[Path]) -> list[Path]:
    out = []
    for d in dirs:
        out += sorted(d.glob("*.jsonl"))
    return out


def find(sid: str, hint: str | None = None) -> Path | None:
    """The transcript of a session: the hook's `transcript_path` when it exists, otherwise
    `<config>/projects/*/<id>.jsonl` of every config folder (which covers worktrees)."""
    if hint and os.path.isfile(hint):
        return Path(hint)
    for base in projects_dirs():
        if base.is_dir():
            hits = sorted(base.glob(f"*/{sid}.jsonl"))
            if hits:
                return hits[0]
    return None


def birth(path: Path) -> float:
    """When the file was created. A fork's file is created after its parent's; this is the
    one fact that tells which of two transcripts sharing a history came first.
    Windows: st_ctime is the creation time. macOS: st_birthtime. Elsewhere only the
    modification time is known — a limit named in the README."""
    st = os.stat(path)
    b = getattr(st, "st_birthtime", None)
    if b:
        return b
    return st.st_ctime if os.name == "nt" else st.st_mtime


def _uuid_list(path: Path) -> list[str]:
    out = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            u = o.get("uuid")
            if isinstance(u, str):
                out.append(u)
    return out


class ForkIndex:
    """Answers "which earlier session was this one split from".

    A fork copies its parent's messages into a new transcript under a new session id; the
    copies keep only their message `uuid`. So the parent is found by history, never by a
    field (there is none): among transcripts created before this one that contain this
    one's first message, the one sharing the longest leading run of messages — on a tie the
    oldest, which is where the shared run was written first. An explicit `continued-in`
    record naming this session wins over the search.

    `full=True` reads every transcript once and answers from memory (seeding hundreds of
    entries); otherwise each question scans the files' bytes for one uuid, which is cheap
    for a single session and needs no parsing of files that do not match."""

    def __init__(self, dirs: list[Path], full: bool = False):
        self.files = {p.stem: p for p in transcripts_in(dirs)}
        self.full = full
        self._uuids: dict[str, list[str]] = {}
        self._index: dict[str, set[str]] | None = None
        self._continued: dict[str, str] | None = None

    def uuids(self, sid: str) -> list[str]:
        if sid not in self._uuids and sid in self.files:
            self._uuids[sid] = _uuid_list(self.files[sid])
        return self._uuids.get(sid, [])

    def _build(self) -> None:
        self._index, self._continued = {}, {}
        for sid, path in self.files.items():
            with open(path, encoding="utf-8", errors="replace") as fh:
                lst = []
                for line in fh:
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    u = o.get("uuid")
                    if isinstance(u, str):
                        lst.append(u)
                        self._index.setdefault(u, set()).add(sid)
                    if o.get("type") == "continued-in" and isinstance(o.get("continuedInSessionId"), str):
                        self._continued.setdefault(o["continuedInSessionId"], sid)
            self._uuids[sid] = lst

    def _scan(self, sid: str, needle: str) -> tuple[list[str], str | None]:
        """(sessions whose file contains the uuid, a session naming `sid` in continued-in)."""
        u, s = needle.encode(), sid.encode()
        hits, explicit = [], None
        for other, path in self.files.items():
            if other == sid:
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if u in data:
                hits.append(other)
            if explicit is None and s in data and b"continued-in" in data:
                for line in data.splitlines():
                    if b"continued-in" in line and s in line:
                        try:
                            o = json.loads(line)
                        except ValueError:
                            continue
                        if o.get("continuedInSessionId") == sid:
                            explicit = other
                            break
        return hits, explicit

    def parent_of(self, sid: str, path: Path) -> str | None:
        own = _uuid_list(path)
        self._uuids[sid] = own
        if not own:
            return None
        if self.full:
            if self._index is None:
                self._build()
            explicit = self._continued.get(sid)
            hits = [x for x in self._index.get(own[0], set()) if x != sid]
        else:
            hits, explicit = self._scan(sid, own[0])
        if explicit and explicit != sid:
            return explicit
        born = birth(path)
        best, best_len, best_born = None, 0, None
        for other in hits:
            other_path = self.files.get(other)
            if other_path is None:
                continue
            ob = birth(other_path)
            if ob >= born:
                continue
            theirs = set(self.uuids(other))
            n = 0
            for u in own:
                if u not in theirs:
                    break
                n += 1
            if n > best_len or (n == best_len and n > 0 and ob < best_born):
                best, best_len, best_born = other, n, ob
        return best
