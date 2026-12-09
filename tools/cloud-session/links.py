#!/usr/bin/env python3
"""A Claude Code session in the cloud gets this repository's role and skill links, and is told
plainly when a role it may need is not there.

A fresh clone in the cloud has no links in `.claude/agents/` and `.claude/skills/`: git ignores
them and `tools/sync-skills.sh` makes them on a station. `start` (SessionStart hook) runs that
script and reports in the session's context, for the roles and skills named in deployment.yaml:
there before the session started — available; linked only now — the skill loads in this session,
but the role does not (Claude Code reads the agent types once, at its start), so the session is told that a task needing it stops instead of
going to the general agent; still missing — said loudly. It also says whether git hooks are
installed and who the events ledger would name as the writer. A start hook changes no tracked
file. The link script once did, in a clone where a source of skills was missing (its managed block
in `.gitignore` lost their lines; the template's link tool keeps a missing source's
entries since then), and a changed tracked file stops the master hook's merge — so, as a fuse, the
files listed in deployment.yaml are restored from HEAD when they were clean before the script, and
any other tracked file the script changed is named. The lasting repair is a setup
script of the cloud environment, which links before Claude Code starts (README).

    tools/py tools/cloud-session/links.py start --root <repo>   # hook input JSON on stdin; cloud only
    tools/py tools/cloud-session/links.py check --root <repo>   # the same report, no linking, anywhere

Neither ever fails the session: every outcome exits 0. A start hook cannot stop a session:
`"continue": false` is ignored and the model is called, and exit 2 keeps
both stdout and stderr out of the model's context. So when a required role or skill is unavailable,
`start` answers in JSON: the report as `additionalContext` (the model reads it) and one sentence as
`systemMessage` (the person reads it in the session and in a routine's transcript); otherwise a plain
line. Description: tools/cloud-session/README.md.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# The bash on PATH — the one the hooks run under. A bare "bash" makes Windows search System32 before PATH and start
# WSL's bash, which sees none of this process's variables or paths.
BASH = shutil.which("bash") or "bash"
TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))
import master  # noqa: E402 — the sibling hook: cloud test, git runner, hook input, tag

TAG = master.TAG
LIST_MAX = 5
STATE_DIR = "cloud-session"


# --- configuration ------------------------------------------------------------------------

@dataclass
class Settings:
    script: str
    timeout: float
    roles: list[str]
    skills: list[str]
    hooks_install: str
    restore: list[str]


def _names(value: str) -> list[str]:
    return [n for n in re.split(r"[,\s]+", value) if n]


def load_settings() -> Settings:
    reader_dir = next((d for d in (master.REPO_ROOT / "tools" / "deployment",)
                       if (d / "deployment.py").is_file()), None)
    if reader_dir is None:
        raise RuntimeError("brak czytnika konfiguracji wdrożenia (tools/deployment/)")
    if str(reader_dir) not in sys.path:
        sys.path.insert(0, str(reader_dir))
    import deployment  # noqa: PLC0415 — located at run time, see above

    def get(key: str, var: str) -> str:
        return deployment.resolve(TOOL_DIR, key, var)

    return Settings(
        script=get("links_script", "CLOUD_SESSION_LINKS_SCRIPT"),
        timeout=float(get("links_timeout_seconds", "CLOUD_SESSION_LINKS_TIMEOUT")),
        roles=_names(get("required_roles", "CLOUD_SESSION_REQUIRED_ROLES")),
        skills=_names(get("required_skills", "CLOUD_SESSION_REQUIRED_SKILLS")),
        hooks_install=get("hooks_install", "CLOUD_SESSION_HOOKS_INSTALL"),
        restore=_names(get("links_restore_tracked", "CLOUD_SESSION_LINKS_RESTORE")),
    )


# --- what the clone holds -----------------------------------------------------------------

def roles_in(root: Path) -> set[str]:
    folder = root / ".claude" / "agents"
    return {p.stem for p in folder.glob("*.md") if p.is_file()} if folder.is_dir() else set()


def skills_in(root: Path) -> set[str]:
    folder = root / ".claude" / "skills"
    return {p.name for p in folder.iterdir() if (p / "SKILL.md").is_file()} if folder.is_dir() else set()


@dataclass
class Linking:
    ran: bool = False
    ok: bool = False
    seconds: float = 0.0
    note: str = ""
    restored: list[str] = field(default_factory=list)   # tracked files the script changed, put back
    left: list[str] = field(default_factory=list)       # tracked files the script changed, left as they are
    restore_note: str = ""


def run_links(root: Path, cfg: Settings) -> Linking:
    script = root / cfg.script
    if not script.is_file():
        return Linking(note=f"brak skryptu dowiązań `{cfg.script}`")
    started = time.monotonic()
    try:
        r = subprocess.run([BASH, str(script)], cwd=str(root), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                           timeout=cfg.timeout, env=master._env(), **master.NO_WINDOW)
    except subprocess.TimeoutExpired:
        return Linking(True, False, time.monotonic() - started,
                       f"skrypt dowiązań przerwany po {cfg.timeout:.0f} s")
    except OSError as exc:
        return Linking(True, False, time.monotonic() - started, f"skrypt dowiązań nie ruszył: {exc}")
    took = time.monotonic() - started
    if r.returncode == 0:
        return Linking(True, True, took)
    tail = [ln.strip() for ln in (r.stdout + "\n" + r.stderr).splitlines() if ln.strip()]
    last = tail[-1] if tail else ""
    last = last if len(last) <= 140 else last[:139] + "…"
    return Linking(True, False, took, f"skrypt dowiązań zakończył się kodem {r.returncode}"
                   + (f": {last}" if last else ""))


def tracked_changes(root: Path) -> set[str] | None:
    """Tracked files that differ from HEAD, in the working tree or the index; None outside git or with no HEAD."""
    r = master.git(root, "diff", "--name-only", "-z", "HEAD", "--")
    return {p for p in r.out.split("\0") if p} if r.code == 0 else None


def settle_tracked(root: Path, cfg: Settings, before: set[str], session_id: str | None, linking: Linking) -> None:
    """Put back the listed tracked files the link script changed, name the others. A file changed before the
    script is not the script's doing and is not touched; neither is a file of this session (another start hook
    rewrites it — the rule master.py follows)."""
    after = tracked_changes(root)
    if after is None:
        return
    new = sorted(p for p in after - before if not (session_id and session_id in p))
    back = [p for p in new if p in cfg.restore]
    linking.left = [p for p in new if p not in cfg.restore]
    if back:
        r = master.git(root, "checkout", "HEAD", "--", *back)
        if r.code == 0:
            linking.restored = back
        else:
            linking.left = back + linking.left
            linking.restore_note = master._last_line(r.err or r.out, 140)


def git_hooks(root: Path) -> bool | None:
    """Whether the repository's git hooks are installed (pre-commit and post-commit); None outside git."""
    if master.git(root, "rev-parse", "--git-dir").code != 0:
        return None
    custom = master.git(root, "config", "core.hooksPath").out.strip()
    if custom:
        base = Path(custom) if Path(custom).is_absolute() else root / custom
    else:
        common = master._git_dir(root, "--git-common-dir")
        if common is None:
            return None
        base = common / "hooks"
    return (base / "pre-commit").exists() and (base / "post-commit").exists()


def events_writer(root: Path) -> tuple[str | None, str]:
    """Who the events ledger would name as the writer, and a reason when nobody — the same answer
    `tools/events/append.py` gets, from the ledger's own resolver."""
    for path in (root / "tools" / "events" / "ledger.py", master.REPO_ROOT / "tools" / "events" / "ledger.py"):
        if path.is_file():
            break
    else:
        return None, "brak `tools/events/ledger.py`"
    try:
        spec = importlib.util.spec_from_file_location("_cloud_links_ledger", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # dataclasses look their module up while the module loads
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        return module.resolve_writer(None, root), ""
    except SystemExit as exc:
        return None, "dziennik nie wie, kto pisze" if "who is writing" in str(exc) else str(exc)[:140]
    except Exception as exc:  # noqa: BLE001 — a hook never fails the session
        return None, f"nie odczytałem: {exc}"[:140]


# --- the report ---------------------------------------------------------------------------

@dataclass
class Report:
    available: list[str] = field(default_factory=list)      # required roles linked before the start
    new_roles: list[str] = field(default_factory=list)      # required roles linked only now
    missing_roles: list[str] = field(default_factory=list)
    other_new: list[str] = field(default_factory=list)      # other roles linked only now
    skills: list[str] = field(default_factory=list)
    new_skills: list[str] = field(default_factory=list)
    missing_skills: list[str] = field(default_factory=list)
    roles_before: int = 0


def compare(cfg: Settings, before_roles: set[str], after_roles: set[str], before_skills: set[str],
            after_skills: set[str]) -> Report:
    rep = Report(roles_before=len(before_roles))
    for role in cfg.roles:
        (rep.available if role in before_roles else rep.new_roles if role in after_roles
         else rep.missing_roles).append(role)
    rep.other_new = sorted(after_roles - before_roles - set(cfg.roles))
    for skill in cfg.skills:
        (rep.missing_skills if skill not in after_skills else rep.new_skills if skill not in before_skills
         else rep.skills).append(skill)
    return rep


def _ticks(names: list[str]) -> str:
    shown = ", ".join(f"`{n}`" for n in names[:LIST_MAX])
    rest = len(names) - LIST_MAX
    return shown + (f" i {rest} innych" if rest > 0 else "")


def _word(names: list[str], one: str, many: str) -> str:
    return one if len(names) == 1 else many


def warning(rep: Report, linking: Linking) -> str:
    """The part of the report that must survive a compaction: roles this session cannot call."""
    parts = []
    if rep.new_roles:
        r = rep.new_roles
        parts.append(
            f"{_word(r, 'Rola', 'Role')} {_ticks(r)} {_word(r, 'powstała', 'powstały')} dopiero teraz, skryptem "
            "dowiązań z haka startu, a Claude Code zna tylko role dowiązane przed startem sesji. "
            f"Jeśli narzędzie Agent nie wymienia {_word(r, 'tego typu', 'tych typów')}, "
            f"{_word(r, 'rola jest', 'role są')} w tej sesji {_word(r, 'niedostępna', 'niedostępne')}: zadanie, "
            f"które {_word(r, 'jej', 'ich')} wymaga, kończysz "
            "bez wykonania, mówisz to w odpowiedzi i stajesz; nie wołasz w zastępstwie agenta ogólnego "
            "(`general-purpose`) ani innej roli i nie robisz tej pracy sam. Następna sesja w tym środowisku "
            f"{_word(r, 'ją', 'je')} zna; trwała naprawa — skrypt konfiguracji środowiska chmury "
            "(`tools/cloud-session/README.md`, „Dowiązania ról i skilli”).")
    if rep.missing_roles:
        r = rep.missing_roles
        why = f" ({linking.note})" if linking.note else ""
        after = " także po skrypcie dowiązań" if linking.ran else ""
        parts.append(
            f"{_word(r, 'Roli', 'Ról')} {_ticks(r)} nie ma w tym klonie{after}{why}: zadanie, "
            f"które {_word(r, 'jej', 'ich')} wymaga, kończysz bez wykonania i mówisz to; nie zastępujesz "
            f"{_word(r, 'jej', 'ich')} agentem ogólnym ani inną rolą.")
    if rep.missing_skills:
        s = rep.missing_skills
        why = f" ({linking.note})" if linking.note and not rep.missing_roles else ""
        parts.append(
            f"{_word(s, 'Skilla', 'Skilli')} {_ticks(s)} nie ma w tym klonie{why}: przebieg, który "
            f"{_word(s, 'go', 'ich')} wymaga, się nie zaczyna — powiedz to i stań.")
    if rep.other_new:
        parts.append(
            f"Inne role dowiązane dopiero teraz, w tej sesji niedostępne: {_ticks(rep.other_new)} — zadanie, które "
            "którejś z nich wymaga, kończysz tak samo, bez agenta ogólnego w zastępstwie.")
    return " ".join(parts)


def alarm(rep: Report) -> str:
    """One sentence for the person — the required roles and skills this session cannot use, or ""."""
    roles = rep.new_roles + rep.missing_roles
    bits = []
    if roles:
        bits.append(f"{_word(roles, 'rola', 'role')} {_ticks(roles)}")
    if rep.missing_skills:
        bits.append(f"{_word(rep.missing_skills, 'skill', 'skille')} {_ticks(rep.missing_skills)}")
    if not bits:
        return ""
    return (f"{TAG}: niedostępne w tej sesji — {', '.join(bits)}. Rola niedostępna → stop: przebieg, który "
            "jej wymaga, kończy się bez wykonania i nie pracuje jako agent ogólny. Naprawa: skrypt konfiguracji "
            "środowiska chmury (tools/cloud-session/README.md, „Dowiązania ról i skilli”).")


def report_line(rep: Report, linking: Linking, hooks: bool | None, writer: str | None,
                writer_why: str, cfg: Settings) -> str:
    parts = []
    ok_bits = []
    if rep.available:
        ok_bits.append(f"{_word(rep.available, 'rola', 'role')} {_ticks(rep.available)}")
    present_skills = rep.skills + rep.new_skills
    if present_skills:
        ok_bits.append(f"{_word(present_skills, 'skill', 'skille')} {_ticks(present_skills)}")
    if linking.ran:
        count = f"role dowiązane przed startem sesji: {rep.roles_before}"
        how = f"skrypt dowiązań {linking.seconds:.0f} s" if linking.ok else linking.note
    else:
        count = f"role dowiązane: {rep.roles_before}"
        how = linking.note or "bez uruchamiania skryptu dowiązań"
    said = f"{count}; {how}" if cfg.roles else how   # no roles asked for: no count of roles
    if ok_bits:
        verb = "są" if len(rep.available) + len(present_skills) > 1 else "jest"
        parts.append(f"{' i '.join(ok_bits)} {verb} ({said}).")
    else:
        parts.append(f"{said}.")
    if rep.new_skills:
        parts.append(f"{_word(rep.new_skills, 'Skill', 'Skille')} {_ticks(rep.new_skills)} "
                     f"{_word(rep.new_skills, 'dowiązany', 'dowiązane')} teraz — "
                     f"{_word(rep.new_skills, 'ładuje', 'ładują')} się w tej sesji.")
    if linking.restored:
        parts.append(f"Skrypt dowiązań zmienił plik śledzony {_ticks(linking.restored)} — przywrócony z HEAD, "
                     "bo zmieniony plik śledzony zatrzymuje scalanie mastera przy starcie sesji.")
    if linking.left:
        why = f" (przywrócenie nie wyszło: {linking.restore_note})" if linking.restore_note else ""
        parts.append(f"Skrypt dowiązań zmienił pliki śledzone {_ticks(linking.left)}{why} — zostawione; przy "
                     "następnym starcie hak mastera ich nie scali, dopóki ich nie cofniesz albo nie zacommitujesz.")
    warn = warning(rep, linking)
    if warn:
        parts.append(warn)
    if hooks is True:
        parts.append("Haki gita: zainstalowane.")
    elif hooks is False:
        parts.append("Haki gita: brak — commit tej sesji nie przeliczy indeksu rejestru zadań ani sekcji "
                     f"generowanych tablic (`bash {cfg.hooks_install}`).")
    parts.append(f"Dziennik zdarzeń: piszący `{writer}`." if writer else
                 f"Dziennik zdarzeń: piszący nieustalony ({writer_why}); "
                 "ustaw `STATION_PERSON` w środowisku chmury — osobę sesji bierze z niej dziennik i każde "
                 "narzędzie, które pyta, kto pracuje.")
    return f"{TAG} — dowiązania ról i skilli: " + " ".join(parts)


# --- the warning kept for a compaction ----------------------------------------------------

def _state_file(root: Path, session_id: str | None) -> Path | None:
    if not session_id or not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", session_id):
        return None
    common = master._git_dir(root, "--git-common-dir")
    return common / STATE_DIR / f"links-{session_id}.txt" if common else None


def keep_warning(root: Path, session_id: str | None, text: str) -> None:
    path = _state_file(root, session_id)
    if path is None:
        return
    try:
        if text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text + "\n", encoding="utf-8")
        elif path.exists():
            path.unlink()
    except OSError:
        pass  # without the file a compaction does not repeat the warning; the start line stood


def kept_warning(root: Path, session_id: str | None) -> str:
    path = _state_file(root, session_id)
    try:
        return path.read_text(encoding="utf-8").strip() if path and path.is_file() else ""
    except OSError:
        return ""


# --- entry --------------------------------------------------------------------------------

def stamp(line: str) -> str:
    # The harness does not add a start hook's output again when it equals an earlier one (master.py).
    return f"{line} [{time.strftime('%H:%M', time.gmtime())} UTC]"


def hook_output(line: str, loud: str) -> str:
    """What the start hook prints: a plain line, or — when something required is unavailable — JSON whose
    context part the model reads and whose message part the person sees (the module's docstring says why)."""
    if not loud:
        return stamp(line)
    return json.dumps({"systemMessage": stamp(loud),
                       "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": stamp(line)}},
                      ensure_ascii=False)


def start(root: Path, cfg: Settings, session_id: str | None, link: bool = True) -> tuple[str, str, str]:
    """(report line, the warning kept for a compaction, the sentence for the person)."""
    before_roles, before_skills = roles_in(root), skills_in(root)
    before_changed = tracked_changes(root) if link else None
    linking = run_links(root, cfg) if link else Linking()
    if linking.ran and before_changed is not None:
        settle_tracked(root, cfg, before_changed, session_id, linking)
    rep = compare(cfg, before_roles, roles_in(root), before_skills, skills_in(root))
    writer, why = events_writer(root)
    return report_line(rep, linking, git_hooks(root), writer, why, cfg), warning(rep, linking), alarm(rep)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["start", "check"])
    ap.add_argument("--root", default=".", help="repository of the session (default: cwd)")
    args = ap.parse_args(argv)
    if args.command == "start" and not master.in_cloud():
        return 0
    data = master.read_hook_input() if args.command == "start" else {}
    root = Path(args.root).resolve()
    top = master.git(root, "rev-parse", "--show-toplevel")
    if top.code == 0 and top.out:
        root = Path(top.out)
    session_id = data.get("session_id")
    try:
        cfg = load_settings()
    except Exception as exc:  # noqa: BLE001 — a hook never fails the session
        print(stamp(f"{TAG} — dowiązania ról i skilli: nie sprawdzam — konfiguracja "
                    f"tools/cloud-session/deployment.yaml: {exc}"))
        return 0
    if args.command == "start" and data.get("source") == "compact":
        # Links do not change in a compaction; only a warning the summary may have lost comes back.
        kept = kept_warning(root, session_id)
        if kept:
            print(stamp(f"{TAG} — dowiązania ról i skilli (przypomnienie po kompaktowaniu): {kept}"))
        return 0
    line, warn, loud = start(root, cfg, session_id, link=args.command == "start")
    if args.command == "start":
        keep_warning(root, session_id, warn)
        print(hook_output(line, loud))
    else:
        print(stamp(line))
    return 0


if __name__ == "__main__":
    sys.exit(main())
