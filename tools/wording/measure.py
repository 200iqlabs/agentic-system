#!/usr/bin/env python3
"""How often an agent's reply to a person still holds git's words — counted from transcripts.

Measure `git-words-to-people` of the measures register. Data: this repository's main-session
transcripts (subagent transcripts are not read). A reply is an assistant text block of a session
that has at least one genuine user message; a hit is a reply holding a `term` word of
`tools/wording/glossary.yaml` outside inline code, fenced code and quoted spans. A session in
which the person's own message holds such a word is excluded (the rules core's exception path:
the person speaks git's terms). Prints one JSON object — the reading contract of the registers.
What it counts and why: tools/wording/README.md -> Pomiar.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MEASURE_ID = "git-words-to-people"

# Text that opens a "user" entry which is not the person's: hooks, harness and tool injections.
INJECTED = ("<task-notification", "<local-command", "<system-reminder", "<command-name", "<command-message",
            "<bash-", "<artifact-content", "[Request interrupted", "This session is being continued",
            "Another Claude session", "Caveat:")

FENCE = re.compile(r"(```|~~~).*?(\1|\Z)", re.S)
INLINE = re.compile(r"`[^`\n]*`")
QUOTED = re.compile(r"„[^”\n]*”|“[^”\n]*”|\"[^\"\n]*\"")


def load_terms(path: Path) -> list[str]:
    import yaml
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    out: list[str] = []
    for record in data.get("terms") or []:
        out += [str(t) for t in record.get("term") or []]
    return sorted(set(out), key=len, reverse=True)


def compile_terms(terms: list[str]) -> list[tuple[str, re.Pattern]]:
    return [(t, re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)", re.I)) for t in terms]


def visible(text: str) -> str:
    """The text with fenced code, inline code and quoted spans removed."""
    for pattern in (FENCE, INLINE, QUOTED):
        text = pattern.sub(" ", text)
    return text


def hits_in(text: str, patterns: list[tuple[str, re.Pattern]]) -> list[str]:
    shown = visible(text)
    return [term for term, pattern in patterns if pattern.search(shown)]


def entry_day(row: dict) -> date | None:
    stamp = row.get("timestamp")
    if not isinstance(stamp, str):
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().date()
    except ValueError:
        return None


def person_texts(row: dict) -> list[str]:
    """The text blocks of a genuine user entry, [] for a tool result or an injection."""
    if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain"):
        return []
    content = (row.get("message") or {}).get("content")
    if isinstance(content, str):
        blocks = [content]
    elif isinstance(content, list):
        blocks = [b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text"]
    else:
        return []
    return [b for b in blocks if b.strip() and not b.lstrip().startswith(INJECTED)]


def read_session(path: Path) -> tuple[list[str], list[tuple[date, str]]]:
    """(genuine user texts of the whole file, (day, text) of every assistant text block)."""
    users: list[str] = []
    replies: list[tuple[date, str]] = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            users += person_texts(row)
            if row.get("type") == "assistant" and not row.get("isSidechain"):
                day = entry_day(row)
                for block in (row.get("message") or {}).get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "text" and day:
                        replies.append((day, block.get("text") or ""))
    return users, replies


def measure(files: list[Path], patterns: list[tuple[str, re.Pattern]], since: date, until: date) -> dict:
    seen = excluded = replies = hits = 0
    words: collections.Counter = collections.Counter()
    for path in files:
        users, blocks = read_session(path)
        blocks = [text for day, text in blocks if since <= day <= until]
        if not blocks:
            continue
        seen += 1
        if not users:
            continue
        if any(hits_in(u, patterns) for u in users):
            excluded += 1
            continue
        for text in blocks:
            replies += 1
            found = hits_in(text, patterns)
            if found:
                hits += 1
                words.update(found)
    if replies:
        value, reason = round(hits / replies, 3), None
    else:
        value, reason = None, "no replies to a person in the window (no included session with an assistant text block)"
    return {MEASURE_ID: {"value": value, "reason": reason},
            "details": {"since": since.isoformat(), "until": until.isoformat(), "sessions_seen": seen,
                        "sessions_excluded": excluded, "replies": replies, "hits": hits,
                        "top_words": [[w, n] for w, n in words.most_common(10)]}}


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    today = date.today()
    parser.add_argument("--since", type=date.fromisoformat, default=today - timedelta(days=7))
    parser.add_argument("--until", type=date.fromisoformat, default=today)
    parser.add_argument("--root", default=str(ROOT), help="repository root (default: two levels above this file)")
    parser.add_argument("--dir", action="append", help="transcript folder (repeatable; default: this repository's)")
    parser.add_argument("--glossary", help="glossary file (default: glossary.yaml beside this script)")
    args = parser.parse_args(argv)

    sys.path.insert(0, str(ROOT / "tools" / "sessions"))
    import transcripts
    dirs = [Path(d) for d in args.dir] if args.dir else transcripts.repo_dirs(Path(args.root))
    files = transcripts.transcripts_in(dirs)  # top level only: subagent transcripts lie deeper
    glossary = Path(args.glossary) if args.glossary else Path(__file__).with_name("glossary.yaml")
    patterns = compile_terms(load_terms(glossary))
    print(json.dumps(measure(files, patterns, args.since, args.until), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
