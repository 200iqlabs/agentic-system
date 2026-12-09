#!/usr/bin/env python3
"""
The settings guard — a change to the hooks of a settings file takes effect from the next session.

The harness reads its settings files again when one changes during a session, and a change to
the hooks reaches the running session at once (measured on Claude Code 2.1.285, 2026-10-06).
So a process that rewrites `.claude/settings.json` — another session building the block, a script,
an agent with a write tool — can take a hook that guards the work away from a session already running.

This script closes that for the hooks only. At the start of a session it notes what the hooks
of each settings file the harness reads were (`snapshot`, a SessionStart hook); when a settings
file changes during the session (`check`, a ConfigChange hook) it compares the file's hooks —
`hooks` and `disableAllHooks` — with that note, and refuses the change (exit 2) when they
differ. The harness then keeps the settings it had (https://code.claude.com/docs/en/hooks →
ConfigChange); the new hooks apply to the next session. Every other key — permissions, the
servers of `.mcp.json`, the model — passes and applies at once, so a rule the harness writes
after "don't ask again" is not touched. Managed policy settings cannot be refused by any hook,
and this script does not try.

    config_guard.py snapshot     read the SessionStart hook's input; note the hooks of each file
    config_guard.py check        read the ConfigChange hook's input; exit 2 when the hooks of
                                 the changed file differ from the note

A missing note — the guard was wired in mid-session, or the note could not be written — lets
the change through: a guard that cannot tell must not stop a session's settings for good. It
writes nothing but its note, in the system's temporary folder, one file per session, and asks
nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

HOOK_KEYS = ("hooks", "disableAllHooks")
SOURCES = ("user_settings", "project_settings", "local_settings")
SESSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
NOTES = Path(tempfile.gettempdir()) / "claude-settings-guard"


def settings_files(event: dict) -> list[Path]:
    """The settings files of the session whose hooks the guard holds: the project's shared and
    local ones, and the user's."""
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".")
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    user = Path(config) if config else Path.home() / ".claude"
    return [project / ".claude" / "settings.json", project / ".claude" / "settings.local.json",
            user / "settings.json"]


def hook_keys(path: Path) -> str | None:
    """The hook keys of a settings file as a canonical text; `{}` for a file that is absent, None for
    one that cannot be read as JSON."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "{}"
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return json.dumps({k: data[k] for k in HOOK_KEYS if k in data}, sort_keys=True)


def key(path: Path) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def note_path(session: str) -> Path:
    return NOTES / f"{hashlib.sha256(session.encode()).hexdigest()[:24]}.json"


def snapshot(event: dict) -> int:
    session = str(event.get("session_id") or "")
    if not SESSION.match(session):
        return 0
    note = {key(p): hook_keys(p) for p in settings_files(event)}
    try:
        NOTES.mkdir(parents=True, exist_ok=True)
        note_path(session).write_text(json.dumps(note), encoding="utf-8")
    except OSError:
        pass
    return 0


def check(event: dict) -> int:
    if event.get("source") not in SOURCES:
        return 0                      # skills, managed policy: not the guard's
    session = str(event.get("session_id") or "")
    raw = str(event.get("file_path") or "")
    if not SESSION.match(session) or not raw:
        return 0
    try:
        note = json.loads(note_path(session).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0                      # no note: the guard cannot tell, so it does not stop
    path = Path(raw)
    before = note.get(key(path))
    if key(path) not in note:
        before = "{}"                 # a file the session did not start with had no hooks
    now = hook_keys(path)
    if before is None or now == before:
        return 0
    sys.stderr.write(
        f"settings guard: the hooks of {path.name} changed during this session — a change of hooks "
        "(`hooks`, `disableAllHooks`) takes effect from the next session; this one keeps the hooks it "
        "started with. Other settings are not held back.\n")
    return 2


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1 or argv[0] not in ("snapshot", "check"):
        print("config_guard.py: usage: config_guard.py snapshot|check (the hook's input on stdin)",
              file=sys.stderr)
        return 0                      # a broken wiring must not stop every session's settings
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    try:
        return snapshot(event) if argv[0] == "snapshot" else check(event)
    except Exception:  # noqa: BLE001 — a fault of the guard never stops a session's settings
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
