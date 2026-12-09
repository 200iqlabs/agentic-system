#!/usr/bin/env python3
"""
Does the harness on this station run the hooks of a settings file? — a probe, for Claude Code.

A settings file the harness rejects is switched off whole and without a word: no hook of it
runs, and a session looks like any other. What makes it reject a file is not only what its
published types say (README.md -> "What the harness accepts"), so the shape the settings tool
writes is measured, not assumed — here, and again after every upgrade of the harness.

    probe.py                    the settings file as `settings.py build` would write it now
    probe.py --file PATH        any settings file — to try a shape before relying on it

The probe copies the file into a throwaway directory, adds one hook group at the end of
`SessionStart` that leaves a file behind, and starts `claude -p` there with the API address
pointed at a closed local port: the session-start hooks run, the request fails at once, no
model is called and nothing is spent. The file left behind is the answer.

The harness is started as a stranger to this station: a throwaway configuration directory, a
key that is not one, and none of the variables a running session hands to its children. So the
probe runs no hook of the user's own, starts no connector, cannot reach a model by another
route, and leaves nothing in the user's configuration directory — its transcripts go with the
throwaway one. Before the file under test, the same start is made with a minimal file that
holds the probe hook alone: a station where that one does not run cannot say anything about
any file, and the probe says so instead of calling the file rejected.

    exit 0   accepted — the probe hook ran in every run
    exit 1   rejected — it ran in none (or only in some: said, and counted as rejected)
    exit 2   cannot tell — no `claude` on PATH, the control start ran no hook, or the file
             could not be read or built

The hooks the file itself declares run too, in the throwaway directory, where the scripts
they name do not exist — they fail there and touch nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEFT_BEHIND = "probe-hook-ran.txt"
DEAD_ADDRESS = "http://127.0.0.1:9"
PROBE_GROUP = {"hooks": [{
    "type": "command",
    "command": 'echo ran > "${CLAUDE_PROJECT_DIR:-.}/' + LEFT_BEHIND + '"',
    "timeout": 5,
}]}
CONTROL = {"hooks": {"SessionStart": [PROBE_GROUP]}}


def built(args) -> str:
    command = [sys.executable, str(HERE / "settings.py"), "build", "--stdout", "--force"]
    if args.config:
        command += ["--config", args.config]
    if args.root:
        command += ["--root", args.root]
    proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if proc.returncode != 0:
        raise ValueError((proc.stderr or proc.stdout).strip() or "settings.py build failed")
    return proc.stdout


def stranger_env(config_dir: Path) -> dict:
    """The environment of a harness that knows nothing of this station or of a running session."""
    env = {name: value for name, value in os.environ.items()
           if not name.upper().startswith(("CLAUDE", "ANTHROPIC_"))}
    env.update(CLAUDE_CONFIG_DIR=str(config_dir), ANTHROPIC_BASE_URL=DEAD_ADDRESS,
               ANTHROPIC_API_KEY="probe-not-a-key", CLAUDE_CODE_MAX_RETRIES="0")
    return env


def one_run(claude: str, settings: dict, timeout: int) -> bool:
    with tempfile.TemporaryDirectory(prefix="settings-probe-") as tmp:
        root = Path(tmp).resolve() / "project"
        config_dir = Path(tmp).resolve() / "config"
        (root / ".claude").mkdir(parents=True)
        config_dir.mkdir()
        (root / ".claude" / "settings.json").write_text(
            json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        try:
            subprocess.run([claude, "-p", "probe", "--max-turns", "1"], cwd=root,
                           env=stranger_env(config_dir), capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=timeout)
        except (subprocess.TimeoutExpired, OSError):
            pass
        return (root / LEFT_BEHIND).exists()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Does Claude Code on this station run the hooks of a settings file?")
    ap.add_argument("--file", help="a settings file to try (default: what `build` would write)")
    ap.add_argument("--config", help="passed to settings.py build")
    ap.add_argument("--root", help="passed to settings.py build")
    ap.add_argument("--runs", type=int, default=2, help="how many times to start the harness")
    ap.add_argument("--timeout", type=int, default=60, help="seconds to wait for one start")
    args = ap.parse_args(argv)
    if args.runs < 1:
        ap.error("--runs must be at least 1")

    claude = shutil.which("claude")
    if claude is None:
        print("cannot tell: no `claude` on PATH", file=sys.stderr)
        return 2
    try:
        text = Path(args.file).read_text(encoding="utf-8") if args.file else built(args)
        settings = json.loads(text)
        if not isinstance(settings, dict):
            raise ValueError("the settings file is not a JSON object")
        hooks = settings.setdefault("hooks", {})
        hooks["SessionStart"] = list(hooks.get("SessionStart") or []) + [PROBE_GROUP]
    except (OSError, ValueError, AttributeError) as exc:
        print(f"cannot tell: {exc}", file=sys.stderr)
        return 2

    version = subprocess.run([claude, "--version"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout.strip()
    if not one_run(claude, CONTROL, args.timeout):
        print(f"cannot tell: started with a minimal settings file, the harness ran no hook at "
              f"all ({version}) — it did not start, or hooks are switched off on this station. "
              "Nothing can be said about any file until that one runs.", file=sys.stderr)
        return 2

    ran = sum(one_run(claude, settings, args.timeout) for _ in range(args.runs))
    what = args.file or "the file `build` would write"
    if ran == args.runs:
        print(f"accepted: {what} — the probe hook ran in {ran} of {args.runs} starts ({version})")
        return 0
    print(f"rejected: {what} — the probe hook ran in {ran} of {args.runs} starts, and in the "
          f"control start with a minimal file ({version}). A file the harness rejects runs "
          "none of its hooks, and says nothing.")
    return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
