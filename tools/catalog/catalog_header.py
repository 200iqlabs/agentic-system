"""The header of a Markdown file — read without reading the body, and one field added as text.

Two things the catalog tool needs from a file, and only two:

- **what its header says.** The generator lists hundreds of files on every commit that
  touches an entity; reading each body to find the description at the top would make the
  cost of a catalog the size of the entity. So the file is read line by line and the read
  stops at the closing delimiter — the body is never loaded. A blob from the git index is
  handed in as bytes and parsed the same way, line by line, stopping at the same place.
- **how to add `description` without rewriting the header.** Loading the YAML and dumping
  it back would reorder keys, requote values, drop comments and change line endings — the
  diff of the migration would stop being one line per file, and fields other tools own
  (`zrodla`, `verified`, `updated`, `review`) would be rewritten by a tool that has no
  business with them. So the field goes in as one line of text, and the result is parsed
  back to prove it says what was meant.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass
from typing import Iterable, Iterator

import yaml

# How much header the reader takes before it gives up looking for the closing delimiter. A
# file opening with a horizontal rule and no front matter would otherwise be read to its
# end in search of a header that is not there — exactly the body read this module avoids.
MAX_HEADER_BYTES = 256 * 1024

BOM = b"\xef\xbb\xbf"

# Unknown YAML tags (`thread: !abc:example.local`) would trip safe_load. The linter quotes
# them before parsing (tools/context-lint/lint.py, parse_frontmatter); the same
# pattern here keeps one answer to "does this header parse".
_UNKNOWN_TAG_RE = re.compile(r'(?m)^(\s*[A-Za-z0-9_]+:\s+)(![^\n"\']+?)\s*$')

# A top-level `description:` line whose value is empty, null or an empty quoted string —
# the one shape of an empty field that can be filled in place.
_EMPTY_DESCRIPTION_RE = re.compile(
    rb"^description:[ \t]*(?:\"\"|''|~|null|Null|NULL)?[ \t]*(?:#[^\r\n]*)?(?P<eol>\r?\n)?$")


@dataclass(frozen=True)
class Header:
    """What the top of a file says.

    `present` — the file opens with a front-matter delimiter. `data` — the parsed mapping
    ({} for an empty block), None when there is no header or it cannot be read. `error` —
    why a present header could not be read.
    """

    present: bool
    data: dict | None
    error: str | None = None

    @property
    def description(self) -> str | None:
        """The description as one line, or None when the field is absent, empty or not text."""
        return description_of(self.data)

    def description_problem(self) -> str | None:
        """None when the header carries a non-empty description; otherwise why not, in words."""
        if not self.present:
            return "plik bez nagłówka"
        if self.error:
            return f"nagłówek nie daje się odczytać ({self.error})"
        if "description" not in (self.data or {}):
            return "nagłówek bez pola `description`"
        if description_of(self.data) is None:
            value = (self.data or {}).get("description")
            if isinstance(value, (list, dict)):
                return "pole `description` nie jest tekstem"
            return "pole `description` jest puste — puste pole to brak opisu"
        return None


def description_of(data: dict | None) -> str | None:
    if not data:
        return None
    value = data.get("description")
    if value is None or isinstance(value, (list, dict, bool)):
        return None
    if isinstance(value, (_dt.date, _dt.datetime)):
        value = value.isoformat()
    text = " ".join(str(value).split())
    return text or None


def _is_delimiter(line: bytes) -> bool:
    return line.rstrip(b"\r\n").rstrip(b" \t") == b"---"


def parse_lines(lines: Iterable[bytes]) -> Header:
    """Parse the header from an iterator of lines (bytes, line endings kept).

    Consumes the first line and, when it opens a header, the lines up to and including the
    closing delimiter — nothing after it. Callers rely on that: a file is read no further.
    """
    it: Iterator[bytes] = iter(lines)
    first = next(it, None)
    if first is None:
        return Header(False, None)
    if first.startswith(BOM):
        first = first[len(BOM):]
    if not _is_delimiter(first):
        return Header(False, None)
    body: list[bytes] = []
    size = 0
    for line in it:
        if _is_delimiter(line):
            return _parse_block(b"".join(body))
        size += len(line)
        if size > MAX_HEADER_BYTES:
            return Header(True, None, f"brak zamykającego `---` w pierwszych {MAX_HEADER_BYTES} bajtach")
        body.append(line)
    return Header(True, None, "brak zamykającego `---`")


def _parse_block(block: bytes) -> Header:
    try:
        text = block.decode("utf-8")
    except UnicodeDecodeError:
        return Header(True, None, "nagłówek nie jest zapisany w UTF-8")
    text = _UNKNOWN_TAG_RE.sub(r'\1"\2"', text)
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError) as exc:
        # ValueError too: PyYAML builds an unquoted `2026-02-30` as a date and fails outside
        # YAMLError — the linter learnt that the hard way.
        reason = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
        return Header(True, None, f"YAML: {reason}")
    if data is None:
        return Header(True, {})
    if not isinstance(data, dict):
        return Header(True, None, "nagłówek nie jest mapą pól")
    return Header(True, data)


# `open` is looked up in this module's namespace, so a test can stand a counting double in
# for it and prove how far into a file the reader went.
def read_header(path) -> Header:
    """The header of the file at `path`, read up to its closing delimiter and no further."""
    with open(path, "rb") as fh:
        return parse_lines(iter(fh.readline, b""))


def header_of_bytes(raw: bytes) -> Header:
    """The header of a file held as bytes (a blob from git), parsed line by line."""
    return parse_lines(_iter_lines(raw))


def _iter_lines(raw: bytes) -> Iterator[bytes]:
    start = 0
    while start < len(raw):
        end = raw.find(b"\n", start)
        if end == -1:
            yield raw[start:]
            return
        yield raw[start:end + 1]
        start = end + 1


# --- adding the field ---------------------------------------------------------------------

def yaml_scalar(text: str) -> str:
    """`text` as a one-line YAML scalar that loads back to exactly `text`.

    Plain when YAML reads the plain form back unchanged (most descriptions are ordinary
    sentences), double-quoted otherwise — a colon followed by a space, ` #`, a leading
    indicator, a value YAML would read as a date, a number or a boolean.
    """
    if _plain_is_exact(text):
        return text
    return _double_quoted(text)


def _plain_is_exact(text: str) -> bool:
    if not text or text != text.strip() or any(c in text for c in "\r\n\t"):
        return False
    try:
        loaded = yaml.safe_load("description: " + text)
    except (yaml.YAMLError, ValueError):
        return False
    return isinstance(loaded, dict) and len(loaded) == 1 and loaded.get("description") == text


def _double_quoted(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif code < 0x20 or code == 0x7F or ch in "\u0085  ﻿" or 0xD800 <= code <= 0xDFFF:
            out.append("\\u%04x" % code)
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


class HeaderEditError(Exception):
    """The description could not be added without touching more than one line."""


def add_description(raw: bytes, description: str) -> tuple[bytes, str]:
    """Return `raw` with `description` in its header, and what was done.

    Outcomes: `inserted` — one line added right after the opening delimiter; `created` — the
    file had no header and got one holding only the description; `filled` — an empty
    `description:` line was replaced in place; `kept` — the file already carries a
    non-empty description and is returned unchanged. Raises HeaderEditError when the header
    cannot be read or edited as one line, and when the result would not load back to
    `description` — nothing half-done is ever returned.
    """
    description = " ".join(description.split())
    if not description:
        raise HeaderEditError("pusty opis — nie ma czego wpisać")
    bom = BOM if raw.startswith(BOM) else b""
    body = raw[len(bom):]
    first_end = body.find(b"\n")
    newline = b"\r\n" if first_end > 0 and body[first_end - 1:first_end] == b"\r" else b"\n"
    line = b"description: " + yaml_scalar(description).encode("utf-8")

    header = header_of_bytes(raw)
    if not header.present:
        result = bom + b"---" + newline + line + newline + b"---" + newline + newline + body
        outcome = "created"
    elif header.error:
        raise HeaderEditError(f"nagłówek nie daje się odczytać ({header.error})")
    elif header.description is not None:
        return raw, "kept"
    elif "description" in (header.data or {}):
        lines = list(_iter_lines(body))
        closing = next(i for i in range(1, len(lines)) if _is_delimiter(lines[i]))
        hits = [i for i in range(1, closing) if _EMPTY_DESCRIPTION_RE.match(lines[i])]
        if len(hits) != 1:
            raise HeaderEditError("pole `description` jest puste w kształcie, którego nie da się "
                                  "uzupełnić jedną linią — popraw je ręcznie")
        eol = _EMPTY_DESCRIPTION_RE.match(lines[hits[0]]).group("eol") or b""
        lines[hits[0]] = line + eol
        result = bom + b"".join(lines)
        outcome = "filled"
    else:
        result = bom + body[:first_end + 1] + line + newline + body[first_end + 1:]
        outcome = "inserted"

    check = header_of_bytes(result)
    if check.error or check.description != description:
        raise HeaderEditError("nagłówek po zmianie nie daje z powrotem tego samego opisu — "
                              "plik zostaje bez zmian")
    return result, outcome


def header_only(description: str) -> bytes:
    """The bytes of a new file holding nothing but a header with `description`.

    The smallest file the rules allow: rule 2 of the core asks every new file for a header
    with at least `description`, and a file that is only front matter has no text outside a
    section, so the section standard (`tools/sections/sections.py check`) has nothing to
    report. Used for a subdirectory that describes itself (`README.md`) when it has neither
    an index nor a README to carry the description. Raises HeaderEditError when the result
    would not load back to `description`.
    """
    description = " ".join(description.split())
    if not description:
        raise HeaderEditError("pusty opis — nie ma czego wpisać")
    result = b"---\ndescription: " + yaml_scalar(description).encode("utf-8") + b"\n---\n"
    check = header_of_bytes(result)
    if check.error or check.description != description:
        raise HeaderEditError("nagłówek nowego pliku nie daje z powrotem tego samego opisu")
    return result
