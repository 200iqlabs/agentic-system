#!/usr/bin/env python3
"""Repair links broken by moving a file — above all, by archiving a task.

Archiving a task is a `git mv` into `tasks/_archive/`, one directory below where the task
lived. That breaks two kinds of link, and both are mechanical:

  inbound   every link that pointed at the task. The part in front of `tasks/` stays the
            same wherever the link was written from, because `_archive/` sits inside the
            very same `tasks/` directory: only `_archive/` has to go in before the file
            name. It is a find-and-replace after all — once the link is proved to point
            at the moved file, which is what resolving it against its own directory does.
  outbound  every relative link inside the moved task. The task now sits one directory
            deeper, so a target that resolved from the old directory needs one more `../`.

A task moved back out of the archive is the inbound case in reverse.

A file moved anywhere else with `git mv` — into a subfolder, say — is proved the same way
while the move is staged: the index names where it was, so a link inside it is read from
there and written anew from where it is, and a link to it follows it (`renamed`). These are
written by `--apply` and never by a caller that asks only for the archive kinds
(`REPAIRABLE`), such as the close pass: a staged move is somebody's work in progress.
Without that proof, on 13.10.2026, a script read the lead of each dead link out of the
prose of its hint, took the `../` of "(one `../` more)" for the path, and eleven links
became `](../)`. Hence `lead`, the lead as data, and the check below.

The same holds for any folder archived the same way — its files moved into an `_archive/`
inside it — not only for `tasks/`: a register of chores the system raises on itself keeps
its closed ones in its own `_archive/`, and its links break exactly as a task's do (two such
moves on the repository this landed in left nine links dead, each one `../` short, and the
check called them dead instead of moved). The folder's name is not read; the file system's
proof is the same. A tool that writes the moved file itself instead of moving it with git
gets its links rewritten on the way by `moved_text`.

A file archived under another name than it had proves nothing by its name. The close pass
archives a task as `<name>-<id>.md` when the archive holds its name already (20.11.2026), so
the plain name in the archive is the other task: the pass names its own moves (`moves`,
`followed`), and without that word a dead link to a name two archived files once bore is
reported, never repaired (`twins`).

A repair is written only when the file system proves it: the link is dead as written, and
the corrected target exists. Nothing else is touched — no prose, no link text, no link
that still resolves; no file is created, moved or deleted. A second run is a no-op.

Markdown files are scanned, and so are YAML files (`.yaml`, `.yml`): a register row names
the task that carries its repair with a Markdown link inside a text value, and archiving
that task kills the link just the same. In YAML only the repairs are reported, never the
other dead links — see `DATA_SUFFIXES`.

One key of a Markdown header is read as well: `zrodla`, the originals a note made from raw
material points at (`tools/inbox/`). Each entry is a target like a link's — an original
moved or deleted leaves the note pointing nowhere — and `przyjecie:<id>`, an intake in the
event log rather than a path, is left out the way a URL is. See `header_targets`. Unlike a
link, an entry is a path from the repository root: the inbox tool writes it so, and its
`source` command reads it so. It is read from the note's directory too, so an entry written
that way stays alive, but what this tool writes into one — a lead, a `--retarget` — is
written from the root; a repair keeps the form the entry was written in.

Every other dead link is reported, with a lead when one is cheap to compute, and left to
whoever repairs it: which file an author meant is judgement, and a script that guesses
turns a dead link into a wrong live one. A link whose target names no file — only `./` or
`../` — reaches a folder that exists, so it looks alive; unless its text names that very
folder, it is reported as dead: it is what a repair that dropped the file name leaves.
Once somebody has decided, `--retarget OLD NEW` carries the decision out with the same
guarantees — only dead links whose target is OLD, only where NEW exists. NEW may be a file's address at a commit (`…/blob/<commit>/<path>`),
the last version of something deleted on purpose; it exists when the local history shows
that commit holding that file. The procedure for deciding is the `sa-relink` skill.

Markdown is read whole; a YAML file only for the links a move broke. A data file keeps
Markdown links in its text values — a register's `repair` field naming the task that
fixes a fault — and archiving that task left them dead while only Markdown was read. Its
other dead links are not reported: a value that only looks like a link — a quote of
another file, whose links resolve from that file, or a message template written out
somewhere else — would read as a fault it is not (four such on the repository this
landed in, and not one real), and the contract check of the file is where its links are
judged. `--retarget` acts on reported dead links, so it leaves YAML alone.

Not checked, because the repository cannot know the answer: URLs; targets starting with
`/`, which are absolute on whatever serves the page — a code host or a website, and a
knowledge base holds drafts for both; targets outside the repository; targets git is
told to ignore, which exist on the station that produced them and nowhere else;
placeholders (`<name>`, `{id}`); and files named `_template*`, whose links resolve only
once the template is copied to where it will live. Nor are files marked as build output
(`linguist-generated` in `.gitattributes`): a build rewrites them from their source, over
any repair, and writes their links for wherever they get published — so the source is
what gets checked. Code — fenced blocks and inline spans, a span wrapped onto the next
line included — is an example, not a link.

Several sessions may share one working tree, so a file with somebody's uncommitted
changes is never edited — it is listed as skipped. `--own PATH` claims a subtree as the
caller's own; a file being moved right now (a staged rename) always is.

Usage:
    tools/py tools/tasks/relink.py                          # report, write nothing
    tools/py tools/tasks/relink.py --apply                  # repair what is proved
    tools/py tools/tasks/relink.py departments/EXAMPLE_DEPARTMENT --json
    tools/py tools/tasks/relink.py data/runs --retarget _index.md ../_index.md
Exit: 0 when no dead link is left, 1 when some are, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import unquote

# Material recording what happened as it happened — raw input, sent text, sealed
# artefacts. Its links are part of that record, so "repairing" one would rewrite the
# record. Everything else is a knowledge file whose links are pointers, and repairing a
# pointer changes no content. That is why `tasks/_archive/` and `status_archive.md` are
# not listed: they are unread by default, and a reading rule is about context volume,
# not about immutability.
SEALED_DIRS = frozenset({"archive", "communication", "output", "inbox"})
# A folder's archive: `<folder>/_archive/<file>`, one directory below where the file lived —
# `tasks/_archive/` above all, but the folder's name is not read (see the docstring).
ARCHIVE_DIR = "_archive"
REPAIRABLE = ("archived", "unarchived", "moved")
# What `--apply` writes: the archive kinds and a move staged in the index (see the docstring).
APPLIED = REPAIRABLE + ("renamed",)
# A target made of `.` and `..` alone — a folder, never a file.
BARE_CLIMB_RE = re.compile(r"^(?:\.\.?/)*\.\.?/?$")
DOC_SUFFIXES = (".md",)
# Data files carry Markdown links in their text values (a register's `repair` field), so a
# move breaks them the way it breaks a document's — and the same proof repairs them. Their
# other dead links are not reported: a text value often quotes another file, whose links
# resolve from that file, not from this one, and the file's own contract — its validator —
# is what knows which of its values are pointers. Reported, the quotations alone made three
# false ERRORs in check #19 of the linter on the day this was added (08.10.2026).
DATA_SUFFIXES = (".yaml", ".yml")

INLINE_RE = re.compile(r"\]\(\s*(<[^>\n]*>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
REFDEF_RE = re.compile(r"^ {0,3}\[(?!\^)[^\]]+\]:[ \t]*(<[^>\n]*>|\S+)")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# a code span may wrap onto the next line of its paragraph, never past a blank line
CODE_SPAN_RE = re.compile(r"(`+)((?:(?!\n[ \t]*\n)[\s\S])+?)\1")
# The header key naming a note's originals, and one item of its block list. A value may sit
# on the key's own line too — one path, or a flow list `[a, b]`.
SOURCES_KEY_RE = re.compile(r"^zrodla:[ \t]*(.*?)[ \t\r]*$")
SOURCES_ITEM_RE = re.compile(r"^[ \t]*-[ \t]+(.*?)[ \t\r]*$")
YAML_COMMENT_RE = re.compile(r"[ \t]#")
# The `id` line of a front matter: what tells a task archived under its id from a file whose
# name only starts like another's (`twins`).
HEADER_ID_RE = re.compile(r"^id:[ \t]*['\"]?([^'\"\s#]+)", re.MULTILINE)


@dataclass
class Link:
    path: str                    # repo-relative file holding the link
    line: int                    # 1-based
    target: str                  # the target as written, without angle brackets
    kind: str                    # archived | unarchived | moved | renamed | retargeted | dead
    fix: str | None = None       # the corrected target, proved to resolve
    hint: str | None = None      # dead only: a lead for whoever repairs it by hand
    skipped: str | None = None   # why a repair was not written
    lead: str | None = None      # dead only: the target the hint names, when it names one —
                                 # data, so nobody has to read it out of the prose
    col: int = field(default=0, repr=False)   # span of the target inside the line
    end: int = field(default=0, repr=False)
    rooted: bool = field(default=False, repr=False)   # a `zrodla` entry: a path from the root

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in
                ("path", "line", "target", "kind", "fix", "hint", "lead", "skipped")}


# --- the repository ------------------------------------------------------------

# Windows gives a console to any console application started by a process that has none,
# and this module is read by one that has none on purpose — the graph's background build.
# Every `git` call then opens a window, and on a host whose default terminal is Windows
# Terminal that is a tab per call, flashing over whatever the user was doing. This flag
# is what suppresses it. An empty mapping on POSIX rather than `creationflags=0`, because
# subprocess rejects the argument there outright. graph.py carries the same two lines and
# the reasoning behind them: either tool runs when the other is absent, so neither can
# import the constant from the other.
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}


def repo_root(explicit: str | None) -> str:
    if explicit:
        return os.path.abspath(explicit)
    out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, encoding="utf-8", **NO_WINDOW)
    return out.stdout.strip() if out.returncode == 0 else os.getcwd()


def git(root: str, *args: str, stdin: str | None = None) -> str:
    # Git names files in UTF-8. Left to `text=True` alone, Python decodes with the system
    # code page (cp1250 on a Polish Windows) outside its UTF-8 mode: `Baza kontaktów/`
    # came back as a path that does not exist and every file under it left the scan
    # without a word — the same fault the task-id verifier had until 27.09.2026.
    out = subprocess.run(["git", *args], cwd=root, input=stdin,
                         capture_output=True, text=True, encoding="utf-8", **NO_WINDOW)
    # check-ignore answers 1 when nothing matched; its stdout is still the answer
    return out.stdout if out.returncode in (0, 1) else ""


def tracked_files(root: str) -> list[str]:
    """Files git tracks. Untracked ones may be somebody's work in progress."""
    listed = [p for p in git(root, "ls-files", "-z").split("\0") if p]
    if listed:
        return listed
    files = []                       # not a git checkout: walk, skipping hidden dirs
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        files += [os.path.relpath(os.path.join(dirpath, fn), root).replace(os.sep, "/")
                  for fn in filenames]
    return files


def ignored(root: str, rels: set[str]) -> set[str]:
    """The paths git is told to ignore."""
    if not rels:
        return set()
    out = git(root, "check-ignore", "--stdin", "-z", stdin="\0".join(sorted(rels)))
    return {p for p in out.split("\0") if p}


def generated(root: str, rels: list[str]) -> set[str]:
    """The files `.gitattributes` marks `linguist-generated` — build output."""
    if not rels:
        return set()
    out = git(root, "check-attr", "--stdin", "-z", "linguist-generated",
              stdin="\0".join(rels)).split("\0")
    # answered in triples: path, attribute, value
    return {out[i] for i in range(0, len(out) - 2, 3) if out[i + 2] in ("set", "true")}


def uncommitted(root: str) -> set[str]:
    """Files with uncommitted changes, staged or not — except the destinations of staged
    renames: a file being moved right now belongs to whoever is moving it."""
    changed = {p for p in git(root, "diff", "--name-only", "-z").split("\0") if p}
    tokens = [t for t in git(root, "diff", "--cached", "--name-status", "-M", "-z")
              .split("\0") if t]
    moving, i = set(), 0
    while i < len(tokens):
        status = tokens[i]
        if status[:1] in ("R", "C"):
            changed.add(tokens[i + 1])
            (moving if status[0] == "R" else changed).add(tokens[i + 2])
            i += 3
        else:
            changed.add(tokens[i + 1])
            i += 2
    return changed - moving


def staged_renames(root: str) -> dict[str, str]:
    """{where the file is: where it was} for every rename staged in the index."""
    tokens = [t for t in git(root, "diff", "--cached", "--name-status", "-M", "-z")
              .split("\0") if t]
    out, i = {}, 0
    while i < len(tokens):
        status = tokens[i]
        if status[:1] in ("R", "C"):
            if status[0] == "R":
                out[tokens[i + 2]] = tokens[i + 1]
            i += 3
        else:
            i += 2
    return out


def sealed(rel: str) -> bool:
    return any(part in SEALED_DIRS for part in rel.split("/")[:-1])


def in_archive(rel: str) -> bool:
    """A file in its folder's archive — `<folder>/_archive/<file>`, never at the root."""
    parts = rel.split("/")
    return len(parts) >= 3 and parts[-2] == ARCHIVE_DIR and parts[-3] != ARCHIVE_DIR


def unread_by_default(rel: str) -> bool:
    """Closed history nobody loads by default: archived files, aged-out status rows."""
    return in_archive(rel) or rel.rsplit("/", 1)[-1] == "status_archive.md"


def within(rel: str, prefixes: list[str]) -> bool:
    return any(p in ("", ".") or rel == p or rel.startswith(p + "/") for p in prefixes)


def to_repo_rel(root: str, path: str) -> str:
    return os.path.relpath(os.path.abspath(path), root).replace(os.sep, "/")


def read(root: str, rel: str) -> str | None:
    try:
        with open(os.path.join(root, rel), encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


# --- links -----------------------------------------------------------------------

def header_value(no: int, line: str, start: int, end: int):
    """Yield (line_no, start, end, target) for one header value, without its quotes or a
    trailing comment; nothing for an empty value."""
    while start < end and line[start] in " \t":
        start += 1
    if start < end and line[start] in "\"'":
        close = line.find(line[start], start + 1, end)
        if close == -1:
            return
        start, end = start + 1, close
    else:
        comment = YAML_COMMENT_RE.search(line, start, end)
        if comment:
            end = comment.start()
        while end > start and line[end - 1] in " \t":
            end -= 1
    if start < end:
        yield no, start, end, line[start:end]


def header_targets(lines: list[str]):
    """Yield (line_no, start, end, target) for every entry of `zrodla` in the header.

    The header is the block between a first line `---` and the next `---`. An entry is an
    item of the key's block list, an item of a flow list on the key's line, or the key's
    own value. What each entry is — a path, `przyjecie:<id>`, a URL — is left to the caller,
    exactly as for a link.
    """
    if not lines or lines[0].rstrip("\r") != "---":
        return
    close = next((no for no in range(1, len(lines)) if lines[no].rstrip("\r") == "---"), None)
    if close is None:
        return
    no = 1
    while no < close:
        key = SOURCES_KEY_RE.match(lines[no])
        no += 1
        if not key:
            continue
        line, start, end = lines[no - 1], key.start(1), key.end(1)
        if start < end and line[start] == "[" and line[end - 1] == "]":
            pos = start + 1
            for part in line[start + 1:end - 1].split(","):
                yield from header_value(no, line, pos, pos + len(part))
                pos += len(part) + 1
        elif start < end:
            yield from header_value(no, line, start, end)
        while no < close:
            item = SOURCES_ITEM_RE.match(lines[no])
            if not item:
                break
            no += 1
            yield from header_value(no, lines[no - 1], item.start(1), item.end(1))


def iter_targets(text: str):
    """Yield (line_no, start, end, target) for every link target outside code, and for
    every entry of the `zrodla` header (`header_targets`)."""
    lines = text.split("\n")
    yield from header_targets(lines)
    fenced, fence = set(), None
    for no, line in enumerate(lines):
        opened = FENCE_RE.match(line)
        if opened:
            marker = opened.group(1)
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
            fenced.add(no)
        elif fence is not None:
            fenced.add(no)
    # Mask code spans with blanks, keeping the newlines: `[x](y)` shown as an example is
    # not a link, a span may wrap onto the next line of its paragraph, and equal width
    # keeps every column valid in the original line.
    prose = "\n".join("" if no in fenced else line for no, line in enumerate(lines))
    masked = CODE_SPAN_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), prose).split("\n")
    for no, line in enumerate(lines):
        if no in fenced:
            continue
        for rx in (INLINE_RE, REFDEF_RE):
            for m in rx.finditer(masked[no]):
                start, end = m.span(1)
                if masked[no][start] == "<":
                    start, end = start + 1, end - 1
                yield no + 1, start, end, line[start:end]


def split_target(target: str) -> tuple[str, str]:
    """('path', '#anchor' / '?query') — the suffix is carried over untouched."""
    for i, ch in enumerate(target):
        if ch in "#?":
            return target[:i], target[i:]
    return target, ""


def local_path(target: str) -> str | None:
    """The path part of a target the repository can check, else None."""
    if not target or target.startswith(("#", "/")) or SCHEME_RE.match(target):
        return None
    # `<name>` and `{id}` are placeholders waiting to be filled in, not paths
    if any(ch in target for ch in "<>{}"):
        return None
    return split_target(target)[0] or None


def is_template(rel: str) -> bool:
    """A template's links resolve only once it is copied to where it will live."""
    return rel.rsplit("/", 1)[-1].lower().startswith("_template")


def norm(path: str) -> str:
    return os.path.normpath(path).replace(os.sep, "/")


def readings(src: str, path: str) -> list[str]:
    """Repo-relative readings of a link path: from the file's own directory first, then
    from the repository root — prompts written for another session often carry root
    paths. A reading that leaves the repository is dropped: it cannot be checked here."""
    p = unquote(path)
    raw = [os.path.join(os.path.dirname(src), p)]
    if not p.startswith("."):
        raw.append(p)
    return [n for n in map(norm, raw) if n != ".." and not n.startswith("../")]


def exists(root: str, rel: str) -> bool:
    return os.path.exists(os.path.join(root, rel))


def resolves(root: str, src: str, path: str) -> bool:
    return any(exists(root, r) for r in readings(src, path))


def header_id(text: str) -> str | None:
    """The `id` of a file's front matter, or None."""
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    found = HEADER_ID_RE.search(text[:end] if end > 0 else text)
    return found.group(1) if found else None


def twins(root: str, archived: str) -> list[str]:
    """The other files of `archived`'s archive that were once named as it is: `<stem>-<id>.md`,
    a task archived under its id because the archive held its name already (the close pass,
    20.11.2026) — or under the number of the id alone, as two repairs by hand did. A dead link
    to the plain name may mean any of them, so the name proves none: the plain file is the
    other task, and a repair there points the link at the wrong one. Returned repo-relative."""
    folder, name = os.path.split(archived)
    stem, ext = os.path.splitext(name)
    try:
        entries = sorted(os.listdir(os.path.join(root, folder)))
    except OSError:
        return []
    out = []
    for entry in entries:
        if entry == name or not entry.startswith(stem + "-") or not entry.endswith(ext):
            continue
        tid = header_id(read(root, f"{folder}/{entry}") or "")
        if not tid:
            continue
        tid, suffix = tid.lower(), entry[len(stem) + 1:len(entry) - len(ext)].lower()
        if suffix == tid or (suffix.isdigit() and tid.rsplit("-", 1)[-1] == suffix):
            out.append(f"{folder}/{entry}")
    return out


def followed(root: str, src: str, path: str, moves: dict[str, str]) -> tuple[str, str] | None:
    """(kind, corrected path) when the target is a file the caller moved itself and names in
    `moves` ({where it was: where it went}) — the one proof of a file archived under another
    name, which no name proves (`twins`). `archived` for a move into its folder's archive."""
    if not moves:
        return None
    here = os.path.dirname(src)
    p = unquote(path)
    for r in readings(src, path):
        went = moves.get(r)
        if not went or not exists(root, went):
            continue
        if r == norm(os.path.join(here, p)):
            out = os.path.relpath(went, here or ".").replace(os.sep, "/")
        else:
            out = went                                # written from the root: kept so
        out = out.replace(" ", "%20") if "%20" in path else out
        return ("archived" if in_archive(went) else "renamed"), out
    return None


def carried(root: str, src: str, was: str, path: str, moves: dict[str, str]) -> str | None:
    """A link inside a file the caller moved from `was` to `src`: its target read from where
    the file was, followed through the caller's `moves`, written anew from where it is — None
    when it did not resolve from there (a path from the root, a link dead before the move).

    Read from where the file is instead, a link can look alive and point elsewhere: two tasks
    archived together, one linking `(b.md)` to the other, which went in as `b-<id>.md`
    because the archive held a `b.md` already — the link then read as the old `b.md`, the
    other task (Codex review of the close pass, 21.11.2026)."""
    p = unquote(path)
    old = norm(os.path.join(os.path.dirname(was), p))
    if old == ".." or old.startswith("../"):
        return None
    target = moves.get(old, old)
    if not exists(root, target):
        return None
    if norm(os.path.join(os.path.dirname(src), p)) == target:
        return path                                   # it still leads there: kept as written
    slash = "/" if p.endswith("/") else ""
    out = os.path.relpath(target, os.path.dirname(src) or ".").replace(os.sep, "/") + slash
    return out.replace(" ", "%20") if "%20" in path else out


def into_archive(root: str, src: str, path: str) -> str | None:
    """`path` with `_archive/` before the file name, when that is where the file went — and
    the name proves it: no other file of the archive was once named so (`twins`)."""
    head, sep, base = path.rpartition("/")
    for r in readings(src, path):
        parent = os.path.dirname(r)
        archived = f"{parent}/{ARCHIVE_DIR}/{os.path.basename(r)}"
        if parent and os.path.basename(parent) != ARCHIVE_DIR \
                and exists(root, archived) and not twins(root, archived):
            fixed = f"{head}{sep}{ARCHIVE_DIR}/{base}"
            if resolves(root, src, fixed):
                return fixed
    return None


def renamed(root: str, src: str, path: str, renames: dict[str, str]) -> str | None:
    """The corrected path when a rename staged in the index explains a dead link.

    Outbound: `src` itself is being moved, so the link is read from where it was and written
    from where it is. Inbound: the target is being moved, so the link follows it. Either way a
    target is followed through the renames, so files moved together still find each other."""
    if not renames:
        return None
    went = {old: new for new, old in renames.items()}
    p = unquote(path)
    slash = "/" if p.endswith("/") else ""
    here = os.path.dirname(src)

    def written(target: str) -> str:
        out = os.path.relpath(target, here or ".").replace(os.sep, "/") + slash
        return out.replace(" ", "%20") if "%20" in path else out

    if src in renames:
        old = norm(os.path.join(os.path.dirname(renames[src]), p))
        if old != ".." and not old.startswith("../"):
            target = went.get(old, old)
            if exists(root, target):
                return written(target)
    for r in readings(src, path):
        if r in went and exists(root, went[r]):
            if r == norm(os.path.join(here, p)):
                return written(went[r])
            root_form = went[r] + slash               # written from the root: kept so
            return root_form.replace(" ", "%20") if "%20" in path else root_form
    return None


def repair(root: str, src: str, path: str,
           renames: dict[str, str] | None = None,
           moves: dict[str, str] | None = None) -> tuple[str, str] | None:
    """(kind, corrected path) when the file system proves one, else None. `renames` — the
    renames staged in the index (`staged_renames`) — proves the `renamed` kind; without it
    only the archive kinds are proved. `moves` — the moves the caller made itself, {where a
    file was: where it went} — come first: they prove a file archived under another name."""
    found = followed(root, src, path, moves or {}) or archive_repair(root, src, path)
    if found:
        return found
    fixed = renamed(root, src, path, renames or {})
    return ("renamed", fixed) if fixed else None


def archive_repair(root: str, src: str, path: str) -> tuple[str, str] | None:
    """(kind, corrected path) when an archive move explains the dead link, else None."""
    # Outbound: the file holding the link was itself moved one directory down — and the
    # task it links to may have been archived after it, which needs both repairs at once.
    if in_archive(src):
        deeper = "../" + (path[2:] if path.startswith("./") else path)
        if resolves(root, src, deeper):
            return "moved", deeper
        both = into_archive(root, src, deeper)
        if both:
            return "moved", both
    fixed = into_archive(root, src, path)
    if fixed:
        return "archived", fixed
    head, sep, base = path.rpartition("/")
    for r in readings(src, path):
        parent = os.path.dirname(r)
        name = os.path.basename(r)
        if os.path.basename(parent) == ARCHIVE_DIR and os.path.dirname(parent) \
                and exists(root, f"{os.path.dirname(parent)}/{name}"):
            outer = head.rpartition("/")
            if outer[2] == ARCHIVE_DIR:
                fixed = f"{outer[0]}{outer[1]}{base}"
                if resolves(root, src, fixed):
                    return "unarchived", fixed
    return None


def moved_text(root: str, dst: str, text: str) -> tuple[str, int]:
    """The text of a file about to be written at `dst`, in its folder's archive, with every
    link that would die there repaired the way `repair` proves — for a tool that writes the
    archived file itself instead of moving it with git, so the file never lands with dead
    links: `scan` reads only what git tracks, and a file written but not yet committed is not
    there yet. Returns the text and how many links were rewritten."""
    lines = text.split("\n")
    fixes = []
    for no, start, end, target in iter_targets(text):
        path = local_path(target)
        if path is None or not readings(dst, path) or resolves(root, dst, path):
            continue
        found = repair(root, dst, path)
        if found:
            fixes.append((no, start, end, found[1] + split_target(target)[1]))
    # Right to left inside a line, so an earlier column stays valid.
    for no, start, end, fixed in sorted(fixes, key=lambda f: (f[0], -f[1])):
        line = lines[no - 1]
        lines[no - 1] = line[:start] + fixed + line[end:]
    return "\n".join(lines), len(fixes)


def hint(root: str, src: str, path: str, names: dict[str, list[str]],
         rooted: bool = False) -> str:
    """A cheap lead for a dead link — never applied, only shown (`lead_and_hint`)."""
    return lead_and_hint(root, src, path, names, rooted)[1]


def lead_and_hint(root: str, src: str, path: str, names: dict[str, list[str]],
                  rooted: bool = False) -> tuple[str | None, str]:
    """(lead, hint) for a dead link: the path the hint names, if it names one, and the hint
    itself — never applied, only shown. A `zrodla` entry (`rooted`) gets no `../` lead and a
    lead from the repository root, the way it is written. The lead is returned apart because
    the hint is prose: read back out of it — its last backticked token — the lead of "(one
    `../` more)" is `../` (13.10.2026, eleven links)."""
    deeper = "../" + (path[2:] if path.startswith("./") else path)
    shallower = path[3:] if path.startswith("../") else None
    found = [(p, how) for p, how in ((deeper, "one `../` more"),
                                     (shallower, "one `../` fewer"))
             if p and not rooted and resolves(root, src, p)]
    if len(found) == 1:
        return found[0][0], f"`{found[0][0]}` resolves ({found[0][1]})"
    base = os.path.basename(unquote(path.rstrip("/")))
    for r in readings(src, path):
        parent = os.path.dirname(r)
        archived = f"{parent}/{ARCHIVE_DIR}/{os.path.basename(r)}"
        if not parent or os.path.basename(parent) == ARCHIVE_DIR or not exists(root, archived):
            continue
        both = twins(root, archived)
        if both:
            listed = ", ".join(f"`{p}`" for p in [archived, *both])
            return None, (f"the archive holds {len(both) + 1} files once named `{base}`: {listed} "
                          "— pick by content, not by name")
    same = names.get(base, [])
    if len(same) == 1:
        # Written with `/`, as the link is: on Windows a backslash made the lead read as a
        # different path from the link it answers, though it named the same file.
        lead = same[0] if rooted else \
            os.path.relpath(same[0], os.path.dirname(src) or ".").replace(os.sep, "/")
        return lead, f"the only file named `{base}`: `{lead}`"
    if same:
        return None, f"{len(same)} files named `{base}` — pick by content, not by name"
    return None, f"no tracked file named `{base}` — check git history for a rename or deletion"


def bare_folder(rel: str, line: str, start: int, path: str) -> str | None:
    """The hint for a link whose target names no file — only `.` and `..` — when its text
    names something other than the folder it reaches; None for any other link, and for a
    link to a folder that says so (`` [`data/`](../) ``, `` [`../`](../) ``)."""
    p = unquote(path)
    if not BARE_CLIMB_RE.match(p):
        return None
    reached = norm(os.path.join(os.path.dirname(rel), p))
    if reached == ".." or reached.startswith("../"):
        return None
    close = line.rfind("](", 0, start)
    opening = line.rfind("[", 0, close) if close >= 0 else -1
    if opening < 0:
        return None                          # a reference definition: no text to compare
    text = line[opening + 1:close].strip().strip("`").strip()
    folder = "" if reached == "." else os.path.basename(reached)
    if text.rstrip("/") in {p.rstrip("/"), folder}:
        return None
    where = "the repository root" if reached == "." else f"the folder `{reached}/`"
    return (f"names no file — it leads to {where}, while its text says `{text}`; a repair "
            "that dropped the file name leaves exactly this — the file's history "
            "(`git log -p --follow`) has the target it had")


def scan(root: str, paths: list[str] | None = None,
         moves: dict[str, str] | None = None) -> list[Link]:
    """Every dead link in tracked Markdown outside sealed material and build output,
    classified — and, in tracked YAML, every one a move explains (`DATA_SUFFIXES`). A link
    to a bare folder whose text names something else counts as dead (`bare_folder`).
    `moves` — {where a file was: where it went}, moves the caller made itself — prove the
    links to those files before anything else does (`followed`)."""
    files = tracked_files(root)
    renames = staged_renames(root)
    came_from = {new: old for old, new in (moves or {}).items()}
    names: dict[str, list[str]] = defaultdict(list)
    for f in files:
        names[f.rsplit("/", 1)[-1]].append(f)
    docs = [rel for rel in files if rel.endswith(DOC_SUFFIXES + DATA_SUFFIXES)
            and not sealed(rel) and not is_template(rel)
            and not (paths and not within(rel, paths))]
    built = generated(root, docs)
    candidates = []
    for rel in docs:
        if rel in built:
            continue                         # build output: its source is checked
        text = read(root, rel)
        if text is None:
            continue
        lines = text.split("\n")
        heads = {(no, start) for no, start, _end, _target in header_targets(lines)}
        for no, start, end, target in iter_targets(text):
            path = local_path(target)
            if path is None:
                continue
            reads = readings(rel, path)
            if not reads:
                continue                     # outside the repository
            if rel in came_from and (no, start) not in heads and not BARE_CLIMB_RE.match(unquote(path)):
                fixed = carried(root, rel, came_from[rel], path, moves)
                if fixed is not None:        # proved from where the file was
                    if fixed != path:
                        candidates.append((rel, no, start, end, target, path, reads,
                                           ("moved", fixed), False, None))
                    continue
            if any(exists(root, r) for r in reads):
                folder = None if (no, start) in heads or not rel.endswith(DOC_SUFFIXES) \
                    else bare_folder(rel, lines[no - 1], start, path)
                if folder:                   # alive as a folder, dead as the link it was
                    candidates.append((rel, no, start, end, target, path, reads, None,
                                       False, folder))
                continue                     # alive
            found = repair(root, rel, path, renames, moves)
            if found is None and rel.endswith(DATA_SUFFIXES):
                continue                     # data file: repairs only
            candidates.append((rel, no, start, end, target, path, reads, found,
                               (no, start) in heads, None))
    # A target git is told to ignore is kept out of version control on purpose — present
    # on the station that produced it, absent everywhere else — so its absence here does
    # not make the link dead. A directory is asked about with its trailing slash, or a
    # directory-only pattern (`**/runs/`) cannot match one that is absent from this checkout.
    asked = {r + ("/" if c[5].endswith("/") else "") for c in candidates
             if not c[7] and not c[9] for r in c[6]}
    skip = {p.rstrip("/") for p in ignored(root, asked)}
    links = []
    for rel, no, start, end, target, path, reads, found, rooted, folder in candidates:
        suffix = split_target(target)[1]
        if folder:
            link = Link(rel, no, target, "dead", hint=folder)
        elif found:
            link = Link(rel, no, target, found[0], fix=found[1] + suffix)
        elif any(r in skip for r in reads):
            continue
        else:
            lead, text = lead_and_hint(root, rel, path, names, rooted)
            link = Link(rel, no, target, "dead", hint=text,
                        lead=lead + suffix if lead else None)
        link.col, link.end, link.rooted = start, end, rooted
        links.append(link)
    return links


# A file's address at one commit, the way a code host shows history:
# `https://<host>/<owner>/<repo>/blob/<commit>/<path>`.
HISTORY_URL_RE = re.compile(r"^https?://\S+?/blob/([0-9a-f]{7,40})/([^#?\s]+)$")


def retarget(root: str, links: list[Link], pairs: list[tuple[str, str]]) -> None:
    """Point dead links whose target is OLD at NEW — a decision made by whoever runs it,
    carried out and checked here. NEW is read the way a link is (from the linking file,
    then from the repository root) and written relative to the linking file — except into
    a `zrodla` entry, which is read from the root first and written from the root, as the
    inbox tool reads it. NEW may also be a file's address at a commit — the last version of
    something deleted — and is written as given once the local history shows that commit
    holding that file."""
    wanted = dict(pairs)
    for link in links:
        path, suffix = split_target(link.target)
        if link.kind != "dead" or path not in wanted:
            continue
        new, here = wanted[path], os.path.dirname(link.path)
        local = norm(os.path.join(here, unquote(new)))
        at = HISTORY_URL_RE.match(new)
        if at:
            if git(root, "cat-file", "-t", f"{at[1]}:{unquote(at[2])}").strip() != "blob":
                link.skipped = f"--retarget: commit {at[1]} holds no `{unquote(at[2])}`"
                continue
            written = new
        elif link.rooted:
            written = next((p for p in (norm(unquote(new)), local)
                            if p != ".." and not p.startswith("../") and exists(root, p)), None)
            if written is None:
                link.skipped = (f"--retarget: `{new}` exists neither from the repository "
                                "root nor next to this file")
                continue
        elif exists(root, local) and not local.startswith("../"):
            written = new
        elif exists(root, norm(unquote(new))) and not norm(new).startswith("../"):
            written = os.path.relpath(norm(unquote(new)), here or ".").replace(os.sep, "/")
            written = written.replace(" ", "%20")
        else:
            link.skipped = (f"--retarget: `{new}` exists neither next to this file "
                            "nor from the repository root")
            continue
        link.kind, link.fix = "retargeted", written + suffix


def apply(root: str, links: list[Link], own: list[str],
          kinds: tuple[str, ...] = REPAIRABLE) -> dict[str, str]:
    """Write the repairs of the given kinds, file by file; mark the ones it may not. Returns
    the text written to each file, so a caller committing later can tell whether the file
    still holds it or somebody has written it since."""
    dirty = uncommitted(root)
    wrote: dict[str, str] = {}
    by_file: dict[str, list[Link]] = defaultdict(list)
    for link in links:
        if link.kind in kinds and not link.skipped:
            by_file[link.path].append(link)
    for rel, items in by_file.items():
        if rel in dirty and not (own and within(rel, own)):
            for link in items:
                link.skipped = ("uncommitted changes in the file — claim it with --own "
                                "if they are yours, or re-run once they are committed")
            continue
        text = read(root, rel)
        if text is None:
            continue
        lines = text.split("\n")
        # Right to left inside a line, so an earlier column stays valid.
        for link in sorted(items, key=lambda x: (x.line, -x.col)):
            line = lines[link.line - 1]
            if line[link.col:link.end] != link.target:
                link.skipped = "the line changed since the scan"
                continue
            lines[link.line - 1] = line[:link.col] + link.fix + line[link.end:]
        new = "\n".join(lines)
        if new != text:
            with open(os.path.join(root, rel), "w", encoding="utf-8", newline="") as fh:
                fh.write(new)
            wrote[rel] = new
    return wrote


# --- report ----------------------------------------------------------------------

def summary(links: list[Link], written: tuple[str, ...]) -> dict:
    out = {kind: sum(1 for l in links if l.kind == kind)
           for kind in APPLIED + ("retargeted", "dead")}
    if written:
        mine = [l for l in links if l.kind in written or l.skipped]
        out["skipped"] = sum(1 for l in mine if l.skipped)
        out["written"] = len(mine) - out["skipped"]
    return out


def report(links: list[Link], written: tuple[str, ...], limit: int) -> None:
    for l in links:
        if l.kind in APPLIED or l.kind == "retargeted":
            if l.skipped:
                tag, extra = "SKIPPED", l.skipped
            else:
                tag = "FIXED" if l.kind in written else "REPAIRABLE"
                extra = "-> " + l.fix
            print(f"{tag}\t{l.kind}\t{l.path}:{l.line}\t{l.target}\t{extra}")
    dead = [l for l in links if l.kind == "dead"]
    shown = dead if limit <= 0 else dead[:limit]
    for l in shown:
        print(f"DEAD\t-\t{l.path}:{l.line}\t{l.target}\t{l.skipped or l.hint}")
    if len(shown) < len(dead):
        print(f"... {len(dead) - len(shown)} more dead links "
              "(--limit 0 lists them all, --json gives every field)")
    s = summary(links, written)
    moved = (f"archived {s['archived']}, unarchived {s['unarchived']}, moved {s['moved']}, "
             f"renamed {s['renamed']}")
    if written:
        line = (f"relink: wrote {s['written']} ({moved}, retargeted {s['retargeted']}), "
                f"skipped {s['skipped']}, {s['dead']} dead link(s) need a decision")
    else:
        line = (f"relink: {sum(s[k] for k in APPLIED)} repairable by "
                f"--apply ({moved}), {s['dead']} dead link(s) need a decision")
    print(line, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Repair links broken by moving files; report every other dead link.")
    ap.add_argument("paths", nargs="*", help="limit to these files or directories")
    ap.add_argument("--apply", action="store_true",
                    help="write the repairs the file system proves")
    ap.add_argument("--retarget", nargs=2, action="append", default=[],
                    metavar=("OLD", "NEW"),
                    help="point dead links whose target is OLD at NEW (repeatable)")
    ap.add_argument("--own", action="append", default=[], metavar="PATH",
                    help="uncommitted changes under PATH are yours: the tool may edit there")
    ap.add_argument("--json", action="store_true", help="machine-readable report")
    ap.add_argument("--limit", type=int, default=30,
                    help="dead links listed in the text report (0 = all)")
    ap.add_argument("--root", default=None,
                    help="repository root (default: git toplevel, else cwd)")
    args = ap.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    root = repo_root(args.root)
    links = scan(root, [to_repo_rel(root, p) for p in args.paths] or None)
    written = (APPLIED if args.apply else ()) + (("retargeted",) if args.retarget else ())
    if args.retarget:
        retarget(root, links, [tuple(p) for p in args.retarget])
    if written:
        apply(root, links, [to_repo_rel(root, p) for p in args.own], written)
    if args.json:
        print(json.dumps({"summary": summary(links, written),
                          "links": [l.as_dict() for l in links]},
                         ensure_ascii=False, indent=1))
    else:
        report(links, written, args.limit)
    left = [l for l in links if l.skipped or l.kind == "dead"
            or (l.kind in APPLIED and not args.apply)]
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
