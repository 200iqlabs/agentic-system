"""Measuring an onboarding from Claude Code session transcripts: how many questions the person answered and how
many minutes it took — counted by a script, never by a model.

A transcript is JSONL, one record per line. The window of an onboarding opens at the first main-thread record that
starts the onboarding skill, the setup skill or a setup alias (a slash command the person typed, or a `Skill` tool
call of the agent), and closes at the last timestamp of the transcript. Inside it the functions here count the
choice questions the agent asked (`AskUserQuestion`), the messages the person typed, and the minutes — wall,
active, the person's and the agent's. Records of a subagent (`isSidechain`) are skipped entirely.

The functions are pure: they take records and names and return numbers, and read no repository, probe nothing and
need neither the people registry nor the check files. The output carries no conversation content — only session
ids (file names), counts, timestamps and minutes; the text of a message is looked at to classify it and never kept.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent

# What the skill names fall back to when the configuration has no `session` section (or cannot be read).
FALLBACK_SKILLS = ("sa-onboarding", "sa-onboarding-setup", "setup")
SESSION_DEFAULTS = {"onboarding_skill": "sa-onboarding", "setup_skill": "sa-onboarding-setup"}
FALLBACK_IDLE_GAP = 10.0
SESSIONS_CONFIG = "tools/sessions/config.yaml"      # where `idle_gap_minutes` lives: beside this tool, in `../sessions/`

# Where a typed message came from (`turnOrigin`): the set that counts as a
# program's — an SDK session, another session's message, a schedule, a background task, the harness.
PROGRAM_ORIGINS = {"sdk", "peer", "scheduled", "task_notification", "system"}
COMMAND_NAME = re.compile(r"<command-name>\s*([^<\s]+)\s*</command-name>")
INTERRUPT_MARK = "[Request interrupted"

NO_START = "no onboarding start"
NUMBERS = ("choice_rounds", "choice_questions", "typed_replies", "questions",
           "wall_minutes", "active_minutes", "person_minutes", "agent_minutes")


class MeasureError(Exception):
    """An input the command cannot use: an unreadable transcript, a missing directory, a bad number."""


# --- configuration: the skill names and the idle gap ------------------------------------------------------


def skill_names(config_path: Path | None) -> frozenset[str]:
    """The names that start an onboarding: `session.onboarding_skill`, `session.setup_skill` and
    `session.setup_aliases` of the onboarding configuration. Only those keys are read — the rest of the
    configuration (task contract, layout, checks) is not needed and is not touched. No configuration, no `session`
    section or an unreadable file: the fallback names, as `registry.py` would default the two skills."""
    section = None
    if config_path is not None:
        try:
            data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            section = data.get("session") if isinstance(data, dict) else None
        except (OSError, yaml.YAMLError, UnicodeDecodeError):
            section = None
    if not isinstance(section, dict):
        return frozenset(FALLBACK_SKILLS)
    names = {section[k] if isinstance(section.get(k), str) and section[k] else SESSION_DEFAULTS[k]
             for k in ("onboarding_skill", "setup_skill")}
    aliases = section.get("setup_aliases")
    if isinstance(aliases, list):
        names.update(a for a in aliases if isinstance(a, str) and a)
    return frozenset(names)


def default_idle_gap(sessions_config: Path | None = None) -> tuple[float, str]:
    """(minutes, where they came from): `idle_gap_minutes` of the session register's configuration when it is
    there and a positive number, else the fallback. The register's value is the one its own `active time` uses."""
    path = sessions_config if sessions_config is not None else HERE.parent / "sessions" / "config.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        value = data.get("idle_gap_minutes") if isinstance(data, dict) else None
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        value = None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value), SESSIONS_CONFIG
    return FALLBACK_IDLE_GAP, "default"


# --- reading a transcript ---------------------------------------------------------------------------------


def parse_time(value) -> datetime | None:
    """An ISO 8601 timestamp (UTC `Z` or an offset) as an aware datetime; None for anything else. A naive time
    is taken as UTC."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def read_records(path: Path) -> list[dict]:
    """The main-thread records of a transcript in file order — a line that is not a JSON object and a record of
    a subagent (`isSidechain`) are dropped. An unreadable file raises MeasureError."""
    records = []
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict) and not record.get("isSidechain"):
                    records.append(record)
    except OSError as exc:
        raise MeasureError(f"cannot read transcript {path.name}: {exc.strerror or exc}") from exc
    return records


def _content(record: dict):
    message = record.get("message")
    return message.get("content") if isinstance(message, dict) else None


def _blocks(record: dict) -> list[dict]:
    content = _content(record)
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _texts(record: dict) -> list[str]:
    content = _content(record)
    if isinstance(content, str):
        return [content]
    return [b["text"] for b in _blocks(record) if b.get("type") == "text" and isinstance(b.get("text"), str)]


def _base(name: str) -> str:
    """A skill or command name without its plugin prefix: `plugin:name` → `name`; a leading slash goes."""
    return name.strip().lstrip("/").rsplit(":", 1)[-1]


def starts_onboarding(record: dict, names: frozenset[str]) -> bool:
    """Whether this main-thread record starts the onboarding: a user record whose text is a slash command of one of
    the names (`<command-name>/sa-onboarding</command-name>`, the slash optional), or an assistant `Skill` tool call
    naming one (`input.skill`, a plugin prefix ignored)."""
    wanted = {_base(n) for n in names}
    if record.get("type") == "user" and not record.get("isMeta"):
        for text in _texts(record):
            if text.lstrip().startswith("<command-") and any(_base(m) in wanted for m in COMMAND_NAME.findall(text)):
                return True
    elif record.get("type") == "assistant":
        for block in _blocks(record):
            if block.get("type") == "tool_use" and block.get("name") == "Skill":
                skill = (block.get("input") or {}).get("skill") if isinstance(block.get("input"), dict) else None
                if isinstance(skill, str) and _base(skill) in wanted:
                    return True
    return False


def is_typed_reply(record: dict) -> bool:
    """Whether a user record is a message the person typed. The rule: not `isMeta`, not a tool's
    result (a `tool_result` block, `sourceToolAssistantUUID`), not a compaction summary, `userType` external when
    stated, `turnOrigin` not a program's, and a non-empty text that is no wrapper of the harness — a text starting
    with `<` (command wrappers, `<local-command-stdout>`, `<system-reminder>`, `<task-notification>`) and an
    interruption marker are not typed."""
    if record.get("type") != "user" or record.get("isMeta") or record.get("isCompactSummary"):
        return False
    if record.get("sourceToolAssistantUUID") or record.get("userType") not in (None, "external"):
        return False
    if record.get("turnOrigin") in PROGRAM_ORIGINS:
        return False
    if any(b.get("type") == "tool_result" for b in _blocks(record)):
        return False
    for text in _texts(record):
        stripped = text.strip()
        if stripped and not stripped.startswith("<") and not stripped.startswith(INTERRUPT_MARK):
            return True
    return False


def _tool_result_ids(record: dict) -> set[str]:
    return {b["tool_use_id"] for b in _blocks(record)
            if b.get("type") == "tool_result" and isinstance(b.get("tool_use_id"), str)}


# --- the window and the counts ----------------------------------------------------------------------------


def measure_records(records: list[dict], names: frozenset[str], idle_gap_minutes: float) -> dict | None:
    """The onboarding window of one transcript's main-thread records and everything counted in it, or None when no
    record starts an onboarding. Minutes are kept at full precision; rounding is the output's.

    The window opens at the first record `starts_onboarding` accepts and runs to the latest timestamp after it.
    `active_minutes` adds the gaps between consecutive timestamps of the window, each clipped to the idle gap;
    `person_minutes` adds the gaps that end at a person's input — a typed reply, or the answer to an
    `AskUserQuestion` — clipped the same way; `agent_minutes` is the rest. A record without a timestamp adds no
    time but is counted, and a timestamp that goes back in the file adds none either. A window needs at least one
    timestamp: a transcript with a start and none is reported as having no window."""
    cap = max(float(idle_gap_minutes), 0.0) * 60.0
    started = False
    start = last = end = None
    last_seen = None                       # the latest timestamp before the start, for a start record with none
    asked: set[str] = set()                # ids of the window's AskUserQuestion calls
    rounds = choice_questions = typed = 0
    active = person = 0.0
    for record in records:
        ts = parse_time(record.get("timestamp"))
        if not started:
            if starts_onboarding(record, names):
                started = True
                start = ts or last_seen
                last = end = start
            elif ts is not None:
                last_seen = ts
            continue
        is_person = False
        if record.get("type") == "assistant":
            for block in _blocks(record):
                if block.get("type") == "tool_use" and block.get("name") == "AskUserQuestion":
                    rounds += 1
                    questions = (block.get("input") or {}).get("questions") if isinstance(block.get("input"), dict) else None
                    choice_questions += len(questions) if isinstance(questions, list) else 0
                    if isinstance(block.get("id"), str):
                        asked.add(block["id"])
        elif record.get("type") == "user":
            if _tool_result_ids(record) & asked:
                is_person = True
            elif is_typed_reply(record):
                typed += 1
                is_person = True
        if ts is None:
            continue
        if last is None:                   # the start record had no timestamp and none came before: open here
            start = last = end = ts
        elif ts >= last:
            gap = min((ts - last).total_seconds(), cap)
            active += gap
            if is_person:
                person += gap
            last = end = ts
    if not started or start is None:
        return None
    active_min, person_min = active / 60.0, person / 60.0
    return {"window": {"start": start, "end": end}, "choice_rounds": rounds, "choice_questions": choice_questions,
            "typed_replies": typed, "questions": choice_questions + typed,
            "wall_minutes": (end - start).total_seconds() / 60.0, "active_minutes": active_min,
            "person_minutes": person_min, "agent_minutes": active_min - person_min}


def measure_file(path: Path, names: frozenset[str], idle_gap_minutes: float) -> dict:
    """One transcript's result: its session id (the file stem) and either the window with its counts or
    `window: None` and every number None."""
    found = measure_records(read_records(path), names, idle_gap_minutes)
    if found is None:
        return {"session": path.stem, "window": None, **{key: None for key in NUMBERS}}
    return {"session": path.stem, **found}


def totals(results: list[dict]) -> dict:
    """Sums over the transcripts that have a window (wall minutes summed too), the earliest start and the latest
    end, and how many transcripts had and lacked a window."""
    measured = [r for r in results if r["window"] is not None]
    total: dict = {"transcripts": len(results), "with_window": len(measured),
                   "without_window": len(results) - len(measured)}
    for key in NUMBERS:
        total[key] = sum(r[key] for r in measured)
    total["window"] = ({"start": min(r["window"]["start"] for r in measured),
                        "end": max(r["window"]["end"] for r in measured)} if measured else None)
    return total


# --- finding transcripts ----------------------------------------------------------------------------------


def _load_session_helpers():
    """`projects_dirs` and `munge` of `tools/sessions/transcripts.py` — the one place that knows where Claude Code
    keeps transcripts: the `projects/` of every config folder of the station (`~/.claude`, a second account's
    `~/.claude-team`, `CLAUDE_CONFIG_DIR`). The module imports only the standard library and reads nothing at
    import. Where it is not beside this tool, the own config folder's alone, by the rule copied here."""
    path = HERE.parent / "sessions" / "transcripts.py"
    try:
        spec = importlib.util.spec_from_file_location("_onboarding_measure_transcripts", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.projects_dirs, module.munge
    except Exception:                      # not beside this tool, or not importable: the rules, copied
        def projects_dirs() -> list[Path]:
            env = os.environ.get("CLAUDE_CONFIG_DIR")
            return [(Path(env) if env else Path.home() / ".claude") / "projects"]

        def munge(path) -> str:
            return re.sub(r"[^A-Za-z0-9-]", "-", os.path.abspath(str(path)))

        return projects_dirs, munge


def repo_transcripts(repo: str) -> list[Path]:
    """Every `*.jsonl` directly in the Claude Code projects directories of the checkout at `repo`, one per config
    folder of the station that holds one (the subagents' files lie in folders below and are not matched). Raises
    MeasureError when the directories or the files are missing."""
    projects_dirs, munge = _load_session_helpers()
    given = os.path.expanduser(repo)
    for candidate in dict.fromkeys((munge(given), munge(os.path.realpath(given)))):
        folders = [base / candidate for base in projects_dirs() if (base / candidate).is_dir()]
        if folders:
            files = sorted(p for folder in folders for p in folder.glob("*.jsonl"))
            if not files:
                raise MeasureError(f"no transcripts (*.jsonl) in the projects directory of {repo}")
            return files
    raise MeasureError(f"no Claude Code projects directory for {repo}")


# --- output -----------------------------------------------------------------------------------------------


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _rounded(row: dict) -> dict:
    out = dict(row)
    if row.get("window") is not None:
        out["window"] = {"start": iso(row["window"]["start"]), "end": iso(row["window"]["end"])}
    for key in NUMBERS:
        if key.endswith("_minutes") and row.get(key) is not None:
            out[key] = round(row[key], 1)
    return out


def build_report(results: list[dict], idle_gap: float, idle_source: str) -> dict:
    return {"idle_gap_minutes": idle_gap, "idle_gap_source": idle_source,
            "transcripts": [_rounded(r) for r in results], "total": _rounded(totals(results))}


def _counts(row: dict) -> str:
    return (f"rounds {row['choice_rounds']}, choice questions {row['choice_questions']}, "
            f"typed replies {row['typed_replies']}, questions {row['questions']}; "
            f"wall {row['wall_minutes']} min, active {row['active_minutes']} min "
            f"(person {row['person_minutes']}, agent {row['agent_minutes']})")


def format_text(report: dict) -> str:
    lines = []
    for row in report["transcripts"]:
        if row["window"] is None:
            lines.append(f"{row['session']}  {NO_START}")
        else:
            lines.append(f"{row['session']}  {row['window']['start']} .. {row['window']['end']}  {_counts(row)}")
    total = report["total"]
    if total["with_window"] == 0:
        lines.append("total: no transcript has an onboarding window")
    else:
        lines.append(f"total ({total['with_window']} of {total['transcripts']} transcripts with a window)  "
                     f"{total['window']['start']} .. {total['window']['end']}  {_counts(total)}")
    gap = report["idle_gap_minutes"]
    lines.append(f"idle gap used: {gap:g} min ({report['idle_gap_source']}); questions = choice questions + "
                 f"typed replies; a pause longer than the idle gap counts as the gap")
    return "\n".join(lines)


def run(transcripts: list[str], repo: str | None, idle_gap: float | None, as_json: bool,
        config: Path | None = None, out=None, err=None) -> int:
    """The `measure` command: exit 0 when at least one transcript has an onboarding window, 1 when none has, 2
    when the arguments or an input cannot be used. Prints the report to `out`, a refusal to `err`."""
    out, err = out or sys.stdout, err or sys.stderr
    try:
        if idle_gap is None:
            gap, source = default_idle_gap()
        elif idle_gap > 0:
            gap, source = float(idle_gap), "--idle-gap"
        else:
            raise MeasureError("--idle-gap must be a positive number of minutes")
        if repo is not None:
            paths = repo_transcripts(repo)
        else:
            paths = [Path(p) for p in transcripts]
            if not paths:
                raise MeasureError("give --transcript PATH (repeatable) or --repo PATH")
            for path in paths:
                if not path.is_file():
                    raise MeasureError(f"cannot read transcript {path.name}: not a file")
        names = skill_names(config if config is not None else HERE / "config.yaml")
        results = [measure_file(path, names, gap) for path in paths]
    except MeasureError as exc:
        print(f"onboarding measure: {exc}", file=err)
        if as_json:
            print(json.dumps({"command": "measure", "errors": [str(exc)]}, ensure_ascii=False, indent=2), file=out)
        return 2
    if repo is not None:                   # a repository's sessions in time order, those without a window last
        results.sort(key=lambda r: (r["window"] is None,
                                    r["window"]["start"] if r["window"] else datetime.max.replace(tzinfo=timezone.utc),
                                    r["session"]))
    report = build_report(results, gap, source)
    print(json.dumps(report, ensure_ascii=False, indent=2) if as_json else format_text(report), file=out)
    return 0 if report["total"]["with_window"] else 1
