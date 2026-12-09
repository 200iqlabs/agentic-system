#!/usr/bin/env python3
"""Onboarding driven by gaps: what is already in place, what is missing, what each gap blocks, and the
step that fixes it — computed from probes on every call, never from a table kept in a file.

    onboarding.py gaps            the probes' gaps, grouped by step                  0 none · 1 gaps
    onboarding.py status          every check's status for the person, with totals   0
    onboarding.py next            the one check to do next                           0 one · 1 nothing left
    onboarding.py report          skills that may switch on, blocked, background     0 nothing blocked · 1 blocked
    onboarding.py require SKILL   may this skill start                               0 may · 1 may not
    onboarding.py hook            a harness hook: refuse a blocked skill (stdin JSON) 0 always
    onboarding.py session         a harness hook: the gaps at session start and the  0 always
                                  setup reminder at a prompt (stdin JSON)
    onboarding.py skip-session    the person skips setup for this session            0 written · 1 ledger failed
    onboarding.py check-config    the shape of the configuration and the check files 0 fine · 1 errors
    onboarding.py measure         questions and minutes of an onboarding, counted    0 a window · 1 none
                                  from session transcripts (--transcript / --repo)

Every command but `hook`, `session` and `measure` exits 2 when the configuration or a check file cannot be used;
`measure` reads neither and exits 2 on bad arguments or an unreadable transcript. Common options:
--root, --config, --person, --scope (repeatable), --full (slow probes too), --all-departments,
--extra-checks FILE (repeatable), --json; `gaps`, `status`, `next`, `report` and `require` also take
--department DEPARTMENT — one box's checks only.

The checks come in layers: the foundation's file beside this script, the company's
`<company>/onboarding/*.yaml` (the company folder from the task contract's `company`), and each
department's `<department>/onboarding/*.yaml` (departments from the entity layout module), plus any
`--extra-checks`. The person's state file (`<state_dir>/<person>/<run>.yaml`, written by the onboarding
skill through the state organ) adds what no probe can see — skipped, declined, "don't know", deferred,
and the current step. This tool only reads it. README.md beside this file has the whole contract.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import registry as R  # noqa: E402


class _OnFirstUse:
    """A module imported on its first attribute. `probes` (a thread pool, glob, ast) is a fifth of the
    refusal hook's time, and the hook for a skill no check names never runs a probe."""

    def __init__(self, name: str):
        self.__dict__["_name"] = name

    def __getattr__(self, attr: str):
        import importlib
        return getattr(importlib.import_module(self.__dict__["_name"]), attr)


P = _OnFirstUse("probes")

EXIT_OK, EXIT_FOUND, EXIT_CONFIG = 0, 1, 2

DONE, WAITING, IN_PROGRESS = "done", "waiting", "in_progress"
MARKS = R.MARKS
STATUSES = (DONE, WAITING, IN_PROGRESS, *MARKS)
SCOPE_ORDER = ("station", "person", "organization")
SLASH = re.compile(r"\s*/([a-z0-9][a-z0-9_-]*)(?:\s|$)")


def unblocks(status: str, check: R.Check | None = None) -> bool:
    """Whether a check in this status lets the skills it blocks start. Only `done` does: skipped, declined,
    "don't know" and deferred keep the skill refused, because a skill without its data refuses to start
   . The one exception is the check's own: a mark its entry lists under `unblocked_by`."""
    return status == DONE or (check is not None and status in check.unblocked_by)


# --- the session: everything one call reads ---------------------------------------------------------------


@dataclass
class Session:
    config: R.Config
    layout: R.Layout
    loaded: R.Loaded
    skills: dict[str, str]
    person: str | None
    person_source: str | None
    entry: dict | None
    entry_error: str | None
    station: str | None = None
    station_source: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def root(self) -> Path:
        return self.config.root

    @property
    def departments_of_person(self) -> list[str] | None:
        value = (self.entry or {}).get("departments")
        return [str(v) for v in value] if isinstance(value, list) else None


def open_session(args, strict: bool = True, with_skills: bool = True) -> Session:
    """Read the configuration, the layers, the skills and the person. With `strict`, any error
    `check-config` would report stops the call (ConfigError). Without `with_skills` the repository's skills are
    not looked for (`session.skills` is empty) — the refusal hook reads them only for a `skill_links` probe."""
    root = Path(args.root).resolve() if args.root else R.find_root(Path.cwd())
    config = R.load_config(root, Path(args.config) if args.config else None)
    contract = R.load_contract(config)
    layout = R.load_layout(config, contract)
    extras = [Path(p).resolve() for p in (args.extra_checks or [])]
    loaded = R.load_checks(config, layout, extras)
    skills = R.discover_skills(config) if (with_skills or strict) else {}
    if strict:
        errors = R.validate(config, layout, loaded, skills)
        if errors:
            raise R.ConfigError(errors)
    elif loaded.errors:
        raise R.ConfigError(loaded.errors)
    if args.person:
        person, source = args.person, "--person"
    else:
        person, source = R.station_person(root, layout)
    entry, entry_error = R.people_entry(config, person)
    station, station_source = R.station_name(root, layout)
    return Session(config, layout, loaded, skills, person, source, entry, entry_error, station, station_source,
                   warnings=list(layout.warnings))


# --- the person's state file ------------------------------------------------------------------------------


@dataclass
class RunState:
    path: Path | None = None
    current: str | None = None
    marks: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _as_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def read_run(session: Session) -> RunState:
    """The person's onboarding run: the newest file of `<state_dir>/<person>/` by `updated`."""
    state = RunState()
    if not session.person:
        return state
    folder = session.config.at(session.config.state_dir) / session.person
    files = sorted(folder.glob("*.yaml")) if folder.is_dir() else []
    docs = []
    for path in files:
        try:
            doc = R.read_yaml(path)
        except Exception as exc:  # noqa: BLE001 — an unreadable run is reported, not fatal
            state.warnings.append(f"{R.rel(session.root, path)}: unreadable ({exc.__class__.__name__}) — ignored")
            continue
        if isinstance(doc, dict):
            docs.append((str(doc.get("updated") or ""), path, doc))
    if not docs:
        return state
    docs.sort(key=lambda d: (d[0], d[1].name))
    _, path, doc = docs[-1]
    if len(docs) > 1:
        state.warnings.append(f"{len(docs)} live onboarding runs for {session.person} — read the newest, "
                              f"{R.rel(session.root, path)}")
    body = doc.get("state") if isinstance(doc.get("state"), dict) else {}
    state.path = path
    state.current = str(body["current"]) if body.get("current") else None
    marks = body.get("marks") if isinstance(body.get("marks"), dict) else {}
    for check_id, mark in marks.items():
        if isinstance(mark, dict) and mark.get("mark") in MARKS:
            state.marks[str(check_id)] = mark
        else:
            state.warnings.append(f"{R.rel(session.root, path)}: mark for `{check_id}` is not one of {list(MARKS)} "
                                  "— ignored")
    return state


def mark_holds_here(check: R.Check, mark: dict, station: str | None) -> str | None:
    """Why a mark does not hold on this station, or None when it does. The state file travels with git to
    the person's other station, and a new machine has to go through its own gaps: a mark on a `station`
    check holds only on the station named in its `station` field. Marks on `person` and `organization`
    checks hold everywhere."""
    if check.scope != "station":
        return None
    if not station:
        return ("this station has no name (`station:` in CLAUDE.local.md or STATION_NAME) — marks on station "
                "checks are ignored")
    written = mark.get("station")
    if not written:
        return "the mark names no station — a mark on a station check holds only on the station that wrote it"
    if str(written) != station:
        return f"the mark was written on station `{written}`, this is `{station}`"
    return None


def status_of(check: R.Check, result: P.Result, run: RunState, today: date,
              station: str | None = None) -> tuple[str, dict | None, str | None]:
    """(status, the mark that set it, why a mark was ignored)."""
    if result.state == P.PRESENT:
        return DONE, None, None
    mark = run.marks.get(check.id)
    ignored = mark_holds_here(check, mark, station) if mark else None
    if mark and not ignored:
        kind = mark.get("mark")
        if kind in ("skipped", "declined", "dont_know"):
            return kind, mark, None
        until = _as_date(mark.get("until"))
        if kind == "deferred" and until and until > today:
            return kind, mark, None
    if run.current == check.id:
        return IN_PROGRESS, None, ignored
    return WAITING, None, ignored


# --- choosing and evaluating checks -----------------------------------------------------------------------


@dataclass
class Row:
    check: R.Check
    result: P.Result
    status: str
    mark: dict | None
    mark_ignored: str | None = None

    def as_json(self) -> dict:
        c = self.check
        mark = None
        if self.mark:
            mark = {k: str(v) for k, v in self.mark.items() if k in ("mark", "at", "reason", "until", "station")}
        return {"id": c.id, "layer": c.layer_label, "scope": c.scope, "step": c.step, "block": c.block,
                "state": self.result.state, "status": self.status, "reason": self.result.reason,
                "effect": c.effect, "fix": c.fix,
                "blocks": list(c.blocks), "informs": list(c.informs), "mark": mark,
                "mark_ignored": self.mark_ignored}


@dataclass
class Selection:
    checks: list[R.Check]
    hidden: list[R.Check]          # department checks of departments the person does not work in
    not_run: list[R.Check]         # slow checks without --full
    out_of_scope: list[R.Check]
    department: str | None = None  # --department: only this box's checks


# The conversation comes before the settings: the person first — who they are, their entry and
# departments — then the station's settings in one go, then the station's own checks (among them the station's
# choice of MCP servers, which needs the servers file the settings write and the person among the task owners),
# then everything else in the order of the files: the startup tasks, then the blocks.
PHASE = {"onboarding:people": 0, "setup": 1, "onboarding:station": 2}


def phase(step: str) -> int:
    return PHASE.get(step, len(PHASE))


def order_key(session: Session):
    """The foundation's and the company's checks first, a box's after them (the skill's Step 5); within them by
    phase — the person, the settings, the station, the blocks — then by scope — the station, the person,
    the organisation — then as the files list them. By scope alone a box's checks of the station came before the
    company's blocks, and the conversation jumped between topics (the clean station's trial, 23.10.2026); setup
    first asked a person about settings before anybody had asked who they are (the onboarding test, 24.10.2026)."""
    position = {id(c): i for i, c in enumerate(session.loaded.checks)}
    return lambda c: (bool(c.department), phase(c.step), SCOPE_ORDER.index(c.scope), position[id(c)])


def select(session: Session, args, checks: list[R.Check] | None = None, departments_filter: bool = True,
           full: bool | None = None) -> Selection:
    scopes = set(args.scope or SCOPE_ORDER)
    full = args.full if full is None else full
    mine = session.departments_of_person
    only = getattr(args, "department", None)     # one box: `/sa-onboarding <DEPARTMENT>`
    sel = Selection([], [], [], [], department=only)
    for check in checks if checks is not None else session.loaded.checks:
        if check.scope not in scopes or (only and check.department != only):
            sel.out_of_scope.append(check)
        elif departments_filter and not only and check.department and not args.all_departments \
                and check.department not in (mine or []):
            sel.hidden.append(check)
        elif check.slow and not full:
            sel.not_run.append(check)
        else:
            sel.checks.append(check)
    sel.checks.sort(key=order_key(session))
    return sel


def make_context(session: Session, timeout: float | None = None) -> P.Context:
    return P.Context(session.config, session.layout, session.person, session.entry, session.entry_error,
                     session.skills, timeout or session.config.timeout)


def evaluate(session: Session, checks: list[R.Check], timeout: float | None = None,
             today: date | None = None, ctx: P.Context | None = None,
             memory: "StationMemory | None" = None) -> tuple[list[Row], RunState]:
    """Every check's row. Pass `ctx` to read afterwards what the probes ran (the session hook asks whether
    anything ran out of time). With `memory` (the hooks only) a probe the station answered recently is not
    run again; the person's marks are read fresh every time, so a mark counts at once."""
    ctx = ctx or make_context(session, timeout)
    known = memory.recall(checks) if memory else {}
    P.prefetch([c for c in checks if memory_key(c) not in known], ctx)
    run = read_run(session)
    today = today or date.today()
    rows, fresh = [], {}
    for check in checks:
        result = known.get(memory_key(check))
        if result is None:
            result = fresh[memory_key(check)] = P.evaluate(check, ctx)
        status, mark, ignored = status_of(check, result, run, today, session.station)
        rows.append(Row(check, result, status, mark, ignored))
    if memory and fresh and not ctx.ran_out_of_time:
        memory.keep(fresh)
    return rows, run


# --- the station's memory of the probes' answers ------------------------------------------------------------
#
# The session hook ran every probe at every start — 4.98 s of processor and 10.9 s of the clock on one
# station on 6.12.2026, past its 10 s budget (17 starts cut off between 22.11 and 6.12), and the desktop app opens
# every conversation in a fresh worktree, so the per-checkout cache of the prompt reminder never helped a start.
# The hooks now share the probes' answers across every checkout of the station for `station_cache_minutes`,
# under a fingerprint of what the answers rest on: the configuration, the check files and the code of the
# probes, the registries they read and the files their checks name — by content, so every worktree of one commit
# shares them — and the station's own files no commit carries, by date and size. Anything else a probe looks at
# (a glob, a placement home, a command's world) is seen again when the time runs out. The commands `gaps`,
# `status`, `next`, `report` and `require` never read this memory: they are what a person runs to see now.

MEMORY_FILE = "onboarding-probe-results.json"
MEMORY_VERSION = 1
MEMORY_KEEP = 16          # fingerprints kept; the oldest go first
DIGEST_MAX_BYTES = 2_000_000


def memory_key(check: R.Check) -> str:
    return f"{check.layer_label}:{check.id}"


def _state_patch():
    """tools/state/patch.py, the one reader of the station's state folders."""
    import importlib.util

    key = "onboarding_state_patch"
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, HERE.parent / "state" / "patch.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return sys.modules[key]


def memory_path() -> Path:
    """One file for the whole station, beside every checkout's state folder; AGENT_STATE_DIR (the tests) moves it."""
    chosen = os.environ.get("AGENT_STATE_DIR")
    return Path(chosen) / MEMORY_FILE if chosen else Path(_state_patch().station_base()) / MEMORY_FILE


def main_checkout(root: Path) -> Path:
    """The main checkout of the repository `root` belongs to — a worktree's `.git` file points at it."""
    marker = root / ".git"
    try:
        if marker.is_file():
            text = marker.read_text(encoding="utf-8").strip()
            if text.startswith("gitdir:"):
                gitdir = (root / text.split(":", 1)[1].strip()).resolve()
                common = gitdir / "commondir"
                base = (gitdir / common.read_text(encoding="utf-8").strip()).resolve() if common.is_file() else gitdir
                return base.parent
    except OSError:
        pass
    return root


def _digest(path: Path) -> str:
    """A file by content, a folder by its names, a missing path as such."""
    import hashlib

    try:
        if path.is_dir():
            return "dir:" + hashlib.sha256("\0".join(sorted(os.listdir(path))).encode("utf-8", "replace")).hexdigest()
        st = path.stat()
        if st.st_size > DIGEST_MAX_BYTES:
            return f"big:{st.st_mtime_ns}:{st.st_size}"
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return "-"
    except OSError as exc:
        return f"err:{exc.__class__.__name__}"


def _stat(path: Path) -> str:
    try:
        st = path.stat()
    except FileNotFoundError:
        return "-"
    except OSError as exc:
        return f"err:{exc.__class__.__name__}"
    return f"{st.st_mtime_ns}:{st.st_size}"


def _label(path: Path, root: Path) -> str:
    for base, name in ((root, "root"), (HERE.parent.parent, "code")):
        try:
            return f"{name}:{Path(path).resolve().relative_to(base.resolve()).as_posix()}"
        except ValueError:
            continue
    return str(path)


def station_fingerprint(session: Session, args) -> str:
    """What the probes' answers rest on, in one digest (the section above)."""
    import hashlib

    root, main = session.root, main_checkout(session.root)
    home = Path.home()
    h = hashlib.sha256()

    def add(*parts) -> None:
        for part in parts:
            h.update(str(part).encode("utf-8", "replace"))
            h.update(b"\0")

    add(MEMORY_VERSION, main.resolve(), session.person, session.station, session.person_source,
        sorted(map(str, args.extra_checks or [])), getattr(args, "scope", None))
    by_content = {session.config.path, *session.loaded.files, HERE / "onboarding.py", HERE / "probes.py",
                  HERE / "registry.py", HERE / "batch.py", session.config.at(session.config.people_registry),
                  session.config.at(session.config.task_contract), root / ".claude" / "settings.json"}
    ctx = make_context(session)
    for check in session.loaded.checks:
        for key in ("path", "file"):
            value = check.probe.get(key)
            if isinstance(value, str):
                try:
                    by_content.add(session.config.at(P.expand(value, ctx.values(check))))
                except P.Unresolved:
                    continue
    for path in sorted(by_content, key=lambda p: _label(p, root)):
        add(_label(path, root), _digest(path))
    # Named by where they lie, never by the checkout's own path: every worktree names them alike.
    places = {"root": root, "main": main, "home": home}
    by_date = [("root", "CLAUDE.local.md"), ("main", "CLAUDE.local.md"), ("root", ".env"), ("main", ".env"),
               ("root", ".claude/settings.local.json"), ("main", ".claude/settings.local.json"),
               ("home", ".claude.json"), ("home", ".claude/settings.json"), ("home", ".claude/skills"),
               ("home", ".gitconfig"), ("main", ".git/config"), ("main", ".git/hooks")]
    for place, name in by_date:
        add(f"{place}:{name}", _stat(places[place] / name))
    return h.hexdigest()


@dataclass
class StationMemory:
    path: Path
    fingerprint: str
    minutes: float

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        entries = data.get("entries") if isinstance(data, dict) and data.get("version") == MEMORY_VERSION else None
        return entries if isinstance(entries, dict) else {}

    def recall(self, checks: list[R.Check]) -> dict:
        """memory key -> the probe's result, for the checks answered under this fingerprint within the time."""
        mine = self._read().get(self.fingerprint)
        if not isinstance(mine, dict):
            return {}
        now = time.time()
        out = {}
        for check in checks:
            item = mine.get(memory_key(check))
            if (isinstance(item, list) and len(item) == 3 and item[0] in P.STATES and isinstance(item[1], str)
                    and isinstance(item[2], (int, float)) and 0 <= now - item[2] < self.minutes * 60):
                out[memory_key(check)] = P.Result(item[0], item[1])
        return out

    def keep(self, results: dict) -> None:
        """Add answers under this fingerprint; answers past the time and the oldest fingerprints go. Two hooks
        writing at once may lose one's answers — the next hook runs those probes again, nothing worse."""
        now = time.time()
        try:
            entries = self._read()
            mine = dict(entries.get(self.fingerprint) or {})
            mine.update({key: [r.state, r.reason, now] for key, r in results.items()})
            entries[self.fingerprint] = mine
            limit = self.minutes * 60
            kept = {}
            for fp, items in entries.items():
                if not isinstance(items, dict):
                    continue
                live = {k: v for k, v in items.items()
                        if isinstance(v, list) and len(v) == 3 and isinstance(v[2], (int, float)) and now - v[2] < limit}
                if live:
                    kept[fp] = live
            newest = sorted(kept, key=lambda fp: max(v[2] for v in kept[fp].values()), reverse=True)[:MEMORY_KEEP]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"version": MEMORY_VERSION, "entries": {fp: kept[fp] for fp in newest}},
                                      ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


def station_memory(session: Session, args, minutes: float) -> StationMemory | None:
    """The hooks' memory, or None — switched off (`station_cache_minutes: 0`) or the fingerprint failed."""
    if minutes <= 0:
        return None
    try:
        return StationMemory(memory_path(), station_fingerprint(session, args), minutes)
    except Exception:  # noqa: BLE001 — without the memory the probes simply run
        return None


# --- output helpers ---------------------------------------------------------------------------------------


def header(session: Session, run: RunState | None = None) -> str:
    who = f"{session.person} ({session.person_source})" if session.person else "nobody — the station names no person"
    parts = [f"person: {who}", f"station: {session.station or 'unnamed'}"]
    if run is not None:
        parts.append(f"run: {R.rel(session.root, run.path)}" if run.path else "run: no state file")
    return " · ".join(parts)


def notes(session: Session, sel: Selection, run: RunState | None = None) -> list[str]:
    out = []
    if sel.not_run:
        out.append(f"not run (slow — pass --full): {', '.join(c.id for c in sel.not_run)}")
    if sel.hidden:
        names = sorted({c.department for c in sel.hidden})
        mine = session.departments_of_person
        why = "the person's departments are not set" if mine is None else f"the person works in {', '.join(mine) or 'none'}"
        out.append(f"hidden: {len(sel.hidden)} department check(s) of {', '.join(names)} — {why} "
                   "(--all-departments shows them)")
    out += [f"warning: {w}" for w in session.warnings + (run.warnings if run else [])]
    return out


def mark_text(row: Row) -> str:
    if not row.mark:
        return ""
    bits = [str(row.mark.get("at") or "")]
    if row.mark.get("until"):
        bits.append(f"until {row.mark['until']}")
    if row.mark.get("reason"):
        bits.append(str(row.mark["reason"]))
    return " — ".join(b for b in bits if b)


def state_text(row: Row) -> str:
    return f"{row.result.state}: {row.result.reason}" if row.result.reason else row.result.state


def where_text(check: R.Check) -> str:
    """Where a box's check belongs, said beside its id: the department and the block — the file it lies in —
    so a refusal sends the person to the box's run and its block. Other checks' steps already name it."""
    if check.step.startswith("box:") and check.block:
        return f" [box {check.step[4:]} · block {check.block}]"
    return ""


def base_json(command: str, session: Session, sel: Selection, rows: list[Row], run: RunState | None) -> dict:
    return {
        "command": command,
        "person": session.person,
        "person_source": session.person_source,
        "department": sel.department,
        "run_file": R.rel(session.root, run.path) if run and run.path else None,
        "checks": [r.as_json() for r in rows],
        "not_run": [c.id for c in sel.not_run],
        "hidden": [c.id for c in sel.hidden],
        "warnings": session.warnings + (run.warnings if run else []),
    }


def emit(args, data: dict, lines: list[str]) -> None:
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print("\n".join(lines))


def step_order(rows: list[Row]) -> list[str]:
    steps = [r.check.step for r in rows]
    seen = list(dict.fromkeys(steps))
    return sorted(seen, key=lambda s: (phase(s) if s in PHASE or s.startswith("onboarding:") else len(PHASE) + 1,
                                       seen.index(s)))


# --- commands ---------------------------------------------------------------------------------------------


def cmd_gaps(args, session: Session) -> int:
    sel = select(session, args)
    rows, run = evaluate(session, sel.checks)
    gaps = [r for r in rows if r.result.state != P.PRESENT]
    lines = [header(session)]
    for step in step_order(gaps):
        lines.append(step)
        for r in (g for g in gaps if g.check.step == step):
            lines.append(f"  {r.check.id}{where_text(r.check)} — {state_text(r)}")
            lines.append(f"      effect: {r.check.effect}")
            lines.append(f"      fix: {r.check.fix}")
            if r.check.blocks:
                lines.append(f"      blocks: {', '.join(r.check.blocks)}")
            if r.check.informs:
                lines.append(f"      informs: {', '.join(r.check.informs)}")
            if r.status not in (WAITING, DONE):
                extra = mark_text(r)
                lines.append(f"      status: {r.status}" + (f" ({extra})" if extra else ""))
    lines.append(f"{len(gaps)} gap(s) in {len(rows)} check(s)" if gaps else f"no gaps in {len(rows)} check(s)")
    lines += notes(session, sel, run)
    data = base_json("gaps", session, sel, gaps, run)
    data["steps"] = step_order(gaps)
    emit(args, data, lines)
    return EXIT_FOUND if gaps else EXIT_OK


def _totals(rows: list[Row]) -> dict:
    return {s: sum(1 for r in rows if r.status == s) for s in STATUSES}


def _totals_text(t: dict) -> str:
    return " · ".join(f"{s} {t[s]}" for s in STATUSES)


def cmd_status(args, session: Session) -> int:
    sel = select(session, args)
    rows, run = evaluate(session, sel.checks)
    lines = [header(session, run)]
    width = max([len(r.check.id) for r in rows] or [0])
    for scope in SCOPE_ORDER:
        mine = [r for r in rows if r.check.scope == scope]
        if not mine:
            continue
        lines.append(scope)
        for r in mine:
            detail = mark_text(r) if r.mark else ("" if r.status == DONE else state_text(r))
            if r.mark_ignored:
                detail += f" (mark ignored: {r.mark_ignored})"
            lines.append(f"  {r.status:<11} {r.check.id:<{width}}  {r.check.step}" + (f"  {detail}" if detail else ""))
    by_step = {s: _totals([r for r in rows if r.check.step == s]) for s in step_order(rows)}
    by_scope = {s: _totals([r for r in rows if r.check.scope == s]) for s in SCOPE_ORDER
                if any(r.check.scope == s for r in rows)}
    sw = max([len(s) for s in list(by_step) + list(by_scope)] or [0])
    lines.append("by step")
    lines += [f"  {s:<{sw}}  {_totals_text(t)}" for s, t in by_step.items()]
    lines.append("by scope")
    lines += [f"  {s:<{sw}}  {_totals_text(t)}" for s, t in by_scope.items()]
    lines += notes(session, sel, run)
    data = base_json("status", session, sel, rows, run)
    data["summary"] = {"by_step": by_step, "by_scope": by_scope, "total": _totals(rows)}
    emit(args, data, lines)
    return EXIT_OK


def cmd_next(args, session: Session) -> int:
    sel = select(session, args)
    rows, run = evaluate(session, sel.checks)
    nxt = next((r for r in rows if r.status == IN_PROGRESS), None) or next((r for r in rows if r.status == WAITING), None)
    lines = [header(session, run)]
    if nxt:
        c = nxt.check
        lines.append(f"next: {c.id}{where_text(c)} ({c.scope} · {c.step} · {nxt.status} · {state_text(nxt)})")
        lines.append(f"  what: {c.what}")
        lines.append(f"  effect: {c.effect}")
        lines.append(f"  fix: {c.fix}")
        if c.blocks:
            lines.append(f"  blocks: {', '.join(c.blocks)}")
        if c.informs:
            lines.append(f"  informs: {', '.join(c.informs)}")
    else:
        lines.append("nothing left — every check shown is done or marked")
    lines += notes(session, sel, run)
    data = base_json("next", session, sel, rows, run)
    data["next"] = nxt.as_json() if nxt else None
    emit(args, data, lines)
    return EXIT_OK if nxt else EXIT_FOUND


def cmd_report(args, session: Session) -> int:
    sel = select(session, args)
    rows, run = evaluate(session, sel.checks)
    by_id = {r.check.id: r for r in rows}
    skills: dict[str, list[R.Check]] = {}
    for check in session.loaded.checks:
        for skill in check.blocks:
            skills.setdefault(skill, []).append(check)
    may, blocked = [], {}
    for skill in sorted(skills):
        mine = [c for c in skills[skill] if c.id in by_id]
        unchecked = [c for c in skills[skill] if c.id not in by_id]
        if not mine:
            continue
        pending = [by_id[c.id] for c in mine if not unblocks(by_id[c.id].status, c)]
        if pending:
            blocked[skill] = pending
        else:
            may.append((skill, unchecked))
    background = [r for r in rows if not r.check.blocks and r.status != DONE]
    listed = {s for c in session.loaded.checks for s in c.blocks}
    unlisted = sorted(s for s in session.skills if s not in listed)

    lines = [header(session, run), f"may switch on ({len(may)})"]
    for skill, unchecked in may:
        lines.append(f"  {skill}" + (f"  ({len(unchecked)} blocking check(s) not run: "
                                     f"{', '.join(c.id for c in unchecked)})" if unchecked else ""))
    lines.append(f"blocked ({len(blocked)})")
    for skill, pending in blocked.items():
        lines.append(f"  {skill}")
        for r in pending:
            lines.append(f"    {r.check.id}{where_text(r.check)}  {r.status} ({state_text(r)}) — {r.check.effect} "
                         f"— fix: {r.check.fix}")
    lines.append(f"background ({len(background)})")
    for r in background:
        lines.append(f"  {r.check.id}{where_text(r.check)}  {r.status} ({state_text(r)}) — {r.check.effect} "
                     f"— fix: {r.check.fix}")
    lines.append(f"{len(unlisted)} of {len(session.skills)} skills in the repository are named in no check's `blocks`")
    lines += notes(session, sel, run)
    data = base_json("report", session, sel, rows, run)
    data["may"] = [{"skill": s, "not_run": [c.id for c in u]} for s, u in may]
    data["blocked"] = [{"skill": s, "checks": [r.as_json() for r in p]} for s, p in blocked.items()]
    data["background"] = [r.as_json() for r in background]
    data["unlisted_skills"] = len(unlisted)
    data["unlisted_skill_names"] = unlisted
    emit(args, data, lines)
    return EXIT_FOUND if blocked else EXIT_OK


def blocking_rows(session: Session, args, skill: str, timeout: float | None = None,
                  full: bool | None = None) -> tuple[list[Row], Selection, RunState]:
    """Every check naming the skill in `blocks`, evaluated — whatever the person's departments: a person
    starting a department's skill needs what it needs. With `--department` only that box's checks, as `select`
    takes them for `gaps --department`."""
    named = [c for c in session.loaded.checks if skill in c.blocks]
    sel = select(session, args, named, departments_filter=False, full=full)
    rows, run = evaluate(session, sel.checks, timeout=timeout)
    return rows, sel, run


def cmd_require(args, session: Session) -> int:
    rows, sel, run = blocking_rows(session, args, args.skill)
    pending = [r for r in rows if not unblocks(r.status, r.check)]
    box = f" of box {sel.department}" if sel.department else ""
    # `--department` answers for one box, the way `gaps --department` does: the blocking checks of the foundation,
    # the company and the other boxes are not evaluated, and are named, so "may start" is not read as the whole answer.
    left_out = [c for c in sel.out_of_scope if sel.department and c.department != sel.department]
    lines = []
    if pending:
        lines.append(f"{args.skill}: may not start — {len(pending)} check(s){box} it needs are not done")
        for r in pending:
            lines.append(f"  {r.check.id}{where_text(r.check)}  {r.status} ({state_text(r)}) — {r.check.effect} "
                         f"— fix: {r.check.fix}")
    elif rows:
        lines.append(f"{args.skill}: may start — {len(rows)} blocking check(s){box} done")
    else:
        lines.append(f"{args.skill}: may start — no check{box} names it")
    if left_out:
        lines.append(f"left out by --department: {len(left_out)} blocking check(s) outside box {sel.department}: "
                     f"{', '.join(c.id for c in left_out)} (require without --department counts them)")
    lines += notes(session, sel, run)
    data = base_json("require", session, sel, pending, run)
    data.update({"skill": args.skill, "may_start": not pending, "blocking": [r.check.id for r in rows],
                 "left_out": [c.id for c in left_out]})
    emit(args, data, lines)
    return EXIT_FOUND if pending else EXIT_OK


# --- the hook ---------------------------------------------------------------------------------------------


def hook_skill(event: dict) -> str | None:
    """The skill a hook event starts: the Skill tool's argument, a prompt opening with `/<skill>`, or the
    Read tool on a skill's SKILL.md (the way a role or a subagent opens a skill)."""
    name = event.get("hook_event_name")
    tool = event.get("tool_name")
    tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    if name in ("PreToolUse", "PostToolUse") and tool == "Skill":
        skill = tool_input.get("skill")
        return skill if isinstance(skill, str) and R.SKILL_NAME_RE.match(skill) else None
    if name == "PostToolUse" and tool == "Read":
        path = tool_input.get("file_path")
        if not isinstance(path, str) or Path(path).name != "SKILL.md":
            return None
        file = Path(path)
        if not file.is_absolute():
            file = Path(event.get("cwd") or Path.cwd()) / file
        return R.skill_name(file.parent) if file.is_file() else None
    if name == "UserPromptSubmit":
        match = SLASH.match(event.get("prompt") or "")
        return match.group(1) if match else None
    return None


def refusal(skill: str, pending: list[Row]) -> str:
    lines = [f"Onboarding: the skill `{skill}` may not start — {len(pending)} check(s) it needs are not done "
             "(a skill without its data refuses to start). Tell the person what is missing and offer the fix; "
             "do not run the skill's work until the checks are done."]
    for r in pending:
        lines.append(f"- {r.check.id}{where_text(r.check)} ({r.status}, {state_text(r)}): {r.check.effect} "
                     f"Fix: {r.check.fix}")
    return "\n".join(lines)


def information(skill: str, open_rows: list[Row]) -> str:
    """What a check naming the skill in `informs` says when its gap is open: the skill starts, and the person
    hears what is missing, why it matters and how to settle it (help, never a reason to stop)."""
    lines = [f"Onboarding: `{skill}` starts — do its work. {len(open_rows)} thing(s) it should have are not in "
             "place. In your answer tell the person in a sentence or two what is missing and why it matters, "
             "propose how to settle it and offer a task for it (while that task is open, the gap is set aside). "
             "Do not refuse the skill and do not hold up the work."]
    for r in open_rows:
        lines.append(f"- {r.check.id}{where_text(r.check)} ({state_text(r)}): {r.check.effect} "
                     f"Fix: {r.check.fix}")
    return "\n".join(lines)


def cmd_hook(args) -> int:
    """Never fails and never slows a session past the hook's time limit per command: anything unexpected
    prints nothing. It runs at every start of a skill, so it does the least it can: a skill no check file
    names ends after reading the configuration and the check files (`R.may_block`) — no layout module, no
    skills of the repository, no people, no probe; a skill some check names runs only the probes of the
    checks that block or inform it, slow ones left out, each command once. A check that informs speaks only
    while its gap waits or is in progress: a mark of the person means they heard it."""
    try:
        event = json.loads(sys.stdin.read() or "{}")
        if not isinstance(event, dict):
            return EXIT_OK
        skill = hook_skill(event)
        if not skill:
            return EXIT_OK
        if not args.root and event.get("cwd"):
            args.root = str(R.find_root(Path(event["cwd"])))
        root = Path(args.root).resolve() if args.root else R.find_root(Path.cwd())
        config = R.load_config(root, Path(args.config) if args.config else None)
        if not R.may_block(config, [Path(p).resolve() for p in (args.extra_checks or [])], skill):
            return EXIT_OK
        session = open_session(args, strict=False, with_skills=False)
        named = [c for c in session.loaded.checks if skill in c.blocks or skill in c.informs]
        if not named:
            return EXIT_OK
        if any(c.probe.get("kind") == "skill_links" for c in named):
            session.skills = R.discover_skills(session.config)
        sel = select(session, args, named, departments_filter=False, full=False)
        cfg, cfg_errors = R.load_session(config)
        minutes = cfg.station_cache_minutes if cfg is not None and not cfg_errors else 0
        rows, _ = evaluate(session, sel.checks, timeout=session.config.hook_timeout,
                           memory=station_memory(session, args, minutes))
        pending = [r for r in rows if skill in r.check.blocks and not unblocks(r.status, r.check)]
        told = [r for r in rows if skill in r.check.informs and r.status in (WAITING, IN_PROGRESS)]
        if os.environ.get(REMOTE_ENV, "").strip().lower() == "true":
            # A session in the cloud is a routine on a fresh clone, not a station going through onboarding,
            # so a station check is no data the skill lacks there; checks of a person or of the organisation
            # still refuse it (agent, 14.10).
            pending = [r for r in pending if r.check.scope != "station"]
            told = [r for r in told if r.check.scope != "station"]
        if not pending and not told:
            return EXIT_OK
        text = "\n\n".join(t for t in (refusal(skill, pending) if pending else "",
                                       information(skill, told) if told else "") if t)
    except Exception:  # noqa: BLE001 — a hook never breaks the session
        return EXIT_OK
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event.get("hook_event_name"),
                                             "additionalContext": text}}, ensure_ascii=False))
    return EXIT_OK


# --- the session hook and the skip of setup ---------------------------------------------------------------

SESSION_EVENTS = ("SessionStart", "UserPromptSubmit")
REMOTE_ENV = "CLAUDE_CODE_REMOTE"        # `true` in a session in the cloud: a routine on a fresh clone
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"   # the harness's session id, in every command a session runs
STATION_FILE_VERSION = 1
SKIPS_KEEP_DAYS = 30        # a skip holds for its session only; older entries go on the next write
CACHE_KEEP_DAYS = 1
LOCK_WAIT_SECONDS = 2.0
STALE_LOCK_SECONDS = 30
REASON_MAX = 150            # a reason is one short line in the agent's words, never a quote
NO_SESSION = "<session-id>"


@dataclass
class SessionGaps:
    """What the session hook speaks of: the open checks (waiting, in progress) by kind of step."""
    setup: list[Row]
    blocks: dict[str, int]       # block of `onboarding:<block>` -> open checks, in step order
    boxes: dict[str, int]        # department of `box:<DEPARTMENT>` -> open checks
    marked: int                  # checks the person marked — left out, only counted
    timed_out: bool              # something ran past its time limit: the answer is incomplete


def session_gaps(session: Session, args, setup_only: bool = False, timeout: float | None = None,
                 memory_minutes: float = 0) -> SessionGaps:
    """The choice `gaps` makes without --full — the station's person and their departments — run with the
    hook's time limit unless `timeout` says otherwise; with `memory_minutes`, through the station's memory."""
    sel = select(session, args, full=False)
    checks = [c for c in sel.checks if c.step == "setup"] if setup_only else sel.checks
    ctx = make_context(session, timeout or session.config.hook_timeout)
    rows, _ = evaluate(session, checks, ctx=ctx, memory=station_memory(session, args, memory_minutes))
    open_rows = [r for r in rows if r.status in (WAITING, IN_PROGRESS)]
    blocks: dict[str, int] = {}
    boxes: dict[str, int] = {}
    for step in step_order(open_rows):
        count = sum(1 for r in open_rows if r.check.step == step)
        kind, _, name = step.partition(":")
        if kind == "onboarding":
            blocks[name] = count
        elif kind == "box":
            boxes[name] = count
    return SessionGaps([r for r in open_rows if r.check.step == "setup"], blocks, boxes,
                       sum(1 for r in rows if r.status in MARKS), ctx.ran_out_of_time)


# The station's files: one JSON file each, outside git (where the configuration says), shared by every session
# of the checkout — so every write takes a lock and replaces the file whole.


def _now() -> datetime:
    return datetime.now().astimezone()


def _age_seconds(entry: dict | None, now: datetime) -> float | None:
    try:
        return (now - datetime.fromisoformat(str((entry or {}).get("at")))).total_seconds()
    except (TypeError, ValueError):
        return None


def read_station_file(path: Path) -> dict[str, dict]:
    """session id -> entry; a missing or unreadable file reads as empty."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    sessions = data.get("sessions") if isinstance(data, dict) else None
    return {str(k): v for k, v in sessions.items() if isinstance(v, dict)} if isinstance(sessions, dict) else {}


@contextmanager
def station_lock(path: Path):
    """A lock file beside `path`, created exclusively — the same on every system. A lock older than
    STALE_LOCK_SECONDS is a crashed writer's and is taken over."""
    lock = path.with_name(path.name + ".lock")
    give_up = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            try:
                stale = time.time() - lock.stat().st_mtime > STALE_LOCK_SECONDS
            except OSError:
                continue                      # it went away meanwhile: try again
            if stale:
                try:
                    lock.unlink()
                except OSError:
                    pass
                continue
            if time.monotonic() > give_up:
                raise TimeoutError(f"{lock} is held by another process")
            time.sleep(0.02)
    try:
        yield
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def update_station_file(path: Path, change, keep_days: float) -> None:
    """Read, change (a function of the session map), drop entries older than `keep_days`, replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with station_lock(path):
        sessions = read_station_file(path)
        change(sessions)
        now = _now()
        sessions = {k: v for k, v in sessions.items() if (_age_seconds(v, now) or 0) <= keep_days * 86400}
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"version": STATION_FILE_VERSION, "sessions": sessions}, ensure_ascii=False,
                                  indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, path)


def is_skipped(config: R.Config, cfg: R.SessionConfig, session_id: str) -> dict | None:
    """The skip entry of this session, or None."""
    return read_station_file(config.at(cfg.skip_file)).get(session_id) if session_id else None


def remember_count(config: R.Config, cfg: R.SessionConfig, session_id: str, fields: dict) -> None:
    """Keep the session's counts for the reminder at the next prompts. A cache that cannot be written only
    means the next prompt counts again."""
    if not session_id:
        return

    def change(sessions: dict) -> None:
        sessions.setdefault(session_id, {}).update({**fields, "at": _now().isoformat(timespec="seconds")})

    try:
        update_station_file(config.at(cfg.cache_file), change, CACHE_KEEP_DAYS)
    except (OSError, TimeoutError):
        pass


def fill(text: str, values: dict) -> str:
    """`{name}` replaced by its value; a name with no value stays as written."""
    return R.PLACEHOLDER_RE.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


def message_values(cfg: R.SessionConfig, root: Path, session_id: str) -> dict:
    return {"setup_skill": cfg.setup_skill, "onboarding_skill": cfg.onboarding_skill,
            "session": session_id or NO_SESSION, "script": R.rel(root, HERE / "onboarding.py")}


def _items(cfg: R.SessionConfig, values: dict, lines: list[str], marked: int) -> str:
    shown = lines[:cfg.max_lines]
    if len(lines) > cfg.max_lines:
        shown.append(fill(cfg.messages["more"], {**values, "count": len(lines) - cfg.max_lines}))
    if marked:
        shown.append(fill(cfg.messages["marked"], {**values, "count": marked}))
    return "\n".join(shown)


def block_text(cfg: R.SessionConfig, values: dict, gaps: SessionGaps) -> str:
    lines = [fill(cfg.messages["item_setup"], {**values, "id": r.check.id, "what": r.check.what,
                                               "effect": r.check.effect, "fix": r.check.fix,
                                               "state": state_text(r)}) for r in gaps.setup]
    return fill(cfg.messages["block"], {**values, "items": _items(cfg, values, lines, gaps.marked),
                                        "count": len(gaps.setup)})


def suggest_text(cfg: R.SessionConfig, values: dict, gaps: SessionGaps) -> str:
    lines = [fill(cfg.messages["item_block"], {**values, "name": n, "count": c}) for n, c in gaps.blocks.items()]
    lines += [fill(cfg.messages["item_box"], {**values, "name": n, "count": c}) for n, c in gaps.boxes.items()]
    total = sum(gaps.blocks.values()) + sum(gaps.boxes.values())
    return fill(cfg.messages["suggest"], {**values, "items": _items(cfg, values, lines, gaps.marked),
                                          "count": total})


def on_session_start(args, cfg: R.SessionConfig, session_id: str) -> str | None:
    session = open_session(args, strict=False)
    gaps = session_gaps(session, args, memory_minutes=cfg.station_cache_minutes)
    if gaps.timed_out:
        return None
    remember_count(session.config, cfg, session_id, {"setup": len(gaps.setup), "blocks": sum(gaps.blocks.values()),
                                                     "boxes": sum(gaps.boxes.values())})
    values = message_values(cfg, session.root, session_id)
    if gaps.setup:
        if is_skipped(session.config, cfg, session_id):
            return fill(cfg.messages["skipped"], {**values, "count": len(gaps.setup)})
        return block_text(cfg, values, gaps)
    if gaps.blocks or gaps.boxes:
        return suggest_text(cfg, values, gaps)
    return None


def on_prompt(args, config: R.Config, cfg: R.SessionConfig, session_id: str, event: dict) -> str | None:
    """One line while setup is unfinished and not skipped — silent when the prompt itself opens setup. The
    count comes from the cache of the session start while it is younger than `cache_minutes`; else only
    the setup checks run again."""
    match = SLASH.match(event.get("prompt") or "")
    if match and match.group(1) in cfg.setup_entries:
        return None
    if is_skipped(config, cfg, session_id):
        return None
    count = None
    entry = read_station_file(config.at(cfg.cache_file)).get(session_id) if session_id else None
    age = _age_seconds(entry, _now()) if entry else None
    if age is not None and 0 <= age < cfg.cache_minutes * 60 and isinstance(entry.get("setup"), int):
        count = entry["setup"]
    if count is None:
        session = open_session(args, strict=False)
        gaps = session_gaps(session, args, setup_only=True, memory_minutes=cfg.station_cache_minutes)
        if gaps.timed_out:
            return None
        count = len(gaps.setup)
        remember_count(config, cfg, session_id, {"setup": count})
    if not count:
        return None
    return fill(cfg.messages["reminder"], {**message_values(cfg, config.root, session_id), "count": count})


def cmd_session(args) -> int:
    """The session hook. Never fails: anything unexpected — a broken event or configuration, an exception,
    a probe past the hook's time limit — prints nothing, and the exit code is always 0."""
    try:
        event = json.loads(sys.stdin.read() or "{}")
        if not isinstance(event, dict) or event.get("hook_event_name") not in SESSION_EVENTS:
            return EXIT_OK
        # a subagent or a role (also a run started by a trigger), and a session in the cloud: nobody there
        # goes through onboarding
        if "agent_type" in event or os.environ.get(REMOTE_ENV, "").strip().lower() == "true":
            return EXIT_OK
        if not args.root and event.get("cwd"):
            args.root = str(R.find_root(Path(event["cwd"])))
        root = Path(args.root).resolve() if args.root else R.find_root(Path.cwd())
        config = R.load_config(root, Path(args.config) if args.config else None)
        cfg, errors = R.load_session(config)
        if errors or cfg is None:
            return EXIT_OK
        session_id = str(event.get("session_id") or "")
        if event["hook_event_name"] == "SessionStart":
            text = on_session_start(args, cfg, session_id)
        else:
            text = on_prompt(args, config, cfg, session_id, event)
    except Exception:  # noqa: BLE001 — a hook never breaks the session
        return EXIT_OK
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": event["hook_event_name"],
                                                 "additionalContext": text}}, ensure_ascii=False))
    return EXIT_OK


@dataclass
class LedgerResult:
    written: bool
    failed: bool
    said: str        # the command's first line, or why nothing was written


def _first_line(*texts: str) -> str:
    for text in texts:
        for line in (text or "").splitlines():
            if line.strip():
                return line.strip()
    return ""


def write_ledger(session: Session, cfg: R.SessionConfig, session_id: str, reason: str,
                 gaps: int | None) -> LedgerResult:
    """The person's decision to skip setup as one entry of the events ledger: the entry from the
    configuration, its placeholders filled, as YAML on the input of the configured command. The tool knows
    neither the ledger nor its contract — both come from the configuration."""
    if not (cfg.ledger_command and cfg.ledger_entry):
        return LedgerResult(False, False, "no ledger command in the configuration — no entry written")
    marker = session.config.unset_marker or "unknown"
    values = {"session": session_id, "person": session.person or "", "station": session.station or marker,
              "reason": reason or marker, "gaps": marker if gaps is None else gaps}
    entry = {k: fill(v, values) if isinstance(v, str) else v for k, v in cfg.ledger_entry.items()}
    timeout = session.config.timeout
    try:
        argv = P.resolve_argv(session.config, list(cfg.ledger_command))
        proc = subprocess.run(argv, cwd=str(session.root), input=yaml.safe_dump(entry, allow_unicode=True,
                                                                               sort_keys=False),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except P.Unresolved as exc:
        return LedgerResult(False, True, f"the ledger command cannot start: {exc}")
    except subprocess.TimeoutExpired:
        return LedgerResult(False, True, f"the ledger command timed out after {timeout:g} s")
    except OSError as exc:
        return LedgerResult(False, True, f"the ledger command cannot start: {exc.__class__.__name__}: {exc}")
    if proc.returncode != 0:
        return LedgerResult(False, True, f"the ledger command failed (exit {proc.returncode}): "
                                         f"{_first_line(proc.stderr, proc.stdout) or 'no output'}")
    return LedgerResult(True, False, _first_line(proc.stdout) or "written")


def cmd_skip_session(args) -> int:
    """The person explicitly skips setup for this session: the session id into the station's skip file, the
    decision into the events ledger. A skip lasts to the end of the session, compaction included."""
    session_id = (args.session or os.environ.get(SESSION_ENV) or "").strip()
    session, cfg, errors = None, None, []
    try:
        session = open_session(args, strict=False)
        cfg, errors = R.load_session(session.config)
        if cfg is None and not errors:
            errors = [f"{R.rel(session.root, session.config.path)}: no `session` section — nowhere to write the skip"]
    except R.ConfigError as exc:
        errors = list(exc.errors)
    if not session_id:
        errors.append(f"no session id: pass --session (a session sets ${SESSION_ENV} for the commands it runs)")
    if errors:
        print("onboarding: the skip cannot be written:", file=sys.stderr)
        for error in errors:
            print(f"  {error}", file=sys.stderr)
        return EXIT_CONFIG
    path = session.config.at(cfg.skip_file)
    shown = R.rel(session.root, path)
    earlier = is_skipped(session.config, cfg, session_id)
    if earlier:
        emit(args, {"command": "skip-session", "session": session_id, "skip_file": shown, "written": False,
                    "skipped_at": earlier.get("at"), "ledger": None},
             [f"setup already skipped for session {session_id} since {earlier.get('at')} ({shown}) — nothing written"])
        return EXIT_OK
    try:
        found = session_gaps(session, args, setup_only=True, timeout=session.config.timeout)
        gaps = None if found.timed_out else len(found.setup)
    except Exception:  # noqa: BLE001 — the count is a detail of the record, never a reason to refuse the skip
        gaps = None
    reason = " ".join((args.reason or "").split())
    if len(reason) > REASON_MAX:
        reason = reason[:REASON_MAX - 1] + "…"
    entry = {"at": _now().isoformat(timespec="seconds"), "person": session.person, "setup_gaps": gaps,
             "reason": reason or None}
    try:
        update_station_file(path, lambda sessions: sessions.__setitem__(session_id, entry), SKIPS_KEEP_DAYS)
    except (OSError, TimeoutError) as exc:
        print(f"onboarding: the skip could not be written to {shown}: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    ledger = write_ledger(session, cfg, session_id, reason, gaps)
    shown_gaps = (session.config.unset_marker or "unknown") if gaps is None else gaps
    lines = [f"setup skipped for session {session_id} — written to {shown} (person: {session.person or 'nobody'}, "
             f"setup gaps: {shown_gaps}, reason: {reason or 'none given'})",
             f"ledger: {ledger.said}"]
    emit(args, {"command": "skip-session", "session": session_id, "skip_file": shown, "written": True,
                "entry": entry, "ledger": {"written": ledger.written, "failed": ledger.failed, "said": ledger.said}},
         lines)
    return EXIT_FOUND if ledger.failed else EXIT_OK


# --- check-config -----------------------------------------------------------------------------------------


def cmd_check_config(args) -> int:
    root = Path(args.root).resolve() if args.root else R.find_root(Path.cwd())
    try:
        config = R.load_config(root, Path(args.config) if args.config else None)
        contract = R.load_contract(config)
        layout = R.load_layout(config, contract)
        extras = [Path(p).resolve() for p in (args.extra_checks or [])]
        loaded = R.load_checks(config, layout, extras)
        skills = R.discover_skills(config)
        errors = R.validate(config, layout, loaded, skills)
        warnings = list(layout.warnings) + R.session_problems(config, skills)[1]
    except R.ConfigError as exc:
        errors, loaded, layout, skills, warnings = exc.errors, None, None, {}, []
    named = sorted({s for c in loaded.checks for s in c.blocks}) if loaded else []
    told = sorted({s for c in loaded.checks for s in c.informs}) if loaded else []
    if args.json:
        print(json.dumps({"command": "check-config", "ok": not errors, "errors": errors,
                          "files": [R.rel(root, f) for f in loaded.files] if loaded else [],
                          "checks": len(loaded.checks) if loaded else 0, "skills_in_blocks": named,
                          "skills_in_informs": told, "warnings": warnings}, ensure_ascii=False, indent=2))
    else:
        for error in errors:
            print(f"ERROR  {error}")
        for warning in warnings:
            print(f"WARN   {warning}")
        if loaded:
            files = ", ".join(R.rel(root, f) for f in loaded.files)
            print(f"{'ok' if not errors else f'{len(errors)} error(s)'} — {len(loaded.checks)} check(s) in "
                  f"{len(loaded.files)} file(s) ({files}); {len(named)} skill(s) named in `blocks` and "
                  f"{len(told)} in `informs` of {len(skills)} in the repository")
    return EXIT_FOUND if errors else EXIT_OK


# --- measure: questions and minutes of an onboarding -------------------------------------------------------


def cmd_measure(args) -> int:
    """Read-only, outside the session: no probe, no registry, no check file — only the transcripts and the three
    skill names of the `session` section (measure.py)."""
    import measure as M
    return M.run(args.transcript or [], args.repo, args.idle_gap, bool(getattr(args, "json", False)),
                 Path(args.config) if getattr(args, "config", None) else None)


# --- entry ------------------------------------------------------------------------------------------------


def common_options(suppress: bool) -> argparse.ArgumentParser:
    """The options every command takes. Given after the command they reach it; given before it, too — the
    subcommand's copy has no defaults of its own, so it does not overwrite them."""
    d = {"default": argparse.SUPPRESS} if suppress else {}
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", help="the repository root (default: the working tree of the current folder)", **d)
    common.add_argument("--config", help="the configuration (default: tools/onboarding/config.yaml at the root)", **d)
    common.add_argument("--person", help="whose status (default: the station's person)", **d)
    common.add_argument("--scope", action="append", choices=SCOPE_ORDER, help="only these scopes (repeatable)", **d)
    common.add_argument("--full", action="store_true", help="run the slow probes too", **d)
    common.add_argument("--all-departments", action="store_true",
                        help="show every department's checks, not only the person's departments'", **d)
    common.add_argument("--extra-checks", action="append", metavar="FILE", help="one more check file (repeatable)",
                        **d)
    common.add_argument("--json", action="store_true", help="machine-readable output", **d)
    return common


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Onboarding driven by gaps.", parents=[common_options(False)])
    sub = ap.add_subparsers(dest="command", required=True)
    inner = common_options(True)
    for name, text in (("gaps", "the probes' gaps by step"), ("status", "every check's status for the person"),
                       ("next", "the one check to do next"), ("report", "skills that may switch on, blocked, background"),
                       ("hook", "harness hook: refuse a blocked skill (event JSON on stdin)"),
                       ("session", "harness hook: the gaps at session start, the setup reminder at a prompt "
                                   "(event JSON on stdin)"),
                       ("check-config", "check the configuration and the check files")):
        command = sub.add_parser(name, help=text, parents=[inner])
        if name in BOX_COMMANDS:
            command.add_argument("--department", metavar="DEPARTMENT",
                                 help="only this department's checks — one box")
    req = sub.add_parser("require", help="may this skill start", parents=[inner])
    req.add_argument("skill")
    req.add_argument("--department", metavar="DEPARTMENT",
                     help="only this department's blocking checks — one box, as in `gaps --department`; "
                          "the foundation's, the company's and other boxes' are left out and named")
    skip = sub.add_parser("skip-session", help="the person skips setup for this session", parents=[inner])
    skip.add_argument("--session", help=f"the session's id (default: ${SESSION_ENV})")
    skip.add_argument("--reason", help="one short line, in the agent's words — never a quote")
    measure = sub.add_parser("measure", help="questions and minutes of an onboarding, from session transcripts",
                             description="Count the choice questions, the typed replies and the minutes of the "
                                         "onboarding window in Claude Code transcripts. No conversation content "
                                         "is printed. Exit 0: a window found; 1: none; 2: bad input.")
    source = measure.add_mutually_exclusive_group(required=True)
    source.add_argument("--transcript", action="append", metavar="PATH",
                        help="a transcript (JSONL); repeatable — one onboarding over several sessions")
    source.add_argument("--repo", metavar="PATH",
                        help="every transcript of the checkout at PATH (~/.claude/projects/<path>/*.jsonl)")
    measure.add_argument("--idle-gap", type=float, metavar="MINUTES",
                         help="a pause longer than this counts as this long (default: idle_gap_minutes of the "
                              "session register's configuration, else 10)")
    measure.add_argument("--config", default=argparse.SUPPRESS,
                         help="the configuration the skill names are read from (default: the one beside the script)")
    measure.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")
    return ap


COMMANDS = {"gaps": cmd_gaps, "status": cmd_status, "next": cmd_next, "report": cmd_report, "require": cmd_require}
BOX_COMMANDS = ("gaps", "status", "next", "report")     # the commands that take --department, `require` too
HOOKS = ("hook", "session")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        args = parser().parse_args(argv)
    except SystemExit:
        if any(name in argv for name in HOOKS):
            return EXIT_OK       # a hook never fails, not even on its own arguments
        raise
    if args.command == "hook":
        return cmd_hook(args)
    if args.command == "session":
        return cmd_session(args)
    if args.command == "skip-session":
        return cmd_skip_session(args)
    if args.command == "check-config":
        return cmd_check_config(args)
    if args.command == "measure":
        return cmd_measure(args)
    try:
        session = open_session(args)
    except R.ConfigError as exc:
        print("onboarding: the configuration or a check file cannot be used — run check-config:", file=sys.stderr)
        for error in exc.errors:
            print(f"  {error}", file=sys.stderr)
        if args.json:
            print(json.dumps({"command": args.command, "errors": exc.errors}, ensure_ascii=False, indent=2))
        return EXIT_CONFIG
    department = getattr(args, "department", None)
    if department and department not in session.layout.departments:
        known = ", ".join(session.layout.departments) or "none"
        print(f"onboarding: --department {department} names no department (departments: {known})", file=sys.stderr)
        if args.json:
            print(json.dumps({"command": args.command, "errors": [f"no department {department}"]},
                             ensure_ascii=False, indent=2))
        return EXIT_CONFIG
    return COMMANDS[args.command](args, session)


if __name__ == "__main__":
    sys.exit(main())
