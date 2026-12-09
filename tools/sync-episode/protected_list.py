"""The protected list of the exchange of changes — the paths a stopped synchronisation never settles on its own.

The episode (`episode.py`, class `Guard`) asks this module whether a path may be written while it finishes a stopped
synchronisation: code and settings, the rules core and every rule file, skills and their lesson banks, the
registry of people. A protected path is left to a person; a lesson bank or a rule store that is protected only
because it is one is merged by keeping both sides (`Guard.only_a_lesson_bank`, `Guard.only_a_rule_store`, which find
the entries below by their text). Paths holding keys are never read.

The list has one home, this file. Patterns are `/`-separated;
`**` stands for any number of whole segments, `*`, `?` and `[…]` match within one segment.
"""

from __future__ import annotations

import functools
import os
import re
from dataclasses import dataclass
from pathlib import Path

OUTSIDE_TARGET = "outside"
SIGNATURE_BYTES = 4096

CONFIG = {
    "protected_paths": [
        "tools/**",
        "skills/**",
        "company/skills/**",
        "company/tools/**",
        "company/extensions/**",
        "departments/*/skills/**",
        "departments/*/tools/**",
        "departments/*/extensions/**",
        "departments/*/.template/**",
        ".claude/**",
        ".github/**",
        ".cursor/**",
        ".agents/**",
        ".githooks/**",
        ".mcp.json",
        "AGENTS.md",
        "CLAUDE.md",
        "CLAUDE.local.md",
        "company/RULES.md",
        "FOUNDATION.md",
        "IDENTITY.md",
        "**/AGENTS.md",
        "**/CLAUDE.md",
        "**/rules.yaml",
        "**/box.yaml",
        "events/**",
        "lessons/**",
        "**/lessons.yaml",
        "company/people.yaml",
        ".git/**",
    ],
    # Files that declare their contract by a signature in their first bytes — protected wherever they lie.
    "protected_declarations": [
        {"files": "**/*.yaml", "signature": "^schema:\\s*[\"']?rule-store/"},
        {"files": "**/*.yml", "signature": "^schema:\\s*[\"']?rule-store/"},
        {"files": "**/*.yaml", "signature": "^schema:[ \\t]*[\"']?lesson-bank/"},
    ],
    "secret_paths": ["**/.env", "**/.env.local", "**/.env.*.local", "**/*.key", "**/.secrets/**"],
}


class ConfigError(RuntimeError):
    pass


@dataclass
class Context:
    root: Path
    config: dict
    layout: object = None

    def __post_init__(self):
        self.root = Path(os.path.realpath(self.root))


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    rule: str
    target: str


def read_config(path=None) -> dict:
    """The built-in list; `path` is accepted for the caller's sake and not read."""
    return {k: list(v) for k, v in CONFIG.items()}


def load_layout(root=None, schema=None):
    return None


def _segment_regex(segment: str) -> str:
    out, i = "", 0
    while i < len(segment):
        char = segment[i]
        if char == "*":
            out += "[^/]*"
        elif char == "?":
            out += "[^/]"
        elif char == "[" and segment.find("]", i + 1) > 0:
            end = segment.find("]", i + 1)
            body = segment[i + 1:end]
            negate = body.startswith("!")
            body = body[1:] if negate else body
            out += "[" + ("^/" if negate else "") + "".join(c if c == "-" else re.escape(c) for c in body) + "]"
            i = end
        else:
            out += re.escape(char)
        i += 1
    return out


@functools.lru_cache(maxsize=None)
def _pattern(pattern: str) -> re.Pattern:
    parts = [x for x in pattern.split("/") if x]
    body = "".join("(?:[^/]+/)*" if part == "**" else _segment_regex(part) + "/" for part in parts)
    return re.compile("^" + body + "$", re.S)


def glob_match(pattern: str, path: str) -> bool:
    return _pattern(pattern).match("".join(s + "/" for s in path.split("/") if s)) is not None


def _relative(path: Path, ctx: Context) -> str | None:
    try:
        out = path.relative_to(ctx.root).as_posix()
    except ValueError:
        return None
    return "" if out == "." else out


def _head(path: Path) -> str:
    try:
        with open(path, "rb") as fh:
            return fh.read(SIGNATURE_BYTES).decode("utf-8", "replace")
    except OSError:
        return ""


def _protected(rel: str, real: Path, ctx: Context, incoming: str | None) -> bool:
    if any(glob_match(p, rel) for p in ctx.config.get("protected_paths") or []):
        return True
    head = None
    for entry in ctx.config.get("protected_declarations") or []:
        if not glob_match(entry["files"], rel):
            continue
        signature = re.compile(entry["signature"], re.M)
        if incoming and signature.search(incoming[:SIGNATURE_BYTES]):
            return True
        head = _head(real) if head is None else head
        if head and signature.search(head):
            return True
    return False


def _paths(raw: str, ctx: Context) -> tuple[Path, str | None]:
    path = Path(os.path.expanduser(raw))
    if not path.is_absolute():
        path = ctx.root / path
    real = Path(os.path.realpath(os.path.normpath(str(path))))
    return real, _relative(real, ctx)


def write_verdict(tool_input: dict, ctx: Context) -> Verdict:
    """Not allowed for a path the list protects or one outside the repository; allowed for any other path in it."""
    real, rel = _paths(str(tool_input.get("file_path") or ""), ctx)
    if not rel:
        return Verdict(False, "outside-the-repository", OUTSIDE_TARGET)
    incoming = tool_input.get("content") if isinstance(tool_input.get("content"), str) else None
    if _protected(rel, real, ctx, incoming):
        return Verdict(False, "protected-path", rel)
    return Verdict(True, "write", rel)


def read_verdict(tool_input: dict, ctx: Context) -> Verdict:
    real, rel = _paths(str(tool_input.get("file_path") or ""), ctx)
    if rel and any(glob_match(p, rel) for p in ctx.config.get("secret_paths") or []):
        return Verdict(False, "path-holding-keys", rel)
    return Verdict(True, "read", rel or OUTSIDE_TARGET)
