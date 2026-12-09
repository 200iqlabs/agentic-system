"""Migration of descriptions from today's hand-written catalogs into the headers of the files.

A one-off that reverses the direction: the description of a file stops living in the
entity's `catalog.md` and moves into the file's own header, where the generator reads it.
The script moves only what the file system proves and lists the rest for a person; the
control run (the default) writes nothing anywhere.

Reading a hand-written catalog is the hard part, and three findings shape it:

- **A path is relative to the heading of its section.** An entry `` `pipeline-map.md` ``
  under `## data/` means `data/pipeline-map.md`. Resolved from the entity root, most entries
  of this repository's catalogs miss; so the section's heading comes first, the entity root
  only after it, and a path beginning with a top-level directory of the entities
  (`context/`, `departments/`, `company/`) is read from the repository root.
- **Entries come in several shapes** — a bullet opening on a code span, a link or a bold file
  name, and a table row naming the file in one cell and saying what it is in another. Which
  lines are entries, and how a wrapped entry is folded into one, is the linter's answer
  (`catalog_entries`, check #21), imported rather than restated.
- **A catalog names files of other entities.** Such an entry resolves, but the description
  of another entity's file is not this file's to carry — it is reported, never written.

Two more things move besides file descriptions:

- **A file named twice with two descriptions** takes the description of its primary entry
  (a bullet, or the file in the first column of a table) when exactly one description comes
  from primary entries; the rest are navigation rows (`question → file`) whose text answers
  a question rather than saying what the file is. Such files are counted and listed apart,
  with both descriptions, for a person to look over. Without one primary description the
  file waits for a person, as before.
- **A subdirectory the generated section gives one row** (D6) — a directory under a listed
  directory, named on the linter's list of directories catalogued by folder or carrying its
  own index — describes itself, the way a file does: the description the catalog gives it
  goes into the header of its index, else of its `README.md`, else into a new `README.md`
  holding only the header. Directories outside the generated sections stay in the
  hand-written part of the catalog and are not touched.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import json
import posixpath
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import catalog_core as C
import catalog_header as H

# --- the linter's entry reader --------------------------------------------------------------

_LINT = None


def lint_module():
    """The template's linter, for `catalog_entries` — the same reading of a catalog that
    check #21 measures."""
    global _LINT
    if _LINT is None:
        spec = importlib.util.spec_from_file_location("catalog_lint", C.LINT_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        sys.modules["catalog_lint"] = module  # dataclasses look the module up while it loads
        spec.loader.exec_module(module)
        _LINT = module
    return _LINT


# --- reading entries --------------------------------------------------------------------------

HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})[ \t]+(?P<text>.*?)[ \t]*#*[ \t]*$")
LINK_RE = re.compile(r"\[(?P<text>[^\]\n]*)\]\((?P<target><[^>\n]*>|[^()\s]*(?:\([^()\s]*\)[^()\s]*)*)"
                     r"(?:[ \t]+\"[^\"\n]*\")?\)")
CODE_RE = re.compile(r"(?P<fence>`+)(?P<code>.+?)(?P=fence)")
BOLD_RE = re.compile(r"\*\*(?P<bold>[^*`\[\]\n]+?)\*\*")
BULLET_RE = re.compile(r"^[-*+][ \t]+")
EXT_RE = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,9}$")
PATH_CHARS_RE = re.compile(r"[\w.\-/ +@*?~]+")
GLOB_RE = re.compile(r"[*?\[]")
# A heading token stops at the first of these: what follows is the heading's words, not a path.
HEADING_STOP_RE = re.compile(r"[()—–:,;\"'<>\[\]|#]")
SEPARATORS = " \t—–-:"


@dataclass
class Ref:
    kind: str       # "link" | "code" | "bold"
    path: str       # as written (a link's destination decoded)


@dataclass
class Entry:
    catalog: str            # repository path of the catalog
    line: int               # 1-based
    shape: str              # "bullet" | "table"
    primary: bool           # a bullet, or a table row naming the file in its first cell
    indent: int
    ref: Ref
    description: str        # cleaned; "" when the entry says nothing about the file
    base: str | None        # the section's directory, relative to the entity root
    parent: "Entry | None" = None
    resolved: str | None = None
    rule: str | None = None
    naive_hit: bool = False
    category: str = ""      # dowiedziona | niedowiedziona | katalog
    reason: str = ""        # for niedowiedziona: brak-pliku | miedzyencyjne | poza-zakresem | niejednoznaczne
    detail: str = ""


def looks_like_path(text: str) -> bool:
    s = text.strip()
    if not s or len(s) > 300 or "`" in s or s.startswith(("http://", "https://", "mailto:")):
        return False
    if " — " in s or ": " in s:
        return False
    if not PATH_CHARS_RE.fullmatch(s):
        return False
    return s.endswith("/") or bool(EXT_RE.search(s))


def _head_ref(text: str) -> tuple[Ref | None, str]:
    """The reference an entry opens on, and the text after it."""
    opened_bold = text.startswith("**")
    body = text[2:] if opened_bold else text
    m = LINK_RE.match(body)
    if m:
        target = m.group("target").strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        target = unquote(target.split("#", 1)[0])
        if not target or target.startswith(("http://", "https://", "mailto:")):
            return None, text
        rest = body[m.end():]
        if opened_bold and rest.startswith("**"):
            rest = rest[2:]
        if not looks_like_path(target):
            return None, text
        return Ref("link", target), rest
    m = CODE_RE.match(body)
    if m and looks_like_path(m.group("code")):
        rest = body[m.end():]
        if opened_bold and rest.startswith("**"):
            rest = rest[2:]
        return Ref("code", m.group("code").strip()), rest
    m = BOLD_RE.match(text)
    if m and looks_like_path(m.group("bold")):
        return Ref("bold", m.group("bold").strip()), text[m.end():]
    return None, text


def clean_description(text: str) -> str:
    """The description as one line: separators off the front, relative links turned into
    their text, escaped pipes unescaped.

    Links become text because the description is shown in two places with two bases — the
    file's header and the catalog the generator writes — and a relative link is right in at
    most one of them. Absolute links are right in both and stay.
    """
    def unlink(m: re.Match) -> str:
        target = m.group("target").strip().strip("<>")
        if target.startswith(("http://", "https://", "mailto:")):
            return m.group(0)
        return m.group("text")

    text = LINK_RE.sub(unlink, text)
    text = text.replace("\\|", "|")
    text = " ".join(text.split())
    return text.lstrip(SEPARATORS).strip()


def _cells(row: str) -> list[str]:
    body = row.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", body)]


def parse_entry(text: str) -> tuple[str, Ref, str, bool] | None:
    """(shape, reference, description, primary) for one entry text, or None when the entry
    does not open on a file — a bullet of prose, a table row naming no file."""
    if text.startswith("|"):
        cells = _cells(text)
        for i, cell in enumerate(cells):
            ref, _ = _head_ref(cell)
            if ref is None:
                continue
            others = [c for j, c in enumerate(cells) if j > i and c] or \
                     [c for j, c in reversed(list(enumerate(cells))) if j < i and c]
            return "table", ref, clean_description(others[0]) if others else "", i == 0
        return None
    m = BULLET_RE.match(text)
    if not m:
        return None
    ref, rest = _head_ref(text[m.end():])
    if ref is None:
        return None
    return "bullet", ref, clean_description(rest), True


def heading_bases(lines: list[str], entity: str, tree) -> list[str | None]:
    """For every line, the directory (relative to the entity root) its section names — the
    nearest heading above it whose text opens on a path ending with `/`, inherited by the
    headings below it that name none.

    A heading's path is taken as the longest prefix of its text that ends with `/` and names
    an existing directory, read first against the section above it (`### copy/` under
    `## data/` is `data/copy/`), then against the entity root. A one-word path that names no
    directory still sets the section, so its entries can be reported as missing.
    """
    bases: list[str | None] = []
    stack: list[tuple[int, str | None]] = []
    fence = None
    for raw in lines:
        line = raw.rstrip("\r\n")
        fm = C.FENCE_RE.match(line)
        if fm:
            fence = None if fence else fm.group("fence")
        m = HEADING_RE.match(line) if fence is None else None
        if m:
            level = len(m.group("hashes"))
            while stack and stack[-1][0] >= level:
                stack.pop()
            parent = next((b for _, b in reversed(stack) if b is not None), None)
            stack.append((level, _heading_dir(m.group("text"), parent, entity, tree)))
        bases.append(next((b for _, b in reversed(stack) if b is not None), None))
    return bases


def _heading_dir(text: str, parent: str | None, entity: str, tree) -> str | None:
    t = text.strip().lstrip("`*_ ")
    candidates = []
    for i, ch in enumerate(t):
        if ch != "/":
            continue
        prefix = t[:i].replace("`", "").replace("**", "").strip()
        if not prefix or HEADING_STOP_RE.search(prefix):
            break
        candidates.append(prefix)
    for cand in reversed(candidates):
        for base in ([C.join(parent, cand)] if parent else []) + [cand]:
            if tree.is_dir(C.join(entity, base)):
                return base
    if candidates and " " not in candidates[0]:
        return candidates[0]
    return None


def read_entries(catalog: str, raw: bytes, entity: str, tree) -> tuple[list[Entry], int]:
    """The file entries of one catalog, and how many entries named no file at their head."""
    text = raw.decode("utf-8", errors="replace")
    # Numbered the way `catalog_entries` numbers them (str.splitlines), so the line it
    # reports is the line read here; nothing is written back from this reading.
    lines = text.splitlines(keepends=True)
    plain = [ln.rstrip("\r\n") for ln in lines]
    skip = set()
    if plain and plain[0].strip() == "---":
        for i in range(1, len(plain)):
            skip.add(i)
            if plain[i].strip() == "---":
                break
        skip.add(0)
    try:
        for r in C.parse_regions(lines):
            skip.update(range(r.start, r.end + 1))
    except C.MarkerError:
        pass
    bases = heading_bases(lines, entity, tree)
    headings = {i for i, ln in enumerate(plain) if HEADING_RE.match(ln)}
    entries: list[Entry] = []
    stack: list[Entry] = []
    other = 0
    prev = -1
    for n, etext in lint_module().catalog_entries(text):
        idx = n - 1
        if idx in skip:
            continue
        # A heading between two entries ends any nesting: the entry below it has no parent.
        if any(prev < h < idx for h in headings):
            stack.clear()
        prev = idx
        parsed = parse_entry(etext)
        if parsed is None:
            other += 1
            continue
        shape, ref, desc, primary = parsed
        raw_line = plain[idx]
        indent = len(raw_line) - len(raw_line.lstrip(" \t"))
        parent = None
        if shape == "bullet":
            while stack and stack[-1].indent >= indent:
                stack.pop()
            parent = stack[-1] if (stack and indent > 0) else None
        entry = Entry(catalog, n, shape, primary, indent, ref, desc, bases[idx], parent)
        entries.append(entry)
        if shape == "bullet":
            stack.append(entry)
        else:
            stack.clear()
    return entries, other


# --- resolving ----------------------------------------------------------------------------------

def _norm(path: str) -> str | None:
    p = posixpath.normpath(path.replace("\\", "/"))
    if p.startswith("../") or p == ".." or p.startswith("/"):
        return None
    return "" if p == "." else p


def _written(entry: Entry) -> str:
    raw = entry.ref.path.strip()
    while raw.startswith("./"):
        raw = raw[2:]
    return raw


def attempts_for(entry: Entry, entity: str, tops: frozenset[str], root_dirs: frozenset[str]) -> list[tuple[str, str]]:
    """(rule, repository path) to try, in order; the first that exists wins."""
    raw = _written(entry)
    first = raw.lstrip("/").split("/", 1)[0]
    out: list[tuple[str, str]] = []
    if entry.ref.kind == "link":
        out.append(("odnośnik", C.join(entity, raw)))
        if first in tops:
            out.append(("od korzenia repozytorium", raw.lstrip("/")))
        return out
    if first in tops:
        return [("od korzenia repozytorium", raw.lstrip("/"))]
    if entry.parent is not None and entry.parent.resolved:
        out.append(("pozycja nadrzędna", C.join(posixpath.dirname(entry.parent.resolved), raw)))
    if entry.base:
        out.append(("sekcja", C.join(entity, entry.base, raw)))
        # A path that repeats the tail of its section (`pipeline-inputs/x.md` under
        # `### data/pipeline-inputs/`) is relative to a section further up.
        parts = entry.base.split("/")
        for k in range(len(parts) - 1, 0, -1):
            out.append(("sekcja nadrzędna", C.join(entity, "/".join(parts[:k]), raw)))
    out.append(("korzeń encji", C.join(entity, raw)))
    if first in root_dirs:
        out.append(("od korzenia repozytorium", raw.lstrip("/")))
    return out


@dataclass
class Context:
    rules: C.Rules
    repo: C.Repo
    tree: C.WorkTree
    root_dirs: frozenset[str]
    row_limit: int = 1000
    scope: dict[str, set[str]] = field(default_factory=dict)       # entity → files in scope
    instances: dict[str, list[str]] = field(default_factory=dict)  # entity → listed dirs
    dir_rows: dict[str, set[str]] = field(default_factory=dict)    # entity → directory rows

    def prepare(self, entity: str) -> None:
        if entity in self.scope:
            return
        insts = C.listed_dir_instances(self.tree, self.rules, entity, self.repo.nested)
        files, dirs = set(), set()
        for inst in insts:
            for row in C.listing(self.tree, self.rules, inst, nested=self.repo.nested):
                (files if row.kind == "file" else dirs).add(row.rel)
        self.instances[entity], self.scope[entity], self.dir_rows[entity] = insts, files, dirs


def _exists(tree, rel: str | None) -> bool:
    return rel is not None and (tree.is_file(rel) or tree.is_dir(rel))


def resolve(entry: Entry, entity: str, ctx: Context) -> None:
    tree = ctx.tree
    attempts = attempts_for(entry, entity, ctx.repo.tops, ctx.root_dirs)
    # For comparison only: every path read from the entity root, the way a resolver that
    # ignores section headings would read it.
    naive = _norm(C.join(entity, _written(entry)) if entry.ref.kind != "link" else attempts[0][1])
    entry.naive_hit = _exists(tree, naive)

    if GLOB_RE.search(entry.ref.path):
        matches = set()
        for _, cand in attempts:
            cand = _norm(cand)
            if cand is None:
                continue
            directory, pattern = posixpath.split(cand)
            if tree.is_dir(directory):
                _, files = tree.children(directory)
                matches.update(C.join(directory, f) for f in files if fnmatch.fnmatch(f, pattern))
        entry.category, entry.reason = "unproven", "ambiguous"
        entry.detail = f"wzorzec — pasuje {len(matches)} plików"
        return

    for rule, cand in attempts:
        cand = _norm(cand)
        if _exists(tree, cand):
            entry.resolved, entry.rule = cand, rule
            break
    if entry.resolved is None:
        name = posixpath.basename(entry.ref.path.rstrip("/"))
        ctx.prepare(entity)
        hits = sorted(p for p in ctx.scope[entity] if posixpath.basename(p) == name)
        entry.category = "unproven"
        if len(hits) > 1:
            entry.reason, entry.detail = "ambiguous", "kandydaci: " + ", ".join(hits)
        else:
            entry.reason = "no-file"
            entry.detail = f"kandydat po nazwie: {hits[0]}" if hits else "ścieżka nie wskazuje istniejącego pliku"
        return
    classify(entry, entity, ctx)


def classify(entry: Entry, entity: str, ctx: Context) -> None:
    path = entry.resolved
    owner = ctx.repo.owner(path)
    if ctx.tree.is_dir(path):
        entry.category = "directory"
        if owner != entity:
            entry.detail = f"katalog innej encji ({owner})" if owner else "katalog poza encjami"
        return
    if owner != entity:
        entry.category = "unproven"
        if owner:
            entry.reason, entry.detail = "cross-entity", f"plik encji {owner}"
        else:
            entry.reason, entry.detail = "out-of-scope", "plik poza encjami"
        return
    ctx.prepare(entity)
    if path in ctx.scope[entity]:
        entry.category = "proven"
        return
    entry.category, entry.reason = "unproven", "out-of-scope"
    name = posixpath.basename(path)
    in_listed = any(C.under(path, inst) for inst in ctx.instances[entity])
    if not name.endswith(".md"):
        entry.detail = "nie jest plikiem .md"
    elif name.startswith("_") or name in ctx.rules.structural_files:
        entry.detail = "plik strukturalny albo indeks"
    elif in_listed:
        entry.detail = "w podkatalogu z wierszem katalogu"
    else:
        entry.detail = "poza " + " i ".join(f"{d}/" for d in ctx.rules.listed_dirs)


# --- the report ---------------------------------------------------------------------------------

REASONS = ("no-file", "cross-entity", "out-of-scope", "ambiguous")

# Where the description of a subdirectory row goes (D6), in the generator's reading order:
# its index, else its README, else a new README holding only the header.
DIR_TO_INDEX, DIR_TO_README, DIR_NEW_README = "index", "readme", "new-readme"
DIR_HOW = {DIR_TO_INDEX: "do istniejącego indeksu", DIR_TO_README: "do istniejącego README.md",
           DIR_NEW_README: "nowy README.md"}
BY_PRIMARY_OUTCOMES = {
    "to-write": "do zapisu",
    "header-has-it": "nagłówek ma już ten opis",
    "header-has-another": "nagłówek ma inny opis — bez zmian",
    "header-unreadable": "nagłówek nieczytelny — bez zmian",
}
DIR_AFTER_REASONS = {
    "no-entry": "żadna pozycja katalogu nie wskazuje tego podkatalogu",
    "no-description": "pozycja w katalogu bez opisu",
    "conflict": "dwie pozycje o różnych opisach — do rozstrzygnięcia",
    "refused": "nagłówek pliku podkatalogu nieczytelny",
}


@dataclass
class DirPlan:
    """The description of one subdirectory row, and the file it goes into."""
    target: str          # repository path of the file written
    how: str             # DIR_TO_INDEX | DIR_TO_README | DIR_NEW_README
    description: str
    by_primary: bool = False


def choose_description(described: list[Entry]) -> tuple[str | None, bool]:
    """(the description to write, whether a primary entry decided it) for the entries that
    name one path and say something about it.

    One description — that one. Several — the one primary entries give, when they give
    exactly one: a bullet or the file in a table's first column says what the file is, a
    navigation row says which question it answers. Otherwise none: a person decides.
    """
    distinct = sorted({e.description for e in described})
    if not distinct:
        return None, False
    if len(distinct) == 1:
        return distinct[0], False
    primaries = sorted({e.description for e in described if e.primary})
    if len(primaries) == 1:
        return primaries[0], True
    return None, False


def dir_target(tree, rules: C.Rules, rel: str) -> tuple[str, str]:
    """(file, how) a subdirectory's description goes into — the first source the generator
    reads that exists (`C._dir_sources`: the index, then `README.md`), else a new
    `README.md`. Never a new index: an index makes a directory index itself, which changes
    what the linter's check #1 and the generator do with it. A directory listed in
    `generated_indexes` skips its index — a script elsewhere rewrites it, and a description
    written there would vanish at the next run — so its `README.md` takes the description."""
    skip_index = rules.generated_index(rel) is not None
    for name in C._dir_sources(rules):
        if skip_index and name == rules.self_index_marker:
            continue
        path = C.join(rel, name)
        if tree.is_file(path):
            return path, (DIR_TO_INDEX if name == rules.self_index_marker else DIR_TO_README)
    return C.join(rel, "README.md"), DIR_NEW_README


@dataclass
class EntityReport:
    entity: str
    catalog: str | None
    entries: list[Entry] = field(default_factory=list)
    other_entries: int = 0
    scope: list[str] = field(default_factory=list)
    excluded_scope: list[str] = field(default_factory=list)
    plan: dict[str, str] = field(default_factory=dict)          # file → description to write
    same: list[str] = field(default_factory=list)               # header already says the same
    differ: list[dict] = field(default_factory=list)            # header says something else
    conflicts: list[dict] = field(default_factory=list)         # two entries, two descriptions, no one primary
    by_primary: list[dict] = field(default_factory=list)        # two descriptions, one primary — decided by it
    proven_empty: list[str] = field(default_factory=list)       # proven, but no description in the catalog
    unlisted: list[dict] = field(default_factory=list)          # in scope, no entry
    refused: list[dict] = field(default_factory=list)           # proven, but the header cannot be edited
    after: list[str] = field(default_factory=list)              # in scope, still without a description after the write
    long_rows: list[dict] = field(default_factory=list)         # planned descriptions making a row past the linter's limit
    dir_rows: set[str] = field(default_factory=set)             # directory rows a generator would emit
    dir_rows_without_source: list[str] = field(default_factory=list)
    dir_plan: dict[str, DirPlan] = field(default_factory=dict)  # directory → where its description goes
    dir_conflicts: list[dict] = field(default_factory=list)     # a directory named twice, two descriptions
    dir_refused: list[dict] = field(default_factory=list)       # its index or README has an unreadable header
    dir_after: list[dict] = field(default_factory=list)         # directory rows still without a description

    def count(self, category: str, reason: str | None = None) -> int:
        return sum(1 for e in self.entries if e.category == category and (reason is None or e.reason == reason))


def analyse(ctx: Context, entity: str) -> EntityReport:
    catalog = C.join(entity, C.CATALOG)
    report = EntityReport(entity, catalog if ctx.tree.is_file(catalog) else None)
    ctx.prepare(entity)
    report.scope = sorted(p for p in ctx.scope[entity] if not ctx.rules.excluded(p))
    report.excluded_scope = sorted(p for p in ctx.scope[entity] if ctx.rules.excluded(p))
    report.dir_rows = set(ctx.dir_rows[entity])
    report.dir_rows_without_source = sorted(
        d for d in ctx.dir_rows[entity] if C.dir_description(ctx.tree, ctx.rules, d) is None)
    if report.catalog is None:
        report.unlisted = [{"file": p, "described_in_header": bool(ctx.tree.header(p).description)}
                           for p in report.scope]
        report.after = [p for p in report.scope if not ctx.tree.header(p).description]
        report.dir_after = [{"directory": d, "reason": DIR_AFTER_REASONS["no-entry"]}
                            for d in report.dir_rows_without_source]
        return report
    entries, other = read_entries(catalog, ctx.tree.read_bytes(catalog), entity, ctx.tree)
    report.other_entries = other
    for e in entries:
        resolve(e, entity, ctx)
    report.entries = entries

    by_file: dict[str, list[Entry]] = {}
    for e in entries:
        if e.category == "proven":
            by_file.setdefault(e.resolved, []).append(e)
    for path, items in sorted(by_file.items()):
        described = [e for e in items if e.description]
        existing = ctx.tree.header(path).description
        if not described:
            report.proven_empty.append(path)
            continue
        desc, by_primary = choose_description(described)
        if desc is None:
            report.conflicts.append({"file": path, "descriptions": _descriptions(described), "header": existing})
            continue
        header = ctx.tree.header(path)
        if existing is None and header.error:
            report.refused.append({"file": path, "reason": header.error, "catalog": desc})
            outcome = "header-unreadable"
        elif existing is None:
            report.plan[path] = desc
            outcome = "to-write"
            _check_row(report, ctx, entity, C.Row("file", path, "", desc))
        elif existing == desc:
            report.same.append(path)
            outcome = "header-has-it"
        else:
            report.differ.append({"file": path, "header": existing, "catalog": desc})
            outcome = "header-has-another"
        if by_primary:
            report.by_primary.append({"file": path, "kind": "file", "description": desc,
                                      "descriptions": _descriptions(described), "outcome": outcome})
    listed = set(by_file)
    report.unlisted = [{"file": p, "described_in_header": bool(ctx.tree.header(p).description)}
                       for p in report.scope if p not in listed]
    report.after = [p for p in report.scope if p not in report.plan and not ctx.tree.header(p).description]
    plan_directory_rows(report, ctx, entity)
    return report


def _descriptions(described: list[Entry]) -> list[dict]:
    return [{"line": e.line, "description": e.description, "primary": e.primary} for e in described]


def _check_row(report: EntityReport, ctx: Context, entity: str, row: C.Row) -> None:
    """Note a planned description that makes its generated row longer than the linter's
    limit for a catalog entry (check #21) — the row is rendered the way the generator
    renders it, relative to the listed directory holding it."""
    inst = next((i for i in ctx.instances[entity] if C.under(row.rel, i) and row.rel != i),
                posixpath.dirname(row.rel))
    row.name = posixpath.relpath(row.rel, inst) + ("/" if row.kind == "dir" else "")
    rendered = C.render_row(row, entity)
    if len(rendered) > ctx.row_limit:
        report.long_rows.append({"file": row.rel + ("/" if row.kind == "dir" else ""), "chars": len(rendered)})


def plan_directory_rows(report: EntityReport, ctx: Context, entity: str) -> None:
    """D6: a subdirectory the generated section gives one row, with no description of its
    own (no index or README carrying one), takes the description its catalog entry gives.

    Only entries resolving to such a row count — the rows the generator would emit, which
    `listing` decides by the generator's own rule. An entry naming a directory outside the
    generated sections (`skills/`, `extensions/` at the entity root) stays in the
    hand-written part of the catalog and is not touched.
    """
    by_dir: dict[str, list[Entry]] = {}
    for e in report.entries:
        if e.category == "directory" and e.resolved in report.dir_rows:
            by_dir.setdefault(e.resolved, []).append(e)
    reasons: dict[str, str] = {}
    for d in report.dir_rows_without_source:
        items = by_dir.get(d)
        if not items:
            reasons[d] = "no-entry"
            continue
        described = [e for e in items if e.description]
        if not described:
            reasons[d] = "no-description"
            continue
        desc, by_primary = choose_description(described)
        if desc is None:
            report.dir_conflicts.append({"directory": d, "descriptions": _descriptions(described)})
            reasons[d] = "conflict"
            continue
        target, how = dir_target(ctx.tree, ctx.rules, d)
        header = ctx.tree.header(target) if how != DIR_NEW_README else None
        if header is not None and header.error:
            report.dir_refused.append({"directory": d, "file": target, "reason": header.error, "description": desc})
            reasons[d] = "refused"
            continue
        report.dir_plan[d] = DirPlan(target, how, desc, by_primary)
        _check_row(report, ctx, entity, C.Row("dir", d, "", desc))
        if by_primary:
            report.by_primary.append({"file": d + "/", "kind": "directory", "description": desc,
                                      "descriptions": _descriptions(described), "outcome": "to-write"})
    report.dir_after = [{"directory": d, "reason": DIR_AFTER_REASONS[r]} for d, r in sorted(reasons.items())]


def summary_of(report: EntityReport) -> dict:
    entries = report.entries
    dir_entries = [e for e in entries if e.category == "directory"]
    dir_in_rows = [e for e in dir_entries if e.resolved in report.dir_rows]
    return {
        "entity": report.entity,
        "catalog": report.catalog,
        "entries": len(entries),
        "proven": report.count("proven"),
        "unproven": report.count("unproven"),
        **{f"unproven_{r}": report.count("unproven", r) for r in REASONS},
        "directories": len(dir_entries),
        "directories_as_row": len(dir_in_rows),
        "directories_as_row_without_source": sum(
            1 for e in dir_in_rows if e.resolved in report.dir_rows_without_source),
        "hits_section_rule": sum(1 for e in entries if e.resolved is not None),
        "hits_naive": sum(1 for e in entries if e.naive_hit),
        "entries_without_link": sum(1 for e in entries if e.ref.kind != "link"),
        "hits_section_rule_without_link": sum(1 for e in entries if e.ref.kind != "link" and e.resolved is not None),
        "hits_naive_without_link": sum(1 for e in entries if e.ref.kind != "link" and e.naive_hit),
        "out_of_scope_details": _detail_counts(entries, "out-of-scope"),
        "rules": _rule_counts(entries),
        "rows_without_leading_file": report.other_entries,
        "files_in_scope": len(report.scope),
        "files_excluded": len(report.excluded_scope),
        "to_write": len(report.plan),
        "to_write_in_excluded_subtree": sum(1 for p in report.plan if p in set(report.excluded_scope)),
        "description_same": len(report.same),
        "description_differs": len(report.differ),
        "two_entries_two_descriptions": len(report.conflicts),
        "decided_by_primary": sum(1 for b in report.by_primary if b["kind"] == "file"),
        "decided_by_primary_to_write": sum(
            1 for b in report.by_primary if b["kind"] == "file" and b["outcome"] == "to-write"),
        "directories_decided_by_primary": sum(1 for b in report.by_primary if b["kind"] == "directory"),
        "refused_unreadable_header": len(report.refused),
        "to_write_row_over_limit": len(report.long_rows),
        "undescribed_after": len(report.after),
        "proven_without_catalog_description": len(report.proven_empty),
        "in_scope_without_entry": len(report.unlisted),
        "in_scope_without_entry_or_description": sum(1 for u in report.unlisted if not u["described_in_header"]),
        "directory_rows_without_source": len(report.dir_rows_without_source),
        "directories_to_index": sum(1 for p in report.dir_plan.values() if p.how == DIR_TO_INDEX),
        "directories_to_readme": sum(1 for p in report.dir_plan.values() if p.how == DIR_TO_README),
        "directories_new_readme": sum(1 for p in report.dir_plan.values() if p.how == DIR_NEW_README),
        "directories_two_descriptions": len(report.dir_conflicts),
        "directories_refused_unreadable_header": len(report.dir_refused),
        "directory_rows_undescribed_after": len(report.dir_after),
    }


def _detail_counts(entries: list[Entry], reason: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in entries:
        if e.category == "unproven" and e.reason == reason:
            out[e.detail] = out.get(e.detail, 0) + 1
    return dict(sorted(out.items()))


def _rule_counts(entries: list[Entry]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in entries:
        if e.rule:
            out[e.rule] = out.get(e.rule, 0) + 1
    return dict(sorted(out.items()))


def build(rules: C.Rules, repo: C.Repo, entities: list[str] | None = None) -> tuple[list[EntityReport], Context]:
    tree = C.WorkTree(rules.root)
    root_dirs = frozenset(tree.children("")[0])
    ctx = Context(rules, repo, tree, root_dirs, C.row_limit(rules))
    reports = []
    for entity in entities or repo.entities:
        reports.append(analyse(ctx, entity))
    return reports, ctx


def totals(summaries: list[dict]) -> dict:
    out: dict = {}
    for s in summaries:
        for k, v in s.items():
            if isinstance(v, int):
                out[k] = out.get(k, 0) + v
            elif isinstance(v, dict):
                bucket = out.setdefault(k, {})
                for kk, vv in v.items():
                    bucket[kk] = bucket.get(kk, 0) + vv
    return out


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f} %" if whole else "—"


def text_report(reports: list[EntityReport], limit: int | None, written: dict | None = None,
                index_name: str = "_index.md") -> str:
    summaries = [summary_of(r) for r in reports]
    tot = totals(summaries)
    out = ["# Migracja opisów — przebieg " + ("z zapisem" if written is not None else "kontrolny (nic nie zapisano)"), ""]
    out.append("## Na encję")
    out.append("")
    out.append("| Encja | Pozycje | Dowiedzione | Niedowiedzione | Katalogi | Do zapisu | Opis różny | Dwie pozycje | W zakresie bez pozycji (bez opisu) |")
    out.append("|---|---|---|---|---|---|---|---|---|")
    for s in summaries:
        out.append(f"| {s['entity']} | {s['entries']} | {s['proven']} | {s['unproven']} | {s['directories']} | "
                   f"{s['to_write']} | {s['description_differs']} | {s['two_entries_two_descriptions']} | "
                   f"{s['in_scope_without_entry']} ({s['in_scope_without_entry_or_description']}) |")
    out.append("")
    out.append("## Łącznie")
    out.append("")
    n = tot.get("entries", 0)
    out.append(f"- pozycje: {n}; dowiedzione: {tot.get('proven', 0)}; niedowiedzione: {tot.get('unproven', 0)} "
               f"(" + ", ".join(f"{r}: {tot.get('unproven_' + r, 0)}" for r in REASONS) + f"); katalogi: {tot.get('directories', 0)}")
    out.append(f"- trafialność (ścieżka wskazuje istniejący plik albo katalog): reguła sekcji {tot.get('hits_section_rule', 0)}/{n} "
               f"= {_pct(tot.get('hits_section_rule', 0), n)}; naiwnie od korzenia encji {tot.get('hits_naive', 0)}/{n} "
               f"= {_pct(tot.get('hits_naive', 0), n)}")
    m = tot.get("entries_without_link", 0)
    out.append(f"- z tego pozycje bez odnośnika (ścieżka w code spanie albo pogrubieniu — tu reguła sekcji ma znaczenie): "
               f"reguła sekcji {tot.get('hits_section_rule_without_link', 0)}/{m} = {_pct(tot.get('hits_section_rule_without_link', 0), m)}; "
               f"naiwnie {tot.get('hits_naive_without_link', 0)}/{m} = {_pct(tot.get('hits_naive_without_link', 0), m)}")
    out.append("- trafienia według reguły: " + ", ".join(f"{k} {v}" for k, v in (tot.get("rules") or {}).items()))
    out.append("- poza zakresem według przyczyny: " + ", ".join(f"{k} {v}" for k, v in (tot.get("out_of_scope_details") or {}).items()))
    out.append(f"- wiersze katalogu bez pliku na początku (proza, nie pozycja): {tot.get('rows_without_leading_file', 0)}")
    out.append(f"- pliki w zakresie: {tot.get('files_in_scope', 0)} (+{tot.get('files_excluded', 0)} w poddrzewach wyłączonych z wymogu)")
    out.append(f"- opis do wpisania do nagłówka: {tot.get('to_write', 0)} plików (w tym {tot.get('decided_by_primary_to_write', 0)} "
               f"rozstrzygniętych pozycją główną i {tot.get('to_write_in_excluded_subtree', 0)} w poddrzewie wyłączonym z wymogu)")
    out.append(f"- nagłówek ma już opis: zgodny z katalogiem {tot.get('description_same', 0)}, różny {tot.get('description_differs', 0)} (do rozstrzygnięcia, nie nadpisywany)")
    out.append(f"- pliki z dwiema pozycjami o różnych opisach: rozstrzygnięte pozycją główną {tot.get('decided_by_primary', 0)} "
               f"(jeden opis z pozycji głównych — wiersza punktowanego albo pliku w pierwszej kolumnie tabeli; z tego do zapisu "
               f"{tot.get('decided_by_primary_to_write', 0)}, reszta ma już opis w nagłówku albo nagłówek nieczytelny; lista z obydwoma opisami niżej, do przejrzenia), "
               f"do rozstrzygnięcia {tot.get('two_entries_two_descriptions', 0)} (bez jednego opisu z pozycji głównych — nie zapisywane)")
    out.append(f"- dowiedzione, ale nagłówek pliku nie daje się odczytać — zapis odmówiony: {tot.get('refused_unreadable_header', 0)}")
    out.append(f"- opisy do zapisu, z którymi wiersz sekcji generowanej przekroczy próg długości pozycji katalogu (check #21): {tot.get('to_write_row_over_limit', 0)}")
    out.append(f"- **po zapisie bez opisu zostanie {tot.get('undescribed_after', 0)} plików w zakresie** — tyle znalezisk dałoby sprawdzenie opisu (pliki bez pozycji, pozycje do rozstrzygnięcia, nagłówki nieczytelne)")
    out.append(f"- dowiedzione, ale katalog nie mówi o nich nic: {tot.get('proven_without_catalog_description', 0)}")
    out.append(f"- pliki w zakresie bez pozycji w katalogu: {tot.get('in_scope_without_entry', 0)}, z tego bez opisu w nagłówku: {tot.get('in_scope_without_entry_or_description', 0)}")
    out.append(f"- pozycje wskazujące katalog: {tot.get('directories', 0)}; z nich wiersz katalogu w sekcji generowanej: {tot.get('directories_as_row', 0)}, "
               f"bez źródła opisu (`_index.md`/`README.md` z `description`): {tot.get('directories_as_row_without_source', 0)}")
    out.append(f"- wiersze katalogów, które wystawiłby generator, bez źródła opisu: {tot.get('directory_rows_without_source', 0)}")
    out.append(f"- opisy wierszy podkatalogów z katalogu (D6): do istniejącego `{index_name}` {tot.get('directories_to_index', 0)}, "
               f"do istniejącego `README.md` {tot.get('directories_to_readme', 0)}, nowy `README.md` {tot.get('directories_new_readme', 0)} "
               f"(w tym rozstrzygnięte pozycją główną {tot.get('directories_decided_by_primary', 0)}); "
               f"dwie pozycje o różnych opisach — do rozstrzygnięcia {tot.get('directories_two_descriptions', 0)}; "
               f"nagłówek pliku podkatalogu nieczytelny {tot.get('directories_refused_unreadable_header', 0)}")
    out.append(f"- **po zapisie bez opisu zostanie {tot.get('directory_rows_undescribed_after', 0)} wierszy podkatalogów** — "
               f"katalog dziś ich nie opisuje albo opis czeka na rozstrzygnięcie; dostaną opis w fali podagentów (D7), lista niżej")
    if written is not None:
        out.append(f"- zapisano: " + ", ".join(f"{k} {v}" for k, v in sorted(written.items())))
    out.append("")

    out.append("## Niedowiedzione według powodu")
    out.append("")
    for reason in REASONS:
        items = [(r.entity, e) for r in reports for e in r.entries if e.category == "unproven" and e.reason == reason]
        out.append(f"### {reason} ({len(items)})")
        out.append("")
        shown = items if limit is None else items[:limit]
        for entity, e in shown:
            out.append(f"- `{e.catalog}:{e.line}` `{e.ref.path}` — {e.detail}")
        if len(shown) < len(items):
            out.append(f"- … i {len(items) - len(shown)} więcej")
        out.append("")

    def listing(title: str, rows: list[str]) -> None:
        out.append(f"## {title} ({len(rows)})")
        out.append("")
        shown = rows if limit is None else rows[:limit]
        out.extend(shown)
        if len(shown) < len(rows):
            out.append(f"- … i {len(rows) - len(shown)} więcej")
        out.append("")

    listing("Nagłówek ma inny opis niż katalog — do rozstrzygnięcia",
            [f"- `{d['file']}` — nagłówek: {d['header']} · katalog: {d['catalog']}" for r in reports for d in r.differ])
    def both(opisy: list[dict]) -> str:
        return " · ".join(f"l.{o['line']}{' (główna)' if o['primary'] else ''}: {o['description']}" for o in opisy)

    listing("Rozstrzygnięte pozycją główną — do przejrzenia",
            [f"- `{b['file']}` [{BY_PRIMARY_OUTCOMES[b['outcome']]}] — {both(b['descriptions'])}"
             for r in reports for b in r.by_primary])
    listing("Dwie pozycje o różnych opisach — do rozstrzygnięcia",
            [f"- `{c['file']}` — {both(c['descriptions'])}" for r in reports for c in r.conflicts]
            + [f"- `{c['directory']}/` — {both(c['descriptions'])}" for r in reports for c in r.dir_conflicts])
    listing("Nagłówek nieczytelny — opis nie może wejść",
            [f"- `{d['file']}` — {d['reason']}" for r in reports for d in r.refused]
            + [f"- `{d['file']}` (opis podkatalogu `{d['directory']}/`) — {d['reason']}" for r in reports for d in r.dir_refused])
    listing("Opisy wierszy podkatalogów do wpisania",
            [f"- `{d}/` → `{p.target}` ({DIR_HOW[p.how]}) — {p.description}"
             for r in reports for d, p in sorted(r.dir_plan.items())])
    listing("Wiersze podkatalogów bez opisu po zapisie",
            [f"- `{a['directory']}/` — {a['reason']}" for r in reports for a in r.dir_after])
    return "\n".join(out).rstrip() + "\n"


def json_report(reports: list[EntityReport], written: dict | None = None) -> str:
    summaries = [summary_of(r) for r in reports]
    payload = {
        "write": written is not None,
        "totals": totals(summaries),
        "written": written,
        "entities": [],
    }
    for r, s in zip(reports, summaries):
        payload["entities"].append({
            **s,
            "unproven_list": [
                {"line": e.line, "entry": e.ref.path, "reason": e.reason, "detail": e.detail}
                for e in r.entries if e.category == "unproven"],
            "directories_list": [{"line": e.line, "entry": e.ref.path, "directory": e.resolved, "detail": e.detail}
                               for e in r.entries if e.category == "directory"],
            "to_write_list": r.plan,
            "description_differs_list": r.differ,
            "two_entries_list": r.conflicts,
            "decided_by_primary_list": r.by_primary,
            "directories_to_write_list": {d: {"file": p.target, "how": p.how, "description": p.description,
                                                "by_primary": p.by_primary}
                                            for d, p in sorted(r.dir_plan.items())},
            "directories_two_entries_list": r.dir_conflicts,
            "directories_refused_list": r.dir_refused,
            "directory_rows_undescribed_after_list": r.dir_after,
            "in_scope_without_entry_list": r.unlisted,
            "proven_without_catalog_description_list": r.proven_empty,
            "refused_list": r.refused,
            "row_over_limit_list": r.long_rows,
            "undescribed_after_list": r.after,
        })
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


# --- writing ------------------------------------------------------------------------------------

def dirty_paths(root: Path) -> set[str] | None:
    """Paths with uncommitted changes (untracked included), or None outside a git repository —
    a file another session is working on is not written into."""
    proc = subprocess.run(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                          cwd=root, capture_output=True)
    if proc.returncode != 0:
        return None
    out: set[str] = set()
    records = proc.stdout.split(b"\0")
    i = 0
    while i < len(records):
        rec = records[i]
        i += 1
        if len(rec) < 4:
            continue
        status, path = rec[:2].decode("ascii", "replace"), rec[3:].decode("utf-8", "surrogateescape")
        out.add(path)
        if "R" in status or "C" in status:
            if i < len(records):
                out.add(records[i].decode("utf-8", "surrogateescape"))
                i += 1
    return out


def write(reports: list[EntityReport], ctx: Context) -> dict[str, int]:
    """Put each planned description into its file's header, one line per file — the files'
    own descriptions, and the descriptions of subdirectory rows into the subdirectory's
    index or README (a new README holding only the header when it has neither).

    An entity whose catalog has uncommitted changes waits, and so does a file with
    uncommitted changes of its own: another session's work in progress is not written into.
    Counts for subdirectories carry the prefix `directory-`.
    """
    dirty = dirty_paths(ctx.rules.root)
    counts: dict[str, int] = {}

    def bump(key: str) -> None:
        counts[key] = counts.get(key, 0) + 1

    def put(path: str, desc: str, prefix: str = "") -> None:
        if dirty is not None and path in dirty:
            bump(prefix + "waits-uncommitted-file")
            return
        target = ctx.rules.root / path
        raw = target.read_bytes()
        try:
            new, outcome = H.add_description(raw, desc)
        except H.HeaderEditError:
            bump(prefix + "refused-header")
            return
        if new != raw:
            target.write_bytes(new)
        bump(prefix + (f"{posixpath.basename(path)}-{outcome}" if prefix else outcome))

    def create(path: str, desc: str) -> None:
        # A path git reports is one somebody is working on — a README deleted and not yet
        # committed included; it is not recreated behind their back.
        if dirty is not None and path in dirty:
            bump("directory-waits-uncommitted-file")
            return
        try:
            data = H.header_only(desc)
        except H.HeaderEditError:
            bump("directory-refused-header")
            return
        try:
            with open(ctx.rules.root / path, "xb") as fh:   # never over a file that appeared meanwhile
                fh.write(data)
        except FileExistsError:
            bump("directory-refused-file-exists")
            return
        bump("directory-new-README.md")

    for report in reports:
        if not report.plan and not report.dir_plan:
            continue
        if dirty is not None and report.catalog in dirty:
            for _ in report.plan:
                bump("waits-uncommitted-catalog")
            for _ in report.dir_plan:
                bump("directory-waits-uncommitted-catalog")
            continue
        for path, desc in sorted(report.plan.items()):
            put(path, desc)
        for _d, item in sorted(report.dir_plan.items()):
            if item.how == DIR_NEW_README:
                create(item.target, item.description)
            else:
                put(item.target, item.description, "directory-")
    return counts
