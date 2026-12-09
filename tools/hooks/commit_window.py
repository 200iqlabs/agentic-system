"""The cold path of the commit-message window: its thresholds and the station's problem journal.

tools/hooks/commit-window.sh calls this only when the window is taken or something went wrong,
so a commit that does not wait never starts Python — on Windows that costs hundreds of
milliseconds per call. What the window is and why: the header of commit-window.sh.

    tools/py tools/hooks/commit_window.py thresholds            "<stale> <wait> <grace>" on one line
    tools/py tools/hooks/commit_window.py note <event> <detail>  one entry in the journal; exit 0
    tools/py tools/hooks/commit_window.py problems [--since T] [--json]
                                                                the journal, oldest first

The journal lives in the station's state directory (tools/state → state_dir()), under
`commit-window/problems.jsonl`: an abandoned lock taken over (`stale-taken`), a commit that went
on without the lock after waiting (`wait-timeout`), a station whose commit-msg hook would not
release the lock (`not-wired`), thresholds that could not be read (`no-thresholds`), and a
commit refused because its message was swapped while its hook ran (`swap-refused`). One entry
per change: the same event with the same detail right after itself is not written again.

The weekly workaround review reads the journal (the review lists what came
after the last review, and the heartbeat signal of the window counts
it): one ritual for what did not work as designed, not two.

The station's state directory is keyed by the repository's root, which is `--root` (before or
after the command), else the git root of the working directory — never the folder this file
lies in: a hook may run a copy of it taken out of the git index, from a temporary directory,
and a journal keyed by that directory is one the review never reads.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _checkout_of(path: Path) -> Path | None:
    """The checkout this file lies in: the nearest folder above it with `.git`."""
    return next((folder for folder in path.parents if (folder / ".git").exists()), None)


# This file is the foundation's and goes to the template (task on foundation tools in the template),
# so it assumes nothing of its own depth: the repository's root is the checkout it lies in, the shared values
# lie in tools/hooks/deployment.yaml from that root in either layout, and another foundation tool lies beside
# this file's folder, in the root's tools/ or in tools/ — the first that holds it.
ROOT = _checkout_of(HERE) or HERE.parents[1]
HOOKS_DIR = ROOT / "tools" / "hooks"


def foundation_tool(rel: str) -> Path:
    candidates = [home / rel for home in dict.fromkeys((HERE.parent, ROOT / "tools", ROOT / "tools"))]
    return next((path for path in candidates if path.exists()), candidates[0])


DEPLOYMENT_MODULE = foundation_tool("deployment/deployment.py")
STATE_MODULE = foundation_tool("state/patch.py")
JOURNAL = Path("commit-window") / "problems.jsonl"
EVENTS = ("stale-taken", "wait-timeout", "not-wired", "no-thresholds", "swap-refused")
THRESHOLDS = (("stale_seconds", "COMMIT_WINDOW_STALE_SECONDS"),
              ("wait_seconds", "COMMIT_WINDOW_WAIT_SECONDS"),
              ("grace_seconds", "COMMIT_WINDOW_GRACE_SECONDS"))


def load(path: Path, name: str):
    """Import a repository script by its path."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up by name
    spec.loader.exec_module(module)
    return module


def thresholds() -> list[str]:
    deployment = load(DEPLOYMENT_MODULE, "commit_window_deployment")
    values = [deployment.resolve(HOOKS_DIR, key, env) for key, env in THRESHOLDS]
    stale, wait = int(values[0]), int(values[1])
    float(values[2])
    if wait <= stale:
        raise ValueError(f"wait_seconds ({wait}) must be greater than stale_seconds ({stale})")
    return values


def default_root() -> Path:
    """The repository's root when none is given: the git root of the working directory, else the
    working directory itself."""
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
        if out:
            return Path(out).resolve()
    except (OSError, subprocess.CalledProcessError):
        pass
    return Path.cwd().resolve()


def journal_path(root: Path | None = None) -> Path:
    root = default_root() if root is None else root
    return load(STATE_MODULE, "commit_window_state").state_dir(None, root=root) / JOURNAL


def note(event: str, detail: str, path: Path | None = None, root: Path | None = None) -> bool:
    """Append one entry unless the last one is the same; True when it was written."""
    path = path or journal_path(root)
    entry = {"at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
             "event": event, "detail": " ".join(detail.split())[:300]}
    last = None
    if path.exists():
        lines = path.read_text(encoding="utf-8").strip().splitlines()
        last = json.loads(lines[-1]) if lines else None
    if last and last.get("event") == event and last.get("detail") == entry["detail"]:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return True


def entries(path: Path, since: datetime | None = None) -> list[dict]:
    """The journal's entries, oldest first; with `since`, only those after that moment."""
    found = []
    if not path.exists():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
            at = datetime.fromisoformat(e["at"])
        except (ValueError, KeyError, TypeError):
            continue
        if since is None or at > since:
            found.append(e)
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", help="the repository's root (default: the git root of the working directory)")
    after = argparse.ArgumentParser(add_help=False)           # `--root` may also follow the command
    after.add_argument("--root", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("thresholds", parents=[after], help="print the three thresholds on one line")
    p = sub.add_parser("note", parents=[after], help="append one entry to the station's problem journal")
    p.add_argument("event", choices=EVENTS)
    p.add_argument("detail", nargs="?", default="")
    p = sub.add_parser("problems", parents=[after], help="print the station's problem journal")
    p.add_argument("--since", help="only entries after this ISO 8601 moment (with its UTC offset)")
    p.add_argument("--json", action="store_true", help="a JSON list, for a script")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else None

    if args.command == "thresholds":
        try:
            print(" ".join(thresholds()))
        except Exception as exc:  # noqa: BLE001 — the hook goes on without the lock and says so
            print(f"commit_window: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "note":
        try:
            note(args.event, args.detail, root=root)
        except Exception as exc:  # noqa: BLE001 — called from a hook: never fail the commit
            print(f"commit_window: could not write the journal: {exc}", file=sys.stderr)
        return 0
    since = datetime.fromisoformat(args.since) if args.since else None
    if since is not None and since.tzinfo is None:
        since = since.astimezone()
    path = journal_path(root)
    found = entries(path, since)
    if args.json:
        print(json.dumps(found, ensure_ascii=False))
        return 0
    if not found:
        print(f"commit_window: no problems recorded on this station ({path})")
        return 0
    for e in found:
        print(f"{e.get('at', '?')}  {e.get('event', '?'):<14} {e.get('detail', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
