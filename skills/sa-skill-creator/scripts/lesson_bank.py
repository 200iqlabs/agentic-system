#!/usr/bin/env python3
"""The lesson bank of one skill — checked, shown and written by script.

A skill under the skill contract keeps what its runs taught it in a lesson bank: `lessons.yaml`
beside its `SKILL.md` — or, for a foundation skill, `lessons/<skill>.yaml` at the repository
root, because a foundation skill's folder holds the files every update from the template
overwrites, and in the repository that builds the template it lies in the folder that is
published. The file has two layers: **lessons** — rules, anti-patterns and exclusions, the
part a run is shown — and **cases** — one record per run that went wrong or was overruled,
the evidence a lesson is distilled from. The format, the signals and the states are
described in `lesson-bank.md` of the `sa-skill-creator` skill; this script is the one reader
and writer of the file, so ids, dates, counts and the file's place are never worked out by a
model.

    tools/py <this skill>/scripts/lesson_bank.py init     <skill dir>
    tools/py <this skill>/scripts/lesson_bank.py case     <skill dir> --signal rejected --what "…" --evidence session:<id>
    tools/py <this skill>/scripts/lesson_bank.py propose  <skill dir> --id <slug> --kind rule --observed "…" --lesson "…" \
                                                          --applies-to "…" --does-not-apply-to "…" --loosens nothing \
                                                          --case <case id> [--for everyone|person:<id>|station:<name>]
    tools/py <this skill>/scripts/lesson_bank.py decide   <skill dir> <lesson id> --accept --by human:<id> --words "…"
    tools/py <this skill>/scripts/lesson_bank.py rescope  <skill dir> <lesson id> --for <scope> --by human:<id> --words "…"
    tools/py <this skill>/scripts/lesson_bank.py fold     <skill dir> <lesson id>
    tools/py <this skill>/scripts/lesson_bank.py keep     <skill dir> <lesson id> --decision <decision id>
    tools/py <this skill>/scripts/lesson_bank.py no-lesson <skill dir> <case id> --why "…"
    tools/py <this skill>/scripts/lesson_bank.py reviewed <skill dir>
    tools/py <this skill>/scripts/lesson_bank.py view     <skill dir>          # the lessons that bind a run here
    tools/py <this skill>/scripts/lesson_bank.py lessons  <skill dir> [--others]   # every lesson, any state and scope
    tools/py <this skill>/scripts/lesson_bank.py pending  <skill dir> ...      # what waits for a person
    tools/py <this skill>/scripts/lesson_bank.py check    <skill dir> ...
    tools/py <this skill>/scripts/lesson_bank.py where    <skill dir>          # the path of the skill's bank
    tools/py <this skill>/scripts/lesson_bank.py hook     < event.json         # for the harness's hooks: the accepted
                                                                               # lessons of a skill that starts, or whose
                                                                               # SKILL.md is read, as context


Three properties the script holds, because the measurement behind the contract needs them
held mechanically and not by good intentions:

* a case is recorded for a signal from a closed list, and success is not on it — a bank
  that learns from runs that merely went through learns the shortcuts they took;
* a lesson cites at least one case — nothing is distilled from an impression;
* only a lesson a person decided on carries `accepted`, with who, when and their words —
  and only accepted lessons bind a run (`view`). A proposal waits;
* every lesson says what it loosens — a step, a check or a gate the skill would now skip —
  or `nothing`, so the one kind of lesson that teaches a shortcut cannot pass unnoticed;
* every lesson says whom it is for — everyone (the default), one person, or one station —
  and a run is shown only what is for everyone, for the station's person and for the
  station itself: a workaround one machine needs does not break the others. A lesson for
  one person is decided by that person, a lesson for one station by the person of that
  station, on it; a change of scope is a decision too, and its history stays in the lesson;
* the file stays light: every text field has a length limit, and a record that would go
  over it is refused. The bank holds what changes the next run — what to avoid and what to
  do — in a sentence each, not an account of what happened.

A write that would leave the file invalid is refused and the file stays as it was. Exit
code 1 on a refused write or a failed check, 2 on unusable input.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

SCHEMA = "lesson-bank/1"
FILE_NAME = "lessons.yaml"
# The name the bank had before it became a lesson bank; a file of that name in a foundation
# skill's folder is looked at the same way as one of the new name.
LEGACY_FILE_NAME = "experience.yaml"
# Where the banks of foundation skills lie, from the repository root: one file per skill. The
# template never carries this folder, and an update from the template never writes outside
# the paths it owns, so what a deployment learned survives every update and is never published.
FOUNDATION_DIR = "lessons"

# What makes a run a case. Success is deliberately absent: the bank is written when a run
# went wrong or was overruled, and when somebody found a better way — never because a run
# went through.
SIGNALS = {
    "bypassed": "the work was done around the skill — it was skipped, or replaced by hand",
    "rejected": "the person turned the skill's result down",
    "overridden": "the person kept the result but corrected or overwrote part of it",
    "failed": "the run did not reach its result — a gate stopped it, a check refused it, a step broke",
    "workaround": "the run reached its result by a way the skill does not describe, because the described way did not work",
    "better_way": "the result stood, and a better way to reach it was found",
}
KINDS = ("rule", "anti_pattern", "exclusion")
STATES = ("proposed", "accepted", "rejected", "folded")
# Allowed moves of a lesson's state. A refusal is final: the record stays as its trace.
MOVES = {
    "proposed": {"accepted", "rejected"},
    "accepted": {"rejected", "folded"},
    "folded": {"rejected"},
    "rejected": set(),
}
# Between two commits a lesson may make two moves: accepted and folded in one turn goes from `proposed`
# straight to `folded`. Nothing is skipped — a folded record still needs who decided, when, and their words.
COMMIT_MOVES = {**MOVES, "proposed": MOVES["proposed"] | {"folded"}}
UNDETERMINED = "undetermined"
NOTHING = "nothing"
# Whom a lesson is for. No `for` is everyone — every bank written before scopes existed reads as it did.
EVERYONE = "everyone"
SCOPE = re.compile(r"^(?:everyone|(?:person|station):[a-z0-9][a-z0-9_-]*)$")
# A lesson whose scope changed keeps every change in `rescoped`, oldest first; the entry is the decision.
RESCOPE_KEYS = ("from", "to", "by", "on", "words")

HEADER_KEYS = ("schema", "skill", "reviewed", "cases", "lessons")
CASE_KEYS = ("id", "date", "signal", "what", "evidence", "recorded_by", "no_lesson")
CASE_REQUIRED = ("id", "date", "signal", "what", "evidence", "recorded_by")
LESSON_KEYS = ("id", "for", "kind", "observed", "lesson", "applies_to", "does_not_apply_to", "loosens", "reason",
               "cases", "state", "proposed_on", "decided_by", "decided_on", "words", "folded_on", "stays_unfolded",
               "rescoped")
LESSON_REQUIRED = ("id", "kind", "observed", "lesson", "applies_to", "does_not_apply_to", "loosens", "cases", "state",
                   "proposed_on")

# The longest each text field may be, in characters. The bank is a list of short records, not
# a journal: prose in the costume of a field is refused, as it is in a process's state file.
LIMITS = {
    "what": 300, "no_lesson": 200, "evidence": 200,
    "observed": 300, "lesson": 200, "applies_to": 150, "does_not_apply_to": 150, "loosens": 150, "reason": 200,
    "words": 300,
}

CASE_ID = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9_]*-[1-9]\d*$")
LESSON_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
HUMAN = re.compile(r"^human:[a-z0-9][a-z0-9_-]*$")
# The id of a recorded decision, as the decision tool gives it (`<entity prefix>-DNNNN`, older `DNNN`) — what
# `stays_unfolded` points at: an accepted lesson a person decided to keep in force from the bank, not folded.
DECISION_ID = re.compile(r"^(?:[a-z0-9]+(?:-[a-z0-9]+)*-)?D\d+$")

DEFAULT_REVIEW_DAYS = 7

# The words of the review format. A deployment whose people read another language passes its
# own through `labels` in the validator's configuration (`--config`).
LABELS = {
    "observed": "Observed",
    "lesson": "Lesson",
    "applies_to": "Applies to",
    "does_not_apply_to": "Does not apply to",
    "loosens": "Loosens",
    "loosens_warning": "this lesson lets the skill skip something it does today — read it twice",
    "reason": "Why not handled",
    "cases": "Cases",
    "kind_rule": "rule",
    "kind_anti_pattern": "anti-pattern",
    "kind_exclusion": "exclusion",
    "do_rule": "Do",
    "do_anti_pattern": "Avoid",
    "do_exclusion": "Not handled",
    "proposed": "proposed",
    "open_cases": "Cases not distilled yet",
    "proposed_lessons": "Lessons waiting for a decision",
    "binding": "Lessons that bind this run",
    "none_binding": "No accepted lessons — nothing beyond the skill's own text binds this run.",
    "nothing_pending": "Nothing waits for a person.",
    # Whom a lesson is for: the groups of the view, then the scope as the review and the list name it.
    # `{id}`, `{count}` and `{command}` are filled in by the script.
    "for_everyone": "For everyone",
    "for_person": "For you ({id})",
    "for_station": "For this station ({id})",
    "scope_everyone": "for everyone",
    "scope_person": "for {id}",
    "scope_station": "for the station {id}",
    "not_shown": "Not shown: {count} accepted lesson(s) for other people or stations — to see them: `{command}`",
    "no_person": "This station names no person, so lessons for one person are counted with the others — add a line "
                 "`person: <id>` to CLAUDE.local.md at the repository root.",
    "no_station": "This station has no name, so lessons for one station are counted with the others — add a line "
                  "`station: <name>` to CLAUDE.local.md at the repository root: a fixed name given once, not the "
                  "host name.",
}

HEADER_COMMENT = (
    "# Lesson bank of the skill `{skill}` — the lessons distilled from its runs that went wrong, and the cases "
    "they came from.\n"
    "# Written through scripts/lesson_bank.py of the sa-skill-creator skill, which also describes the format "
    "(lesson-bank.md); records are never deleted, and a lesson binds a run only in the state `accepted`.\n"
)


class BankError(Exception):
    """Unusable input — a file that is not a bank, a missing skill folder."""


# ─────────────────────────────── reading ───────────────────────────────

def as_date(value) -> dt.date | None:
    """A date written as a YAML date or as an ISO string; anything else is no date."""
    if isinstance(value, dt.datetime):
        return None
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


def parse(text: str) -> dict:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise BankError(f"not readable as YAML: {str(exc).splitlines()[0]}") from exc
    if not isinstance(doc, dict):
        raise BankError("not a mapping")
    return doc


def _toplevel(start: Path) -> Path | None:
    try:
        done = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True, encoding="utf-8")
    except OSError:
        return None
    if done.returncode != 0 or not done.stdout.strip():
        return None
    return Path(done.stdout.strip()).resolve()


def foundation_source(root: Path) -> Path:
    """The folder of the foundation's skills in the repository `root`, as the validator reads it: the configuration's
    `foundation`, else the folder this script's own skill lies in when that is inside `root`, else `skills`."""
    config_path = default_config(root)
    if config_path:
        try:
            config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise BankError(f"cannot read the configuration {config_path}: {exc}") from exc
        if isinstance(config, dict) and config.get("foundation"):
            return (root / str(config["foundation"])).resolve()
    own = Path(__file__).resolve().parents[2]
    try:
        own.relative_to(root)
        return own
    except ValueError:
        return (root / "skills").resolve()


def foundation_bank(skill_dir: Path) -> Path | None:
    """The bank of a foundation skill — `lessons/<skill>.yaml` at the root of the skill's repository — or None when
    the skill is not a foundation skill. A skill given by a link (an editor's skills directory) is its target."""
    real = Path(skill_dir).resolve()
    root = _toplevel(real)
    if root is None or real.parent != foundation_source(root):
        return None
    return root / FOUNDATION_DIR / f"{real.name}.yaml"


def bank_path(skill_dir: Path) -> Path:
    return foundation_bank(skill_dir) or Path(skill_dir) / FILE_NAME


def load(skill_dir: Path) -> dict:
    path = bank_path(skill_dir)
    if not path.is_file():
        if foundation_bank(skill_dir) is not None:
            return empty(Path(skill_dir).resolve().name)     # a foundation skill's bank starts with its first record
        raise BankError(f"{path} does not exist — create it with `init`")
    return parse(path.read_text(encoding="utf-8"))


def stray_banks(skill_dir: Path) -> tuple[list[str], list[str]]:
    """(errors, warnings) for a bank file left inside a foundation skill's folder, under either name. Nothing reads
    it; with records in it, what the deployment learned is lost at the next update and, in the repository that
    builds the template, published with it."""
    if foundation_bank(skill_dir) is None:
        return [], []
    real = Path(skill_dir).resolve()

    def read(name: str) -> str | None:
        path = real / name
        return path.read_text(encoding="utf-8") if path.is_file() else None

    return stray_findings(real.name, read)


def stray_findings(skill_name: str, read) -> tuple[list[str], list[str]]:
    """The check behind `stray_banks`, over any reader of a file in the skill's folder by name — the disk, or the
    index when a commit is judged."""
    errors: list[str] = []
    warnings: list[str] = []
    target = f"{FOUNDATION_DIR}/{skill_name}.yaml"
    for name in (FILE_NAME, LEGACY_FILE_NAME):
        text = read(name)
        if text is None:
            continue
        try:
            doc = parse(text)
        except BankError:
            errors.append(f"`{name}` lies in the foundation skill's folder and is unreadable — a foundation skill's "
                          f"bank is `{target}` at the repository root")
            continue
        records = len(doc.get("cases") or []) + len(doc.get("lessons") or [])
        if records:
            errors.append(f"`{name}` in the foundation skill's folder holds {records} record(s) — the next update "
                          "from the template replaces this folder, and the template is published: move them to "
                          f"`{target}` at the repository root (`git mv`), where the bank script reads them")
        else:
            warnings.append(f"`{name}` in the foundation skill's folder is empty and never read — a foundation "
                            f"skill's bank is `{target}` at the repository root; delete this file")
    return errors, warnings


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _too_long(record: dict, where: str) -> list[str]:
    """One error per text field over its limit — the file stays light because the script says no."""
    errors = []
    for key, limit in LIMITS.items():
        values = record.get(key)
        for value in values if isinstance(values, list) else [values]:
            if isinstance(value, str) and len(value.strip()) > limit:
                errors.append(f"{where}: `{key}` has {len(value.strip())} characters, the limit is {limit} — "
                              "say it in fewer words; the trace holds the rest")
    return errors


# ─────────────────────────────── scope ───────────────────────────────

def scope_of(lesson: dict) -> str:
    """Whom a lesson is for — `everyone` when the field is absent."""
    value = lesson.get("for")
    return EVERYONE if value is None else value


def _split(scope: str) -> tuple[str, str]:
    kind, _, name = str(scope).partition(":")
    return kind, name


def binds_here(lesson: dict, person: str | None, station: str | None) -> bool:
    """Whether a lesson's scope covers a run by `person` on `station`."""
    scope = scope_of(lesson)
    if scope == EVERYONE:
        return True
    kind, name = _split(scope)
    return (kind == "person" and name == person) or (kind == "station" and name == station)


def decider_refusal(scope: str, by: str, person: str | None, station: str | None) -> str | None:
    """Why `by` may not decide on a lesson of `scope` on this station — or None when they may. A lesson for
    everyone is decided by any person; a lesson for one person by that person; a lesson for one station by the
    person of that station, on it, because only there can it be seen to hold."""
    if scope == EVERYONE:
        return None
    kind, name = _split(scope)
    if kind == "person":
        if by != f"human:{name}":
            return f"a lesson for {name} is decided by {name} (`--by human:{name}`), not by {by}"
        return None
    if station is None:
        return (f"a lesson for the station {name} is decided on that station, by its person — this station has no "
                "name (`station: <name>` in CLAUDE.local.md at the repository root)")
    if station != name:
        return f"a lesson for the station {name} is decided on that station, by its person — this is {station}"
    if person is None or by != f"human:{person}":
        return (f"a lesson for this station is decided by its person"
                + (f" (`--by human:{person}`), not by {by}" if person else
                   " — this station names no person (`person: <id>` in CLAUDE.local.md at the repository root)"))
    return None


def _scope_errors(lesson: dict, where: str) -> list[str]:
    """The lesson's scope and the history of its changes. What can be checked from the file alone is checked here:
    the form, the chain of changes, and that a lesson for one person was decided by that person. Who may decide on
    a lesson for one station is known only on that station, so the script holds it when the decision is written."""
    errors: list[str] = []
    if "for" in lesson and not (isinstance(lesson["for"], str) and SCOPE.match(lesson["for"])):
        errors.append(f"{where}: `for` is {lesson['for']!r} — `everyone`, `person:<id>` or `station:<name>`")
        return errors
    scope = scope_of(lesson)
    history = lesson.get("rescoped")
    if history is not None:
        if not isinstance(history, list) or not history:
            errors.append(f"{where}: `rescoped` must list the changes of scope, oldest first — or be absent")
            history = []
        previous = None
        for n, entry in enumerate(history, 1):
            at = f"{where}: change of scope #{n}"
            if not isinstance(entry, dict):
                errors.append(f"{at}: not a mapping")
                previous = None
                continue
            for key in entry:
                if key not in RESCOPE_KEYS:
                    errors.append(f"{at}: unknown key `{key}`")
            for key in RESCOPE_KEYS:
                if key not in entry:
                    errors.append(f"{at}: `{key}` is missing")
            old, new = entry.get("from"), entry.get("to")
            for key, value in (("from", old), ("to", new)):
                if key in entry and not (isinstance(value, str) and SCOPE.match(value)):
                    errors.append(f"{at}: `{key}` is {value!r} — `everyone`, `person:<id>` or `station:<name>`")
            if old is not None and old == new:
                errors.append(f"{at}: `from` and `to` are the same scope")
            if previous is not None and old != previous:
                errors.append(f"{at}: starts from {old!r}, but the change before it ended at {previous!r}")
            previous = new
            who = entry.get("by")
            if "by" in entry and not (isinstance(who, str) and HUMAN.match(who)):
                errors.append(f"{at}: `by` must be `human:<id>` — a person decides on a lesson's scope")
            else:
                for side in (old, new):
                    kind, name = _split(side) if isinstance(side, str) else ("", "")
                    if kind == "person" and who != f"human:{name}":
                        errors.append(f"{at}: moves a lesson for {name}, so {name} decides it, not {who}")
            if "on" in entry and as_date(entry["on"]) is None:
                errors.append(f"{at}: `on` is not a date (YYYY-MM-DD)")
            if "words" in entry:
                if not _text(entry["words"]):
                    errors.append(f"{at}: `words` must carry what the person said")
                elif len(entry["words"].strip()) > LIMITS["words"]:
                    errors.append(f"{at}: `words` has {len(entry['words'].strip())} characters, the limit is "
                                  f"{LIMITS['words']}")
        if history and isinstance(history[-1], dict) and history[-1].get("to") != scope:
            errors.append(f"{where}: the last change of scope ends at {history[-1].get('to')!r}, but the lesson is "
                          f"for {scope!r}")
    kind, name = _split(scope)
    if kind == "person" and lesson.get("state") in ("accepted", "rejected", "folded"):
        last = history[-1] if history and isinstance(history[-1], dict) else {}
        if f"human:{name}" not in (lesson.get("decided_by"), last.get("by")):
            errors.append(f"{where}: a lesson for {name} is decided by {name}, but `decided_by` is "
                          f"{lesson.get('decided_by')!r}")
    return errors


# ─────────────────────────────── checking ───────────────────────────────

def check(doc: dict, skill_name: str, *, today: dt.date | None = None,
          review_days: int = DEFAULT_REVIEW_DAYS) -> tuple[list[str], list[str]]:
    """(errors, warnings) of one bank. `skill_name` is the folder the file lies in."""
    errors: list[str] = []
    warnings: list[str] = []
    today = today or dt.date.today()

    for key in doc:
        if key not in HEADER_KEYS:
            errors.append(f"unknown key `{key}` in the header")
    if doc.get("schema") != SCHEMA:
        errors.append(f"`schema` is {doc.get('schema')!r}, expected `{SCHEMA}`")
    if doc.get("skill") != skill_name:
        errors.append(f"`skill` is {doc.get('skill')!r}, but the file lies in `{skill_name}`")
    if "reviewed" in doc and doc["reviewed"] is not None and as_date(doc["reviewed"]) is None:
        errors.append("`reviewed` is not a date (YYYY-MM-DD)")

    cases = doc.get("cases")
    lessons = doc.get("lessons")
    if not isinstance(cases, list):
        errors.append("`cases` is not a list (an empty list is a valid bank)")
        cases = []
    if not isinstance(lessons, list):
        errors.append("`lessons` is not a list (an empty list is a valid bank)")
        lessons = []

    case_ids: dict[str, dict] = {}
    for i, case in enumerate(cases, 1):
        where = f"case #{i}"
        if not isinstance(case, dict):
            errors.append(f"{where}: not a mapping")
            continue
        cid = case.get("id")
        if isinstance(cid, str):
            where = f"case `{cid}`"
        for key in case:
            if key not in CASE_KEYS:
                errors.append(f"{where}: unknown key `{key}`")
        for key in CASE_REQUIRED:
            if key not in case:
                errors.append(f"{where}: `{key}` is missing")
        if not isinstance(cid, str) or not CASE_ID.match(cid):
            errors.append(f"{where}: `id` must read <date>-<who>-<number>, e.g. 2026-03-04-alice-1")
        elif cid in case_ids:
            errors.append(f"{where}: the id is used twice")
        else:
            case_ids[cid] = case
        if "date" in case and as_date(case["date"]) is None:
            errors.append(f"{where}: `date` is not a date (YYYY-MM-DD)")
        if "signal" in case and case["signal"] not in SIGNALS:
            errors.append(f"{where}: `signal` is {case['signal']!r} — one of {', '.join(SIGNALS)}; "
                          "a run that simply succeeded is not a case")
        if "what" in case and not _text(case["what"]):
            errors.append(f"{where}: `what` is empty")
        if "evidence" in case:
            ev = case["evidence"]
            if not isinstance(ev, list) or not ev or not all(_text(e) for e in ev):
                errors.append(f"{where}: `evidence` must list at least one pointer to the trace "
                              "(session:<id>, event:<id>, commit:<sha>, a path or a URL)")
        if "recorded_by" in case and not _text(case["recorded_by"]):
            errors.append(f"{where}: `recorded_by` is empty")
        if "no_lesson" in case and not _text(case["no_lesson"]):
            errors.append(f"{where}: `no_lesson` must say why the case teaches nothing")
        errors += _too_long(case, where)

    cited: set[str] = set()
    lesson_ids: set[str] = set()
    for i, lesson in enumerate(lessons, 1):
        where = f"lesson #{i}"
        if not isinstance(lesson, dict):
            errors.append(f"{where}: not a mapping")
            continue
        lid = lesson.get("id")
        if isinstance(lid, str):
            where = f"lesson `{lid}`"
        for key in lesson:
            if key not in LESSON_KEYS:
                errors.append(f"{where}: unknown key `{key}`")
        for key in LESSON_REQUIRED:
            if key not in lesson:
                errors.append(f"{where}: `{key}` is missing")
        if not isinstance(lid, str) or not LESSON_ID.match(lid):
            errors.append(f"{where}: `id` must be kebab-case")
        elif lid in lesson_ids:
            errors.append(f"{where}: the id is used twice")
        else:
            lesson_ids.add(lid)
        kind = lesson.get("kind")
        if "kind" in lesson and kind not in KINDS:
            errors.append(f"{where}: `kind` is {kind!r} — one of {', '.join(KINDS)}")
        for key in ("observed", "lesson", "applies_to", "does_not_apply_to", "loosens"):
            if key in lesson and not _text(lesson[key]):
                errors.append(f"{where}: `{key}` is empty")
        for key in ("applies_to", "does_not_apply_to"):
            if isinstance(lesson.get(key), str) and lesson[key].strip() == UNDETERMINED:
                warnings.append(f"{where}: `{key}` reads `{UNDETERMINED}` — honest, and incomplete")
        if kind == "exclusion":
            if not _text(lesson.get("reason")):
                errors.append(f"{where}: an exclusion must carry `reason` — why the case is deliberately not handled")
        elif "reason" in lesson:
            errors.append(f"{where}: `reason` belongs to an exclusion, not to a {kind}")
        refs = lesson.get("cases")
        if "cases" in lesson:
            if not isinstance(refs, list) or not refs:
                errors.append(f"{where}: `cases` must cite at least one case — a lesson is distilled from a case, "
                              "not from an impression")
            else:
                for ref in refs:
                    if ref not in case_ids:
                        errors.append(f"{where}: cites the case {ref!r}, which the bank does not hold")
                    else:
                        cited.add(ref)
        errors += _too_long(lesson, where)
        state = lesson.get("state")
        if "state" in lesson and state not in STATES:
            errors.append(f"{where}: `state` is {state!r} — one of {', '.join(STATES)}")
        if "proposed_on" in lesson and as_date(lesson["proposed_on"]) is None:
            errors.append(f"{where}: `proposed_on` is not a date (YYYY-MM-DD)")
        if state == "proposed":
            for key in ("decided_by", "decided_on", "words", "folded_on"):
                if key in lesson:
                    errors.append(f"{where}: a proposal carries no `{key}` — nobody has decided on it yet")
        elif state in ("accepted", "rejected", "folded"):
            who = lesson.get("decided_by")
            if not isinstance(who, str) or not HUMAN.match(who):
                errors.append(f"{where}: `{state}` needs `decided_by: human:<id>` — a person decides on a lesson, "
                              "never the agent that proposed it")
            if as_date(lesson.get("decided_on")) is None:
                errors.append(f"{where}: `{state}` needs `decided_on` (YYYY-MM-DD)")
            if not _text(lesson.get("words")):
                errors.append(f"{where}: `{state}` needs `words` — what the person said, as they said it")
            if state == "folded":
                if as_date(lesson.get("folded_on")) is None:
                    errors.append(f"{where}: `folded` needs `folded_on` (YYYY-MM-DD)")
            elif "folded_on" in lesson:
                errors.append(f"{where}: `folded_on` belongs to the state `folded`")
        if "stays_unfolded" in lesson:
            if state != "accepted":
                errors.append(f"{where}: `stays_unfolded` belongs to the state `accepted` — a lesson kept in force "
                              "from the bank, not folded")
            if not isinstance(lesson["stays_unfolded"], str) or not DECISION_ID.match(lesson["stays_unfolded"]):
                errors.append(f"{where}: `stays_unfolded` is {lesson['stays_unfolded']!r} — the id of the decision "
                              "that keeps the lesson unfolded, e.g. sales-D7")
        errors += _scope_errors(lesson, where)

    for cid, case in case_ids.items():
        if "no_lesson" in case and cid in cited:
            errors.append(f"case `{cid}`: marked `no_lesson` and cited by a lesson — it is one or the other")

    if not errors:
        waiting = pending(doc)
        dates = [as_date(c.get("date")) for c in waiting["cases"]] + \
                [as_date(l.get("proposed_on")) for l in waiting["lessons"]]
        dates = [d for d in dates if d is not None]
        if dates:
            oldest = min(dates)
            reviewed = as_date(doc.get("reviewed"))
            if (today - oldest).days > review_days and (reviewed is None or (today - reviewed).days > review_days):
                warnings.append(
                    f"{len(waiting['cases'])} case(s) and {len(waiting['lessons'])} proposal(s) wait for a person, "
                    f"the oldest since {oldest.isoformat()}; the bank was last reviewed "
                    f"{reviewed.isoformat() if reviewed else 'never'} (the review is due every {review_days} days)")
    return errors, warnings


def compare(old: dict, new: dict) -> list[str]:
    """What a change of a bank may not do: drop a record, or move a lesson's state backwards."""
    errors: list[str] = []
    new_cases = {c.get("id") for c in new.get("cases") or [] if isinstance(c, dict)}
    for case in old.get("cases") or []:
        if isinstance(case, dict) and case.get("id") not in new_cases:
            errors.append(f"case `{case.get('id')}` was removed — records of the bank are never deleted")
    new_lessons = {l.get("id"): l for l in new.get("lessons") or [] if isinstance(l, dict)}
    for lesson in old.get("lessons") or []:
        if not isinstance(lesson, dict):
            continue
        lid = lesson.get("id")
        if lid not in new_lessons:
            errors.append(f"lesson `{lid}` was removed — a refused lesson stays as the trace of the refusal, "
                          "an accepted one is withdrawn by the state `rejected`")
            continue
        was, now = lesson.get("state"), new_lessons[lid].get("state")
        if was != now and was in COMMIT_MOVES and now not in COMMIT_MOVES[was]:
            allowed = ", ".join(sorted(COMMIT_MOVES[was])) or "nothing — a refusal is final"
            errors.append(f"lesson `{lid}`: the state moved from `{was}` to `{now}`; from `{was}` it may move to: {allowed}")
        old_history = lesson.get("rescoped") if isinstance(lesson.get("rescoped"), list) else []
        new_history = new_lessons[lid].get("rescoped")
        new_history = new_history if isinstance(new_history, list) else []
        if new_history[:len(old_history)] != old_history:
            errors.append(f"lesson `{lid}`: a change of scope was removed or rewritten — the history of a lesson's "
                          "scope is never rewritten")
        elif scope_of(lesson) != scope_of(new_lessons[lid]):
            added = new_history[len(old_history):]
            if not added or not isinstance(added[0], dict) or added[0].get("from") != scope_of(lesson):
                errors.append(f"lesson `{lid}`: its scope moved from {scope_of(lesson)!r} to "
                              f"{scope_of(new_lessons[lid])!r} without a recorded change — a scope is changed by "
                              "`rescope`, with the person's decision and words")
    return errors


# ─────────────────────────────── views ───────────────────────────────

def pending(doc: dict) -> dict[str, list[dict]]:
    """Open cases — cited by no lesson and not closed as teaching nothing — and proposals."""
    lessons = [l for l in doc.get("lessons") or [] if isinstance(l, dict)]
    cited = {ref for l in lessons for ref in (l.get("cases") or []) if isinstance(l.get("cases"), list)}
    cases = [c for c in doc.get("cases") or []
             if isinstance(c, dict) and c.get("id") not in cited and "no_lesson" not in c]
    return {"cases": cases, "lessons": [l for l in lessons if l.get("state") == "proposed"]}


def loosens_nothing(lesson: dict) -> bool:
    return isinstance(lesson.get("loosens"), str) and lesson["loosens"].strip().lower() == NOTHING


def binding(doc: dict) -> list[dict]:
    """The accepted lessons, not yet folded into the skill's own text — whomever they are for."""
    return [l for l in doc.get("lessons") or [] if isinstance(l, dict) and l.get("state") == "accepted"]


def grouped(doc: dict, person: str | None, station: str | None) -> dict[str, list[dict]]:
    """The accepted lessons split by whom they bind: everyone, this station's person, this station — and the
    others, which bind a run somewhere else."""
    groups: dict[str, list[dict]] = {"everyone": [], "person": [], "station": [], "others": []}
    for lesson in binding(doc):
        scope = scope_of(lesson)
        kind, name = _split(scope)
        if scope == EVERYONE:
            groups["everyone"].append(lesson)
        elif kind == "person" and name == person:
            groups["person"].append(lesson)
        elif kind == "station" and name == station:
            groups["station"].append(lesson)
        else:
            groups["others"].append(lesson)
    return groups


def _fill(label: str, **values) -> str:
    """A label with its `{name}` slots filled — by replacement, so a label from the configuration that leaves a slot
    out, or carries a brace of its own, never breaks the view."""
    for key, value in values.items():
        label = label.replace("{" + key + "}", str(value))
    return label


def scope_text(scope: str, labels: dict[str, str]) -> str:
    if scope == EVERYONE:
        return labels["scope_everyone"]
    kind, name = _split(scope)
    return _fill(labels["scope_station" if kind == "station" else "scope_person"], id=name)


def _one_line(value) -> str:
    return " ".join(str(value).split())


def _iso(value) -> str:
    d = as_date(value)
    return d.isoformat() if d else str(value)


def render_case(case: dict) -> str:
    return f"- `{case.get('id')}` · {case.get('signal')} — {_one_line(case.get('what', ''))}"


def render_review(lesson: dict, doc: dict, labels: dict[str, str]) -> str:
    """One lesson in the fixed review format — what a person reads before deciding."""
    cases = {c.get("id"): c for c in doc.get("cases") or [] if isinstance(c, dict)}
    kind = labels.get(f"kind_{lesson.get('kind')}", str(lesson.get("kind")))
    lines = [f"### `{lesson.get('id')}` — {kind}, {scope_text(scope_of(lesson), labels)}, "
             f"{labels['proposed']} {_iso(lesson.get('proposed_on'))}",
             f"- **{labels['observed']}:** {_one_line(lesson.get('observed', ''))}",
             f"- **{labels['lesson']}:** {_one_line(lesson.get('lesson', ''))}",
             f"- **{labels['applies_to']}:** {_one_line(lesson.get('applies_to', ''))}",
             f"- **{labels['does_not_apply_to']}:** {_one_line(lesson.get('does_not_apply_to', ''))}"]
    lines.append(f"- **{labels['loosens']}:** {_one_line(lesson.get('loosens', ''))}"
                 + ("" if loosens_nothing(lesson) else f" ⚠ {labels['loosens_warning']}"))
    if lesson.get("kind") == "exclusion":
        lines.append(f"- **{labels['reason']}:** {_one_line(lesson.get('reason', ''))}")
    refs = lesson.get("cases") if isinstance(lesson.get("cases"), list) else []
    lines.append(f"- **{labels['cases']} ({len(refs)}):**")
    for ref in refs:
        case = cases.get(ref)
        lines.append("  " + (render_case(case) if case else f"- `{ref}`"))
    return "\n".join(lines)


def render_lesson_line(lesson: dict, labels: dict[str, str]) -> str:
    # One line a lesson: a run pays for this text every time, so it gets the lesson and its
    # limits and nothing else — no case, no history, no who decided.
    verb = labels.get(f"do_{lesson.get('kind')}", str(lesson.get("kind")))
    parts = [f"**{verb}:** {_one_line(lesson.get('lesson', ''))}"]
    for key in ("applies_to", "does_not_apply_to"):
        value = _one_line(lesson.get(key, ""))
        if value and value != UNDETERMINED:
            parts.append(f"{labels[key]}: {value}")
    if lesson.get("kind") == "exclusion":
        parts.append(f"{labels['reason']}: {_one_line(lesson.get('reason', ''))}")
    return "- " + " · ".join(parts) + f" (`{lesson.get('id')}`)"


def render_binding(doc: dict, labels: dict[str, str], person: str | None = None, station: str | None = None,
                   command: str = "lesson_bank.py lessons <skill folder> --others") -> str:
    """What a run is shown: the accepted lessons for everyone, for this station's person and for this station, each
    group under its label, and one line counting the lessons that bind a run somewhere else."""
    groups = grouped(doc, person, station)
    mine = groups["everyone"] + groups["person"] + groups["station"]
    if not mine and not groups["others"]:
        return labels["none_binding"]
    lines: list[str] = []
    if mine:
        lines += [f"## {labels['binding']} — `{doc.get('skill')}`", ""]
        for key, label in (("everyone", labels["for_everyone"]),
                           ("person", _fill(labels["for_person"], id=person)),
                           ("station", _fill(labels["for_station"], id=station))):
            if groups[key]:
                lines += [f"**{label}**", ""] + [render_lesson_line(l, labels) for l in groups[key]] + [""]
    else:
        lines += [labels["none_binding"], ""]
    others = groups["others"]
    if others:
        lines.append(_fill(labels["not_shown"], count=len(others), command=command))
        kinds = {_split(scope_of(l))[0] for l in others}
        if person is None and "person" in kinds:
            lines.append(labels["no_person"])
        if station is None and "station" in kinds:
            lines.append(labels["no_station"])
    return "\n".join(lines).rstrip()


def render_pending(doc: dict, labels: dict[str, str]) -> str:
    waiting = pending(doc)
    if not waiting["cases"] and not waiting["lessons"]:
        return ""
    lines = [f"## `{doc.get('skill')}`", ""]
    if waiting["lessons"]:
        lines += [f"**{labels['proposed_lessons']}: {len(waiting['lessons'])}**", ""]
        for lesson in waiting["lessons"]:
            lines += [render_review(lesson, doc, labels), ""]
    if waiting["cases"]:
        lines += [f"**{labels['open_cases']}: {len(waiting['cases'])}**", ""]
        lines += [render_case(case) for case in waiting["cases"]]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# ─────────────────────────────── writing ───────────────────────────────

class _Dumper(yaml.SafeDumper):
    """Block style throughout, and a blank-free, stable layout a diff can be read in."""

    def increase_indent(self, flow=False, indentless=False):  # lists indented under their key
        return super().increase_indent(flow, False)


def _normalise(doc: dict) -> dict:
    """Keys in the contract's order, dates as ISO strings — so a rewrite changes only what changed."""
    def dates(record: dict, keys: tuple[str, ...]) -> dict:
        out = {}
        for key in keys:
            if key in record:
                value = record[key]
                out[key] = value.isoformat() if isinstance(value, dt.date) else value
        for key in record:                       # an unknown key is kept, for `check` to name
            out.setdefault(key, record[key])
        return out

    out = {}
    for key in HEADER_KEYS:
        if key not in doc:
            continue
        value = doc[key]
        if key == "reviewed" and isinstance(value, dt.date):
            value = value.isoformat()
        elif key == "cases" and isinstance(value, list):
            value = [dates(c, CASE_KEYS) if isinstance(c, dict) else c for c in value]
        elif key == "lessons" and isinstance(value, list):
            value = [dates(l, LESSON_KEYS) if isinstance(l, dict) else l for l in value]
        out[key] = value
    for key in doc:
        out.setdefault(key, doc[key])
    return out


def dump(doc: dict) -> str:
    body = yaml.dump(_normalise(doc), Dumper=_Dumper, sort_keys=False, allow_unicode=True,
                     default_flow_style=False, width=10 ** 9)
    return HEADER_COMMENT.format(skill=doc.get("skill")) + body


def write(skill_dir: Path, doc: dict, *, today: dt.date | None = None) -> None:
    """Check, then write atomically. An invalid bank is never written."""
    skill_dir = Path(skill_dir)
    errors, _ = check(parse(dump(doc)), skill_dir.resolve().name, today=today)
    if errors:
        raise ValueError("the change is refused — it would leave the bank invalid:\n  - " + "\n  - ".join(errors))
    path = bank_path(skill_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".lessons-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(dump(doc))
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def empty(skill_name: str) -> dict:
    return {"schema": SCHEMA, "skill": skill_name, "cases": [], "lessons": []}


def _station_module():
    """The repository's one reader of the station file (`tools/tasks/station_identity.py`), or None."""
    module_path = Path(__file__).resolve().parents[3] / "tools" / "tasks" / "station_identity.py"
    if not module_path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location("bank_station_identity", module_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 — a reader that cannot load names nobody
        return None


def station_person(start: Path) -> str | None:
    """The person of this station, when the repository says who that is — else nothing."""
    return station_context(start)[0]


def station_context(start: Path) -> tuple[str | None, str | None]:
    """(this station's person, this station's name), from the station file of the repository `start` lies in —
    `None` for what the file does not say. Never an error: a station that names nothing sees the lessons for
    everyone, and is told how to name itself."""
    module = _station_module()
    if module is None:
        return None, None
    try:
        if hasattr(module, "person_and_station"):
            return module.person_and_station(Path(start))
        return module.find_identity(Path(start))[1], None      # an older reader, before stations had names
    except Exception:  # noqa: BLE001 — outside a repository the station names nothing
        return None, None


def lessons_command(skill_dir: Path, root: Path | None = None) -> str:
    """The command that lists the lessons for other people and stations, as it is typed from the repository root."""
    folder = Path(skill_dir).resolve()
    script = Path(__file__).resolve()
    root = Path(root).resolve() if root else _toplevel(folder)

    def shown(path: Path) -> str:
        try:
            return path.relative_to(root).as_posix() if root else str(path)
        except ValueError:
            return str(path)

    return f"tools/py {shown(script)} lessons {shown(folder)} --others"


def next_case_id(doc: dict, date: dt.date, who: str) -> str:
    prefix = f"{date.isoformat()}-{who}-"
    numbers = [int(c["id"][len(prefix):]) for c in doc.get("cases") or []
               if isinstance(c, dict) and isinstance(c.get("id"), str) and c["id"].startswith(prefix)
               and c["id"][len(prefix):].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1}"


def _find(records, rid: str, what: str) -> dict:
    for record in records or []:
        if isinstance(record, dict) and record.get("id") == rid:
            return record
    raise ValueError(f"no {what} `{rid}` in the bank")


# ─────────────────────────────── commands ───────────────────────────────

def default_config(start: Path | None = None) -> str | None:
    """The configuration of the repository `start` lies in — the skill's own repository, not the one the
    command happens to be run from — at its fixed place, when it exists."""
    start = Path(start) if start else Path.cwd()
    if start.is_file():
        start = start.parent
    try:
        done = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True, encoding="utf-8")
    except OSError:
        return None
    if done.returncode != 0 or not done.stdout.strip():
        return None
    path = Path(done.stdout.strip()) / "tools" / "skills" / "config.yaml"
    return str(path) if path.is_file() else None


def load_labels(config_path: str | None, start: Path | None = None) -> dict[str, str]:
    labels = dict(LABELS)
    config_path = config_path or default_config(start)
    if config_path:
        try:
            config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise BankError(f"cannot read the configuration {config_path}: {exc}") from exc
        extra = config.get("labels") or {}
        if not isinstance(extra, dict):
            raise BankError("`labels` in the configuration is not a mapping")
        unknown = sorted(set(extra) - set(LABELS))
        if unknown:
            raise BankError(f"unknown label(s) in the configuration: {', '.join(unknown)}")
        labels.update({k: str(v) for k, v in extra.items()})
    return labels


def _today(args) -> dt.date:
    if getattr(args, "date", None):
        date = as_date(args.date)
        if date is None:
            raise BankError(f"--date {args.date!r} is not a date (YYYY-MM-DD)")
        return date
    return dt.date.today()


def cmd_init(args) -> int:
    skill_dir = Path(args.skill)
    if not (skill_dir / "SKILL.md").is_file():
        raise BankError(f"{skill_dir} holds no SKILL.md — not a skill folder")
    target = foundation_bank(skill_dir)
    if target is not None:
        print(f"{target} — a foundation skill's bank lies at the repository root, outside the skill's folder; "
              "it is created with its first record, and until then the bank is empty")
        return 0
    if bank_path(skill_dir).exists():
        print(f"{bank_path(skill_dir)} already exists — left as it is")
        return 0
    write(skill_dir, empty(skill_dir.name))
    print(bank_path(skill_dir))
    return 0


def cmd_case(args) -> int:
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    date = _today(args)
    who = args.who or station_person(Path.cwd()) or "station"
    case = {"id": next_case_id(doc, date, who), "date": date.isoformat(), "signal": args.signal,
            "what": args.what.strip(), "evidence": list(args.evidence), "recorded_by": args.by}
    doc.setdefault("cases", []).append(case)
    write(skill_dir, doc)
    print(case["id"])
    return 0


def cmd_propose(args) -> int:
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    for lesson in doc.get("lessons") or []:
        if isinstance(lesson, dict) and lesson.get("id") == args.id:
            if lesson.get("state") == "rejected":
                raise ValueError(
                    f"the lesson `{args.id}` was refused on {_iso(lesson.get('decided_on'))} by "
                    f"{lesson.get('decided_by')} (\"{_one_line(lesson.get('words', ''))}\") — do not propose it "
                    "as new: tell the person it was refused before")
            raise ValueError(f"the lesson `{args.id}` is already in the bank, in the state `{lesson.get('state')}` — "
                             "add the new case to it instead of proposing it twice")
    lesson = {"id": args.id}
    scope = (args.scope or EVERYONE).strip()
    if scope != EVERYONE:
        lesson["for"] = scope                 # no field is everyone; the file stays as light as before scopes
    lesson.update({"kind": args.kind, "observed": args.observed.strip(), "lesson": args.lesson.strip(),
                   "applies_to": args.applies_to.strip(), "does_not_apply_to": args.does_not_apply_to.strip(),
                   "loosens": args.loosens.strip()})
    if args.reason:
        lesson["reason"] = args.reason.strip()
    lesson.update({"cases": list(args.case), "state": "proposed", "proposed_on": _today(args).isoformat()})
    doc.setdefault("lessons", []).append(lesson)
    write(skill_dir, doc)
    print(render_review(lesson, doc, load_labels(args.config, skill_dir)))
    return 0


def cmd_add_case(args) -> int:
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    lesson = _find(doc.get("lessons"), args.lesson, "lesson")
    if lesson.get("state") == "rejected":
        raise ValueError(f"the lesson `{args.lesson}` was refused — a new case does not reopen it; tell the person "
                         "the refused lesson came up again and let them decide")
    if args.case in (lesson.get("cases") or []):
        print(f"`{args.case}` is already cited by `{args.lesson}`")
        return 0
    lesson.setdefault("cases", []).append(args.case)
    write(skill_dir, doc)
    print(f"{args.lesson}: {len(lesson['cases'])} case(s)")
    return 0


def cmd_decide(args) -> int:
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    lesson = _find(doc.get("lessons"), args.lesson, "lesson")
    target = "accepted" if args.accept else "rejected"
    was = lesson.get("state")
    if target not in MOVES.get(was, set()):
        raise ValueError(f"the lesson `{args.lesson}` is `{was}` — it cannot move to `{target}`")
    refusal = decider_refusal(scope_of(lesson), args.by, *station_context(skill_dir))
    if refusal:
        raise ValueError(f"the lesson `{args.lesson}` is not decided here: {refusal}")
    lesson.update({"state": target, "decided_by": args.by, "decided_on": _today(args).isoformat(),
                   "words": args.words.strip()})
    lesson.pop("folded_on", None)
    lesson.pop("stays_unfolded", None)
    write(skill_dir, doc)
    print(f"{args.lesson}: {target} by {args.by} on {lesson['decided_on']}")
    return 0


def cmd_rescope(args) -> int:
    """Change whom a lesson is for — a person's decision, recorded with their words; the lesson keeps the history."""
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    lesson = _find(doc.get("lessons"), args.lesson, "lesson")
    state = lesson.get("state")
    if state not in ("proposed", "accepted"):
        raise ValueError(f"the lesson `{args.lesson}` is `{state}` — "
                         + ("a refusal is final; its scope stays as the person refused it" if state == "rejected" else
                            "its text lives in the skill now; a change of scope is a change of the skill's text"))
    old, new = scope_of(lesson), args.scope.strip()
    if not SCOPE.match(new):
        raise ValueError(f"--for {new!r} — `everyone`, `person:<id>` or `station:<name>`")
    if new == old:
        print(f"{args.lesson}: already {old} — nothing changed")
        return 0
    here = station_context(skill_dir)
    for side in (old, new):
        refusal = decider_refusal(side, args.by, *here)
        if refusal:
            raise ValueError(f"the scope of `{args.lesson}` is not changed here: {refusal} — a change of scope is "
                             "decided by somebody who could decide on the lesson both before and after it")
    lesson.setdefault("rescoped", []).append({"from": old, "to": new, "by": args.by, "on": _today(args).isoformat(),
                                              "words": args.words.strip()})
    if new == EVERYONE:
        lesson.pop("for", None)
    else:
        lesson["for"] = new
    write(skill_dir, doc)
    print(f"{args.lesson}: now {new}, was {old} — by {args.by} on {_today(args).isoformat()}")
    return 0


def cmd_fold(args) -> int:
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    lesson = _find(doc.get("lessons"), args.lesson, "lesson")
    if lesson.get("state") != "accepted":
        raise ValueError(f"the lesson `{args.lesson}` is `{lesson.get('state')}` — only an accepted lesson is folded "
                         "into the skill's text")
    lesson.update({"state": "folded", "folded_on": _today(args).isoformat()})
    lesson.pop("stays_unfolded", None)
    write(skill_dir, doc)
    print(f"{args.lesson}: folded on {lesson['folded_on']} — its text now lives in the skill, the bank keeps the trace")
    return 0


def cmd_keep(args) -> int:
    """Record that a person's decision keeps an accepted lesson in force from the bank without folding it: the
    lesson goes on binding every run, and the listing of lessons to fold leaves it out and names the decision. The
    decision is the record of who decided and why; the lesson only points at it."""
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    lesson = _find(doc.get("lessons"), args.lesson, "lesson")
    if lesson.get("state") != "accepted":
        raise ValueError(f"the lesson `{args.lesson}` is `{lesson.get('state')}` — only an accepted lesson is kept "
                         "unfolded")
    decision = args.decision.strip()
    if not DECISION_ID.match(decision):
        raise ValueError(f"`{decision}` is no decision id — the id the decision tool gave, e.g. sales-D7")
    lesson["stays_unfolded"] = decision
    write(skill_dir, doc)
    print(f"{args.lesson}: stays unfolded by the decision {decision} — it binds from the bank and is not listed to fold")
    return 0


def cmd_no_lesson(args) -> int:
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    case = _find(doc.get("cases"), args.case, "case")
    case["no_lesson"] = args.why.strip()
    write(skill_dir, doc)
    print(f"{args.case}: closed without a lesson")
    return 0


def cmd_reviewed(args) -> int:
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    doc["reviewed"] = _today(args).isoformat()
    write(skill_dir, doc)
    print(f"{skill_dir.name}: reviewed {doc['reviewed']}")
    return 0


def cmd_view(args) -> int:
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    person, station = station_context(skill_dir)
    print(render_binding(doc, load_labels(args.config, skill_dir), person, station, lessons_command(skill_dir)))
    return 0


def cmd_lessons(args) -> int:
    """Every lesson the bank holds, whatever its state and whomever it is for — what a new lesson is compared with
    before it is proposed. With `--others`, only the lessons for other people and stations: what to read when a
    lesson somebody else has might hold here too."""
    skill_dir = Path(args.skill)
    doc = load(skill_dir)
    lessons = [l for l in doc.get("lessons") or [] if isinstance(l, dict)]
    if args.others:
        person, station = station_context(skill_dir)
        lessons = [l for l in lessons if not binds_here(l, person, station)]
    for lesson in lessons:
        state = str(lesson.get("state"))
        if state != "proposed":
            state += f" by {lesson.get('decided_by')} on {_iso(lesson.get('decided_on'))}"
        if lesson.get("stays_unfolded"):
            state += f", stays unfolded by {lesson['stays_unfolded']}"
        print(f"- `{lesson.get('id')}` · {lesson.get('kind')} · for {scope_of(lesson)} · {state} — "
              f"{_one_line(lesson.get('lesson', ''))}")
    counts = " ".join(f"{state}={sum(1 for l in lessons if l.get('state') == state)}" for state in STATES)
    print(f"lessons={len(lessons)} {counts}")
    return 0


def cmd_pending(args) -> int:
    labels = load_labels(args.config, Path(args.skills[0]))
    cases = lessons = 0
    shown = False
    for skill in args.skills:
        doc = load(Path(skill))
        waiting = pending(doc)
        cases += len(waiting["cases"])
        lessons += len(waiting["lessons"])
        text = render_pending(doc, labels)
        if text:
            print(text)
            shown = True
    if not shown:
        print(labels["nothing_pending"])
    print(f"skills={len(args.skills)} open_cases={cases} proposed_lessons={lessons}")
    return 0


SLASH = re.compile(r"\s*/([a-z0-9][a-z0-9_-]*)(?:\s|$)")


def _hook_skill(event: dict) -> str | None:
    """The skill a hook event starts: the Skill tool's argument, or the name a prompt opens with (`/<skill> …`)."""
    name = event.get("hook_event_name")
    if name in ("PreToolUse", "PostToolUse") and event.get("tool_name") == "Skill":
        skill = (event.get("tool_input") or {}).get("skill")
        return skill if isinstance(skill, str) else None
    if name == "UserPromptSubmit":
        match = SLASH.match(event.get("prompt") or "")
        return match.group(1) if match else None
    return None


def _hook_folder(root: Path, skill: str) -> Path | None:
    """The folder of a skill by name: the editors' link the harness itself loads it from, else the foundation's."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", skill):
        return None                     # a plugin's skill (`plugin:skill`) keeps no bank here
    for folder in (root / ".claude" / "skills" / skill, foundation_source(root) / skill):
        if (folder / "SKILL.md").is_file():
            return folder
    return None


def _hook_read_folder(event: dict, cwd: Path) -> Path | None:
    """The folder of a skill whose `SKILL.md` a hook event reads: an agent that opens a skill by reading its file —
    a role routing to skills, a subagent — starts it as surely as the Skill tool does. None for any other event."""
    if event.get("hook_event_name") != "PostToolUse" or event.get("tool_name") != "Read":
        return None
    path = (event.get("tool_input") or {}).get("file_path")
    if not isinstance(path, str) or not path:
        return None
    file = Path(path)
    if file.name != "SKILL.md":
        return None
    folder = (file if file.is_absolute() else cwd / file).parent
    return folder if (folder / "SKILL.md").is_file() else None


def cmd_hook(args) -> int:
    """Read one hook event on standard input; when it starts a skill that has accepted lessons — the Skill tool, a
    prompt opening with `/<skill>`, or the Read tool on the skill's `SKILL.md` — print what `view` prints on this
    station — the lessons for everyone, for its person and for itself, and the count of the others — as the context
    the harness adds to the run. The lessons then reach the run whether or not it runs `view` itself — a step an
    agent can skip. Silent for every other event, and never fails the hook: a hook that breaks stops work that has
    nothing to do with lessons."""
    try:
        event = json.loads(sys.stdin.read() or "{}")
        if not isinstance(event, dict):
            return 0
        cwd = Path(event.get("cwd") or Path.cwd())
        folder = _hook_read_folder(event, cwd)
        skill = None if folder is not None else _hook_skill(event)
        if folder is None and not skill:
            return 0
        root = _toplevel(cwd) or cwd.resolve()
        if folder is None:
            folder = _hook_folder(root, skill)
        if folder is None or not bank_path(folder).is_file():
            return 0
        doc = load(folder)
        if not binding(doc):
            return 0
        person, station = station_context(root)
        text = render_binding(doc, load_labels(None, folder), person, station, lessons_command(folder, root))
    except Exception:  # noqa: BLE001 — a hook never breaks the session over a bank
        return 0
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event.get("hook_event_name"),
                                             "additionalContext": text}}, ensure_ascii=False))
    return 0


def cmd_where(args) -> int:
    print(bank_path(Path(args.skill)))
    return 0


def cmd_check(args) -> int:
    failed = False
    for skill in args.skills:
        skill_dir = Path(skill)
        try:
            errors, warnings = check(load(skill_dir), skill_dir.resolve().name)
            stray_errors, stray_warnings = stray_banks(skill_dir)
            errors, warnings = errors + stray_errors, warnings + stray_warnings
        except BankError as exc:
            errors, warnings = [str(exc)], []
        for message in errors:
            print(f"ERROR  {bank_path(skill_dir)}  {message}")
        for message in warnings:
            print(f"WARN   {bank_path(skill_dir)}  {message}")
        failed = failed or bool(errors)
    return 1 if failed else 0


def case_epilog() -> str:
    """The closed list of signals with their meaning, from this script's own constant, and an example — printed by
    `case --help` beside the limits of its texts, so the contract is read before the call and not learned from a
    refusal (a client's onboarding of 29.10–1.11 met `correction`, which is no signal, and a `what` past its limit)."""
    width = max(map(len, SIGNALS))
    lines = ["Signals — the closed list; a run that simply went through is not a case:"]
    lines += [f"  {name:<{width}}  {meaning}" for name, meaning in SIGNALS.items()]
    lines += ["", "Example:",
              "  lesson_bank.py case <skill folder> --signal overridden \\",
              "    --what \"The person kept the draft and corrected its date.\" --evidence session:<id>"]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, func, help_text: str, *, skill: bool = True, **extra):
        p = sub.add_parser(name, help=help_text, **extra)
        if skill:
            p.add_argument("skill", help="the skill's folder")
        p.set_defaults(func=func)
        return p

    add("init", cmd_init, "create an empty bank beside SKILL.md — for a foundation skill, say where its bank will lie")
    add("hook", cmd_hook, "for the harness's hooks: a starting skill's accepted lessons as added context",
        skill=False)
    add("where", cmd_where, "the path of the skill's bank — beside SKILL.md, or lessons/<skill>.yaml for a foundation skill")

    p = add("case", cmd_case, "record one case — a run that went wrong or was overruled",
            epilog=case_epilog(), formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--signal", required=True, choices=sorted(SIGNALS), help="what made the run a case — the list below")
    p.add_argument("--what", required=True, help="one to three sentences: what was asked, what the skill did, what happened "
                                                 f"instead — at most {LIMITS['what']} characters")
    p.add_argument("--evidence", required=True, action="append",
                   help=f"a pointer to the trace, at most {LIMITS['evidence']} characters; repeatable")
    p.add_argument("--by", default="agent", help="who records it: `agent`, `human:<id>`, a process (default: agent)")
    p.add_argument("--who", help="the station's person, for the case id (default: the station file, else `station`)")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")

    p = add("propose", cmd_propose, "propose a lesson distilled from one or more cases; prints it in the review format")
    p.add_argument("--id", required=True, help="kebab-case, never reused")
    p.add_argument("--kind", required=True, choices=KINDS)
    p.add_argument("--observed", required=True)
    p.add_argument("--lesson", required=True)
    p.add_argument("--applies-to", required=True, dest="applies_to")
    p.add_argument("--does-not-apply-to", required=True, dest="does_not_apply_to")
    p.add_argument("--loosens", required=True,
                   help="what the skill would skip or stop checking under this lesson — or `nothing`")
    p.add_argument("--reason", help="an exclusion only: why the case is deliberately not handled")
    p.add_argument("--case", required=True, action="append", help="a case id; repeatable")
    p.add_argument("--for", dest="scope", default=EVERYONE,
                   help="whom the lesson is for: `everyone` (default), `person:<id>` or `station:<name>`")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.add_argument("--config", help="the configuration that carries `labels` (default: tools/skills/config.yaml of the repository)")

    p = add("add-case", cmd_add_case, "cite one more case in a lesson already in the bank")
    p.add_argument("lesson")
    p.add_argument("case")

    p = add("decide", cmd_decide, "record a person's decision on a lesson")
    p.add_argument("lesson")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--accept", action="store_true")
    group.add_argument("--reject", action="store_true")
    p.add_argument("--by", required=True, help="human:<id> — the person who decided")
    p.add_argument("--words", required=True, help="what the person said, as they said it")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")

    p = add("rescope", cmd_rescope, "change whom a lesson is for — a person's decision, kept in the lesson's history")
    p.add_argument("lesson")
    p.add_argument("--for", dest="scope", required=True,
                   help="the new scope: `everyone`, `person:<id>` or `station:<name>`")
    p.add_argument("--by", required=True, help="human:<id> — the person who decided")
    p.add_argument("--words", required=True, help="what the person said, as they said it")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")

    p = add("fold", cmd_fold, "mark an accepted lesson as folded into the skill's own text")
    p.add_argument("lesson")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")

    p = add("keep", cmd_keep, "record the decision that keeps an accepted lesson in force unfolded")
    p.add_argument("lesson")
    p.add_argument("--decision", required=True, help="the decision's id, e.g. sales-D7")

    p = add("no-lesson", cmd_no_lesson, "close a case that teaches nothing, with the reason")
    p.add_argument("case")
    p.add_argument("--why", required=True)

    p = add("reviewed", cmd_reviewed, "record that a person went through what was pending")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")

    p = add("view", cmd_view, "the lessons that bind a run of this skill on this station, by whom they are for")
    p.add_argument("--config", help="the configuration that carries `labels` (default: tools/skills/config.yaml of the repository)")

    p = add("lessons", cmd_lessons, "every lesson of the bank on one line each, with its scope — refused and folded "
                                    "ones included")
    p.add_argument("--others", action="store_true",
                   help="only the lessons for other people and stations — those that do not bind a run here")

    p = add("pending", cmd_pending, "open cases and proposals, in the review format, with counts", skill=False)
    p.add_argument("skills", nargs="+", help="skill folders")
    p.add_argument("--config", help="the configuration that carries `labels` (default: tools/skills/config.yaml of the repository)")

    p = add("check", cmd_check, "check the bank of each skill folder", skill=False)
    p.add_argument("skills", nargs="+", help="skill folders")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BankError as exc:
        print(f"lesson_bank.py: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"lesson_bank.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
