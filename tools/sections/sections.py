"""Heading tree of a Markdown file — the one definition of a section.

A reader that needs a few sections of a long Markdown file takes the tree first, picks the
sections by their titles — or by their paths, where a title repeats under another heading —
and reads only their line ranges with the reading tool's offset and limit. This module is the one home of what a section is; every tool that cuts Markdown
into sections — a search index, a vector store, a check of references to sections — takes
the definition from here instead of keeping its own.

A section is an ATX heading (`#` to `######`) with everything down to the line before the
next heading of the same or a higher level, its subsections included; without subsections
it ends before the next heading of any level. Fenced code blocks and the file's YAML front
matter hold no headings. A line of three or more dashes splits the heading's own text into
parts that have no heading of their own. The end of a section skips trailing blank lines
and separators — they carry nothing to read. A section's path is the titles of the headings
above it, from the top of the file, and its own, joined by `→`: a title may repeat under
different headings, the path may not.

    tools/py tools/sections/sections.py tree <file> [--own]
    tools/py tools/sections/sections.py section <file> <name or path>... [--own]
    tools/py tools/sections/sections.py check <path>... [--summary]

`tree` and `section` exit 0, `section` 1 when a name matches no heading or several, and
both 2 when the file cannot be read. `check` exits 0 with no findings, 1 with findings and
2 when a path cannot be read. Nothing is written. Standard library only: the script runs
on demand from any shell, with no server behind it.

The module is also the one Markdown parser of the tools: `fence_run`, `closes_fence`,
`fenced_lines` and `atx_heading` say what a fenced code block and an ATX heading are, and a
tool that reads Markdown line by line — the context linter, a script outside the template
that writes a heading the linter guards — loads this file by its path and calls them
instead of keeping a copy. Importing it compiles a few
patterns and defines a few classes; it reads no file, asks git nothing and does not look
for the repository's root, so loading it costs a tool nothing it did not ask for.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
CLOSING = re.compile(r"(?:^|[ \t]+)#+$")
SEPARATOR = re.compile(r"^ {0,3}-{3,}[ \t]*$")
EQUALS = re.compile(r"^ {0,3}=+[ \t]*$")
NUMBERING = re.compile(r"^\d+(?:\.\d+)*\.?\s+")
# Joins the titles of a path. The arrow the rules already write a section inside a section
# with (`AGENTS.md` → *Long Files* → *How to read a file*), so a path copied from them works
# as written; and a character the shell gives no meaning, where `>` left unquoted would
# redirect the output into a file named after the section.
PATH_SEPARATOR = "→"
ELLIPSIS = re.compile(r"\.\.\.|…")
# The first line of a block that Markdown never turns into a heading by an underline:
# a list item, a quote, a table row, HTML, an indented code line.
NOT_PARAGRAPH = re.compile(r"^(?: {0,3}(?:[-*+](?:[ \t]|$)|\d{1,9}[.)](?:[ \t]|$)|>|\||<)| {4,}|\t)")
WORD_END = (" ", "(", ":", ",")

CODES = ("no-heading", "text-before-heading", "duplicate-title", "heading-without-title", "underline-heading")


class SectionsError(Exception):
    """The file cannot be read, or a name does not settle on one section."""


@dataclass
class Part:
    """A stretch of a heading's own text between separators."""
    start: int
    end: int
    chars: int


@dataclass
class Section:
    level: int
    title: str
    line: int          # the heading line, 1-based
    end: int           # last line with content, subsections included
    own_end: int       # last line with content before the next heading of any level
    chars: int
    own_chars: int
    parts: list[Part] = field(default_factory=list)


@dataclass
class Document:
    lines: list[str]
    kinds: list[str]                      # per line: fm, code, heading, sep, blank, text
    front_matter: tuple[int, int] | None  # first and last line
    preamble: Part | None                 # content before the first heading
    preamble_parts: list[Part]
    sections: list[Section]

    @property
    def chars(self) -> int:
        return chars_of(self.lines, 1, len(self.lines))


@dataclass
class Finding:
    line: int
    code: str
    message: str


# ---- the parser: a fence and an ATX heading -------------------------------------------
# The one home of the CommonMark rules every tool here reads Markdown by. A tool outside
# this module loads the file by its path and calls these functions (tools/README.md → "What
# the template exports as a library"); a copy kept beside them is a second reading of the
# same line, and the context linter guards headings that other scripts write — a writer and
# a guard that disagree fail without anything saying so.

def fence_run(line: str) -> tuple[str, int, str] | None:
    """A fence line as (character, run length, info string), else None.

    A fenced code block opens on a run of three or more backticks or tildes indented by at
    most three spaces; a tab counts four columns, so a tab before the run makes the line
    indented code, not a fence. A backtick fence carries no backtick in its info string:
    ``` followed by `` `## Recent Changes` `` is a sentence with inline code, and reading it
    as a fence would open a block that never closes and swallow every heading below it. A
    tilde fence has no such rule — backticks in its info string are ordinary text.

    The line is given without its line end.
    """
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3 or not stripped.startswith(("`", "~")):
        return None
    char = stripped[0]
    length = len(stripped) - len(stripped.lstrip(char))
    if length < 3:
        return None
    info = stripped[length:].strip()
    if char == "`" and "`" in info:
        return None  # inline code in a sentence, not a fence
    return char, length, info


def closes_fence(line: str, fence: tuple[str, int]) -> bool:
    """Whether `line` closes the block a fence of (character, run length) opened.

    Only a run of the same character, at least as long as the opening one, with nothing
    after it but whitespace closes the block. A four-backtick block showing a plain fence
    inside it stays one block; a fence of the other character, or one with an info string,
    is a line of the block's content.
    """
    run = fence_run(line)
    return run is not None and run[0] == fence[0] and run[1] >= fence[1] and not run[2]


def fenced_lines(lines) -> list[bool]:
    """Per line, whether it belongs to a fenced code block, the fence lines included.

    A block that never closes runs to the last line. Lines are given without line ends.
    """
    out: list[bool] = []
    fence: tuple[str, int] | None = None
    for line in lines:
        if fence is not None:
            if closes_fence(line, fence):
                fence = None
            out.append(True)
            continue
        run = fence_run(line)
        if run is not None:
            fence = (run[0], run[1])
        out.append(run is not None)
    return out


def atx_heading(line: str) -> tuple[int, str] | None:
    """An ATX heading as (level, title), else None.

    One to six `#` indented by at most three spaces — four, or a tab, make the line indented
    code — then a space, a tab or the end of the line: `#tag` is a paragraph, and so is
    `####### x`, since the level stops at six. The title is the rest of the line without the
    whitespace around it and without the optional closing run of `#`, which counts only
    after a space or a tab: `## Wpisy ##` is `## Wpisy`, `# C#` keeps its hash, and
    `### ###` is a heading with no title. Whether the line stands inside a fenced block is
    the caller's to know (`fenced_lines`). The line is given without its line end.
    """
    m = ATX.match(line)
    if m is None:
        return None
    return len(m.group(1)), CLOSING.sub("", m.group(2) or "").strip()


def fold(text: str) -> str:
    """A title the way it is compared: no case, no diacritics, no markup, single spaces."""
    text = text.replace("ł", "l").replace("Ł", "L")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    text = re.sub(r"[`*_]", "", text)
    text = re.sub(r"[„”“\"«»]", '"', text)
    text = text.replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", text).strip().lower()


def chars_of(lines: list[str], start: int, end: int) -> int:
    """Characters of lines start..end (1-based, inclusive), line ends counted."""
    return sum(len(lines[i - 1]) + 1 for i in range(start, end + 1)) if end >= start else 0


def split_lines(text: str) -> list[str]:
    """Lines the way a reading tool numbers them: split at `\\n` only."""
    text = text.replace("\r\n", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _front_matter(lines: list[str]) -> tuple[int, int] | None:
    if not lines or lines[0].rstrip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].rstrip() in ("---", "..."):
            return (1, i + 1)
    return None


def _kinds(lines: list[str], fm: tuple[int, int] | None) -> list[str]:
    body = fm[1] if fm else 0      # the front matter's lines come first and hold no fence
    code = [False] * body + fenced_lines(lines[body:])
    kinds: list[str] = []
    for i, line in enumerate(lines):
        if i < body:
            kinds.append("fm")
        elif code[i]:
            kinds.append("code")
        elif atx_heading(line) is not None:
            kinds.append("heading")
        elif SEPARATOR.match(line):
            kinds.append("sep")
        elif not line.strip():
            kinds.append("blank")
        else:
            kinds.append("text")
    return kinds


def _trim(kinds: list[str], start: int, end: int, skip: tuple[str, ...]) -> tuple[int, int]:
    """Narrow start..end so that neither edge is a line of a kind in `skip`."""
    while end >= start and kinds[end - 1] in skip:
        end -= 1
    while start <= end and kinds[start - 1] in skip:
        start += 1
    return start, end


def _parts(lines: list[str], kinds: list[str], start: int, end: int) -> list[Part]:
    """Non-empty stretches of start..end between separators; listed only when two or more."""
    found: list[Part] = []
    chunk_start = start
    for i in range(start, end + 2):
        if i > end or kinds[i - 1] == "sep":
            a, b = _trim(kinds, chunk_start, i - 1, ("blank",))
            if a <= b:
                found.append(Part(a, b, chars_of(lines, a, b)))
            chunk_start = i + 1
    return found if len(found) >= 2 else []


def parse(text: str) -> Document:
    lines = split_lines(text)
    fm = _front_matter(lines)
    kinds = _kinds(lines, fm)
    n = len(lines)
    heads = [(i, *atx_heading(lines[i - 1])) for i in range(1, n + 1) if kinds[i - 1] == "heading"]

    body_start = fm[1] + 1 if fm else 1
    pre_end = heads[0][0] - 1 if heads else n
    a, b = _trim(kinds, body_start, pre_end, ("blank", "sep"))
    preamble = Part(a, b, chars_of(lines, a, b)) if a <= b else None
    preamble_parts = _parts(lines, kinds, body_start, pre_end) if preamble else []

    sections: list[Section] = []
    for k, (line, level, title) in enumerate(heads):
        nxt_any = heads[k + 1][0] - 1 if k + 1 < len(heads) else n
        nxt_same = next((h[0] - 1 for h in heads[k + 1:] if h[1] <= level), n)
        _, end = _trim(kinds, line, nxt_same, ("blank", "sep"))
        _, own_end = _trim(kinds, line, nxt_any, ("blank", "sep"))
        sections.append(Section(level, title, line, end, own_end,
                                chars_of(lines, line, end), chars_of(lines, line, own_end),
                                _parts(lines, kinds, line + 1, nxt_any)))
    return Document(lines, kinds, fm, preamble, preamble_parts, sections)


def read(path: str | os.PathLike) -> Document:
    try:
        return parse(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SectionsError(f"{path}: no such file") from None
    except IsADirectoryError:
        raise SectionsError(f"{path}: a directory, not a file") from None
    except UnicodeDecodeError:
        raise SectionsError(f"{path}: not UTF-8 text") from None
    except OSError as exc:
        raise SectionsError(f"{path}: {exc.strerror or exc}") from None


def parents(doc: Document) -> dict[int, Section | None]:
    """Per heading line, the section the heading is a subsection of — the nearest heading above
    it of a higher level — or None for a heading at the top of the file."""
    found: dict[int, Section | None] = {}
    stack: list[Section] = []
    for s in doc.sections:
        while stack and stack[-1].level >= s.level:
            stack.pop()
        found[s.line] = stack[-1] if stack else None
        stack.append(s)
    return found


def path(doc: Document, section: Section, up: dict[int, Section | None] | None = None) -> list[Section]:
    """The headings above a section, from the top of the file, then the section itself."""
    up = parents(doc) if up is None else up
    chain = [section]
    while (above := up.get(chain[-1].line)) is not None:
        chain.append(above)
    return chain[::-1]


def path_text(doc: Document, section: Section, up: dict[int, Section | None] | None = None) -> str:
    """A section's path as it is written: the titles joined by ` → `."""
    return f" {PATH_SEPARATOR} ".join(s.title for s in path(doc, section, up))


def _key(name: str) -> str:
    """A name the way it is compared: no `#` it opens with, folded, no quotes around the whole."""
    want = fold(re.sub(r"^\s*#+\s*", "", name))
    if len(want) >= 2 and want[0] == want[-1] and want[0] in "\"'":   # quotes around the whole name
        want = want[1:-1].strip()
    return want


def _steps(name: str) -> list[str]:
    """A name cut at its arrows, an arrow it opens or ends with dropped — `→ *Long Files*`
    pasted from a reference is the path `Long Files`."""
    parts = name.split(PATH_SEPARATOR)
    while parts and not parts[0].strip():
        parts.pop(0)
    while parts and not parts[-1].strip():
        parts.pop()
    return parts


def find(doc: Document, name: str) -> list[Section]:
    """Sections a name stands for. The name is a title, or a path: titles joined by `→`, each
    found inside the section the one before it landed on — anywhere below it, so a path may
    leave out the headings above its first title and between its titles. A title that holds an
    arrow itself is still found: the arrows of a name are tried both as joints of the path and
    as part of a title. Each title is matched the way `_title_hits` says.

    Of several sections that fit, the one whose whole path the name spells out — from the top
    of the file, every title in full — is picked: that is the section's address, which `check`
    keeps unique in a file. Otherwise every section that fits is returned and none is picked."""
    steps = _steps(name)
    found: dict[int, Section] = {}

    def walk(pool: list[Section], i: int) -> None:
        for j in range(i + 1, len(steps) + 1):
            if any(ELLIPSIS.search(p) for p in steps[i:j - 1]):
                break                  # an ellipsis ends a title, so no title runs on past one
            for hit in _title_hits(pool, PATH_SEPARATOR.join(steps[i:j])):
                if j == len(steps):
                    found[hit.line] = hit
                else:
                    walk([s for s in pool if hit.line < s.line <= hit.end], j)

    walk(doc.sections, 0)
    hits = sorted(found.values(), key=lambda s: s.line)
    if len(hits) > 1:
        up = parents(doc)
        written = [_key(p) for p in steps]
        whole = [s for s in hits
                 if [fold(t) for t in path_text(doc, s, up).split(PATH_SEPARATOR)] == written]
        if len(whole) == 1:
            return whole
    return hits


def _title_hits(pool: list[Section], name: str) -> list[Section]:
    """Sections of a pool one title stands for, by the first step that matches anything: the
    same title; the same title without the numbering it opens with; a title the name opens at
    a word's end; with an ellipsis in the name, any title opening with what stands before it."""
    raw = re.sub(r"^\s*#+\s*", "", name)
    truncated = "..." in raw or "…" in raw
    if truncated:
        raw = re.split(r"\.\.\.|…", raw)[0]
    want = fold(raw)
    if len(want) >= 2 and want[0] == want[-1] and want[0] in "\"'":   # quotes around the whole name
        want = want[1:-1].strip()
    if not want:
        return []
    forms = [(s, fold(s.title), NUMBERING.sub("", fold(s.title))) for s in pool]
    if truncated:
        return [s for s, full, bare in forms if full.startswith(want) or bare.startswith(want)]
    for hits in ([s for s, full, _ in forms if full == want],
                 [s for s, _, bare in forms if bare == want],
                 [s for s, full, bare in forms
                  if any(t.startswith(want) and t[len(want):len(want) + 1] in WORD_END for t in (full, bare))]):
        if hits:
            return hits
    return []


def _underlines(doc: Document) -> list[int]:
    """Lines of --- or === right under a paragraph line — Markdown makes that paragraph a heading."""
    kinds, lines = doc.kinds, doc.lines
    found = []
    for i in range(2, len(lines) + 1):
        under = kinds[i - 1] == "sep" or (kinds[i - 1] == "text" and EQUALS.match(lines[i - 1]))
        if not under or kinds[i - 2] != "text" or EQUALS.match(lines[i - 2]):
            continue
        j = i - 1
        while j > 1 and kinds[j - 2] == "text":
            j -= 1
        if not NOT_PARAGRAPH.match(lines[j - 1]):
            found.append(i)
    return found


def check(doc: Document) -> list[Finding]:
    """Findings of the section standard in one file, in line order."""
    out: list[Finding] = []
    if not doc.sections and doc.preamble:
        out.append(Finding(doc.preamble.start, "no-heading",
                           "the file has content but no heading — put the content under a heading"))
    elif doc.preamble:
        out.append(Finding(doc.preamble.start, "text-before-heading",
                           "content before the first heading belongs to no section — put it under a heading"))
    # A title may repeat under different headings; under one heading it would repeat the path.
    up = parents(doc)
    seen: dict[tuple[int, str], int] = {}     # (the parent's line, 0 at the top; the title) → line
    for s in doc.sections:
        key = fold(s.title)
        above = up[s.line]
        slot = (above.line if above else 0, key)
        if not key:
            out.append(Finding(s.line, "heading-without-title",
                               "a heading with no title cannot be picked — give it a title"))
        elif slot in seen:
            where = f'under "{above.title}" (line {above.line})' if above else "at the top of the file"
            out.append(Finding(s.line, "duplicate-title",
                               f'the title "{s.title}" is already used at line {seen[slot]} {where}, so both '
                               f'sections have the path "{path_text(doc, s, up)}" — a section is picked by its path, '
                               "so give this one a title its sibling headings do not have"))
        else:
            seen[slot] = s.line
    for line in _underlines(doc):
        out.append(Finding(line, "underline-heading",
                           "a line of --- or === right under text turns that text into a heading in Markdown — put a blank line before a separator, or write the heading with #"))
    return sorted(out, key=lambda f: (f.line, CODES.index(f.code)))


def markdown_files(path: Path) -> list[Path]:
    """A file as given; a directory as its Markdown files the repository does not ignore."""
    if not path.is_dir():
        return [path]
    try:
        run = subprocess.run(["git", "-C", str(path), "ls-files", "-z", "--cached", "--others",
                              "--exclude-standard", "--", "."], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        run = None
    if run is not None and run.returncode == 0:
        names = {p for p in run.stdout.decode("utf-8", "replace").split("\0") if p.lower().endswith(".md")}
        return sorted(f for f in (path / p for p in names) if f.is_file())
    found = []
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        found += [Path(root) / f for f in sorted(files) if f.lower().endswith(".md")]
    return found


# ---- command line --------------------------------------------------------------------

def _range(a: int, b: int) -> str:
    return f"{a}-{b}"


def render_tree(path: str, doc: Document, own: bool = False) -> str:
    rows: list[tuple[str, str, str]] = []   # range, chars, label
    if doc.front_matter:
        a, b = doc.front_matter
        rows.append((_range(a, b), str(chars_of(doc.lines, a, b)), "(front matter)"))
    if doc.preamble:
        rows.append((_range(doc.preamble.start, doc.preamble.end), str(doc.preamble.chars), "(text before the first heading)"))
        rows += [(_range(p.start, p.end), str(p.chars), f"  --- part {k}") for k, p in enumerate(doc.preamble_parts, 1)]
    for s in doc.sections:
        indent = "  " * (s.level - 1)
        end, chars = (s.own_end, s.own_chars) if own else (s.end, s.chars)
        rows.append((_range(s.line, end), str(chars), f"{indent}{'#' * s.level} {s.title}".rstrip()))
        rows += [(_range(p.start, p.end), str(p.chars), f"{indent}  --- part {k}") for k, p in enumerate(s.parts, 1)]
    head = (f"{path}: {len(doc.lines)} lines, {doc.chars} chars, {len(doc.sections)} headings"
            + (" (ranges without subsections)" if own else ""))
    if not rows:
        return head
    w1 = max(len(r[0]) for r in rows)
    w2 = max(len(r[1]) for r in rows)
    return "\n".join([head] + [f"{r.rjust(w1)}  {c.rjust(w2)}  {label}" for r, c, label in rows])


def render_section(s: Section, own: bool = False) -> str:
    end, chars = (s.own_end, s.own_chars) if own else (s.end, s.chars)
    return (f"lines {s.line}-{end} (offset {s.line}, limit {end - s.line + 1}), {chars} chars: "
            f"{'#' * s.level} {s.title}".rstrip())


def _stdout_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")


def cmd_tree(args) -> int:
    try:
        doc = read(args.file)
    except SectionsError as exc:
        print(f"sections.py: {exc}", file=sys.stderr)
        return 2
    print(render_tree(args.file, doc, args.own))
    return 0


def cmd_section(args) -> int:
    try:
        doc = read(args.file)
    except SectionsError as exc:
        print(f"sections.py: {exc}", file=sys.stderr)
        return 2
    code = 0
    for name in args.names:
        hits = find(doc, name)
        if len(hits) == 1:
            print(render_section(hits[0], args.own))
            continue
        code = 1
        if not hits:
            print(f'sections.py: no heading of {args.file} matches "{name}" — list its headings with the tree command',
                  file=sys.stderr)
        else:
            up = parents(doc)
            paths = [path_text(doc, s, up) for s in hits]
            listed = "; ".join(f'"{p}" (lines {s.line}-{s.own_end if args.own else s.end})'
                               for p, s in zip(paths, hits))
            twins = (" — two of them share one path, so the file breaks the section standard: give one a title "
                     "of its own (the check command reports it)") if len(set(paths)) < len(paths) else ""
            print(f'sections.py: "{name}" matches {len(hits)} headings of {args.file}, none is picked — '
                  f"name one by its path: {listed}{twins}", file=sys.stderr)
    return code


def cmd_check(args) -> int:
    counts = dict.fromkeys(CODES, 0)
    checked = with_findings = 0
    unreadable = False
    for given in args.paths:
        base = Path(given)
        if not base.exists():
            print(f"sections.py: {given}: no such file or directory", file=sys.stderr)
            unreadable = True
            continue
        for path in markdown_files(base):
            shown = str(path)
            try:
                doc = read(path)
            except SectionsError as exc:
                print(f"sections.py: {exc}", file=sys.stderr)
                unreadable = True
                continue
            checked += 1
            found = check(doc)
            if found:
                with_findings += 1
            for f in found:
                counts[f.code] += 1
                if not args.summary:
                    print(f"{shown}:{f.line}: {f.code} — {f.message}")
    total = sum(counts.values())
    print(f"checked {checked} Markdown files: {with_findings} with findings, {total} findings")
    width = max(len(c) for c in CODES)
    for code_name in CODES:
        print(f"  {code_name.ljust(width)}  {counts[code_name]}")
    if unreadable:
        return 2
    return 1 if total else 0


def main(argv: list[str] | None = None) -> int:
    _stdout_utf8()
    p = argparse.ArgumentParser(prog="sections.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    t = sub.add_parser("tree", help="the heading tree of a file, with line ranges and sizes")
    t.add_argument("file")
    t.add_argument("--own", action="store_true", help="ranges without subsections")
    t.set_defaults(run=cmd_tree)
    s = sub.add_parser("section", help="the line range of sections named by their titles or paths (A → B)")
    s.add_argument("file")
    s.add_argument("names", nargs="+", metavar="name")
    s.add_argument("--own", action="store_true", help="ranges without subsections")
    s.set_defaults(run=cmd_section)
    c = sub.add_parser("check", help="check files and directories against the section standard")
    c.add_argument("paths", nargs="+", metavar="path")
    c.add_argument("--summary", action="store_true", help="counts only, no list of findings")
    c.set_defaults(run=cmd_check)
    args = p.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
