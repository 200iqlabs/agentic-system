"""The measure of this change: how many commits still change a catalog by hand.

Counted from git history alone. A commit counts when it is not a merge and not automatic (a
close pass, the events ledger, the session register, OS tasks — told apart by the scope of its
subject). Of those, it reports the commits that touch any `catalog.md` and, narrower, the
commits that change a catalog's hand-written part — the text outside the AUTO-CATALOG sections,
or the whole catalog while it had none. A section the pre-commit hook recomputed is therefore
not a change by hand: before the change every catalog edit was manual, after it only the
structure should be.

    tools/py tools/catalog/catalog.py measure --since 2026-09-12 --until 2026-10-12
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

# Scopes whose commits a script writes, not a person or an agent at work.
AUTO_SCOPES = frozenset({"events"})
AUTO_MEMBER = "zamkniecie"
_SUBJECT = re.compile(r"^[A-Za-z]+\(([^)]*)\)")
_START = "<!-- AUTO-CATALOG:START"
_END = "<!-- AUTO-CATALOG:END"


def automatic(subject: str) -> bool:
    m = _SUBJECT.match(subject)
    if not m:
        return False
    members = [p.strip() for p in m.group(1).split(",")]
    return AUTO_MEMBER in members or members[0] in AUTO_SCOPES


def hand_part(text: str) -> str:
    """The catalog without what its generated sections hold (the marker lines stay)."""
    out, inside = [], False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(_START):
            inside = True
            out.append(line)
        elif stripped.startswith(_END):
            inside = False
            out.append(line)
        elif not inside:
            out.append(line)
    return "\n".join(out)


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    if done.returncode != 0:
        raise RuntimeError(f"git {args[0]}: {(done.stderr or '').strip()}")
    return done.stdout


def _blob(root: Path, ref: str, path: str) -> str:
    done = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    return done.stdout if done.returncode == 0 else ""


def measure(root: Path, since: str, until: str, ref: str = "HEAD") -> dict:
    log = _git(root, "log", "--no-merges", f"--since={since}", f"--until={until}", "--format=%H%x1f%s", ref, "--")
    counted = skipped = touching = by_hand = 0
    for line in log.splitlines():
        if "\x1f" not in line:
            continue
        sha, subject = line.split("\x1f", 1)
        if automatic(subject):
            skipped += 1
            continue
        counted += 1
        names = _git(root, "diff-tree", "--no-commit-id", "-r", "--name-only", "--root", "-z", sha).split("\0")
        catalogs = [n for n in names if n == "catalog.md" or n.endswith("/catalog.md")]
        if not catalogs:
            continue
        touching += 1
        if any(hand_part(_blob(root, f"{sha}^", n)) != hand_part(_blob(root, sha, n)) for n in catalogs):
            by_hand += 1

    def share(n: int) -> float | None:
        return round(100 * n / counted, 1) if counted else None

    return {"since": since, "until": until, "ref": ref, "skipped_automatic": skipped, "commits": counted,
            "touching_catalog": touching, "touching_share": share(touching),
            "by_hand": by_hand, "by_hand_share": share(by_hand)}


def report(result: dict) -> str:
    def pct(x):
        return "—" if x is None else f"{x} %"
    return "\n".join([
        f"Commity zmieniające catalog.md — okno {result['since']} – {result['until']} ({result['ref']})",
        f"- liczone commity (bez scaleń i bez {result['skipped_automatic']} automatycznych): {result['commits']}",
        f"- dotykające catalog.md: {result['touching_catalog']} ({pct(result['touching_share'])})",
        f"- zmieniające część ręczną katalogu: {result['by_hand']} ({pct(result['by_hand_share'])})",
    ])
