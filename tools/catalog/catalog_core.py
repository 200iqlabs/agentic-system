"""What the catalog tool knows: where entities are, what a listed directory lists, how a
generated section is found and rendered, and which files owe a description.

Shared by the generator, the description check and the migration (`catalog.py`,
`catalog_migrate.py`), so the three cannot disagree about which files a section lists —
the check's scope is exactly the set of files a section would list per file.

Nothing here decides a rule of its own that another file already owns:

- where the entities are — the layout module every tool asks (`tools/tasks/layout.py`);
- which subdirectories get one row instead of one row per file, and which file names are
  structural — the linter's configuration (`catalog_exclude_dirs`, `self_index_marker`,
  `structural_files`), read from it, never copied here;
- which directories owe descriptions, and which subtrees are exempt and why — this tool's
  own `config.yaml`;
- how large a catalog may grow before its sections fold subdirectories into one row each —
  the size limits of the linter (`file_size:` in its configuration, check #35): the limit of
  the kind this tool's `size_kind` names, `warn_at` and `clean_to`.
"""

from __future__ import annotations

import os
import posixpath
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import yaml

import catalog_header as H

# The repository this file lies in: where the shared code it imports is found. The data it
# works on lies under `root`, which defaults to the same place but is a parameter — a test
# points it at a throwaway tree.
TOOL_REPO = Path(__file__).resolve().parents[2]
LAYOUT_DIR = TOOL_REPO / "tools" / "tasks"
LINT_SCRIPT = TOOL_REPO / "tools" / "context-lint" / "lint.py"
DEFAULT_CONFIG_REL = "tools/catalog/config.yaml"
CATALOG = "catalog.md"

# `<!-- AUTO-CATALOG:START <dir> -->` … `<!-- AUTO-CATALOG:END -->`. The name differs from the
# board's `AUTO` on purpose: a different generator owns each, and neither may take the
# other's region for its own.
MARKER_TOKEN = "AUTO-CATALOG:"
START_RE = re.compile(r"^[ \t]*<!--[ \t]*AUTO-CATALOG:START[ \t]+(?P<dir>[^\s>]+)[ \t]*-->[ \t]*$")
END_RE = re.compile(r"^[ \t]*<!--[ \t]*AUTO-CATALOG:END[ \t]*-->[ \t]*$")
FENCE_RE = re.compile(r"^[ ]{0,3}(?P<fence>`{3,}|~{3,})")


class ConfigError(Exception):
    """The configuration cannot be used — the tool says why and does nothing."""


class MarkerError(Exception):
    """The markers of a catalog are malformed — the file is left as it is."""


class Unprepared(Exception):
    """The catalog carries no AUTO-CATALOG markers yet."""


# --- configuration ------------------------------------------------------------------------

@dataclass(frozen=True)
class Rules:
    """The settings every part of the tool reads, from this tool's config and the linter's."""

    root: Path
    listed_dirs: tuple[str, ...]
    description_exclude: dict[str, str]
    exclude_dirs: frozenset[str]
    self_index_marker: str | None
    structural_files: frozenset[str]
    schema_path: Path
    lint_config_path: Path
    # Directories whose `_index.md` a script outside this repository regenerates: the migration
    # never writes a description there (path → reason). Defaulted so a Rules built by hand needs
    # no mention of it.
    generated_indexes: dict[str, str] = field(default_factory=dict)
    # The size limits of the linter (`file_size:` of its configuration) and the `id` of the kind
    # in them that limits `catalog.md` (`size_kind` of this tool's config). Either missing: no
    # section is ever folded. Defaulted for the same reason as `generated_indexes`.
    file_size_path: Path | None = None
    size_kind: str | None = None

    def listed_file(self, name: str) -> bool:
        """A file a section lists by itself: Markdown, not an index or template file
        (`_*`), not a structural file of the entity."""
        return (name.endswith(".md") and not name.startswith(("_", "."))
                and name not in self.structural_files)

    def excluded(self, rel: str) -> str | None:
        """The configured exemption covering `rel`, or None."""
        for path in self.description_exclude:
            if rel == path or rel.startswith(path + "/"):
                return path
        return None

    def generated_index(self, rel: str) -> str | None:
        """The reason `rel`'s `_index.md` is generated elsewhere, or None. An exact match:
        the exemption names one directory, not the subtree beneath it."""
        return self.generated_indexes.get(rel)


def load_rules(root: Path, config_path: Path | None = None) -> Rules:
    root = Path(root).resolve()
    config_path = Path(config_path) if config_path else root / DEFAULT_CONFIG_REL
    try:
        cfg = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"konfiguracja {config_path} nie daje się wczytać: {exc}") from exc
    if not isinstance(cfg, dict):
        raise ConfigError(f"konfiguracja {config_path} nie jest mapą pól")

    listed = cfg.get("listed_dirs") or []
    if not isinstance(listed, list) or not all(isinstance(d, str) and d and "/" not in d for d in listed):
        raise ConfigError("`listed_dirs` musi być listą nazw katalogów (bez ukośników)")

    raw_exclude = cfg.get("description_exclude") or {}
    if not isinstance(raw_exclude, dict):
        raise ConfigError("`description_exclude` musi mapować ścieżkę na powód wyłączenia")
    exclude: dict[str, str] = {}
    for path, reason in raw_exclude.items():
        norm = str(path).replace("\\", "/").strip("/")
        if not str(reason or "").strip():
            # The same bargain the linter strikes for its exemptions: one with no reason is
            # indistinguishable from an oversight, and nobody can later tell if it still holds.
            raise ConfigError(f"`description_exclude`: wyjątek `{norm}` bez powodu — "
                              "wyjątek bez powodu jest nieodróżnialny od przeoczenia; dopisz powód "
                              "albo usuń wpis")
        exclude[norm] = str(reason).strip()

    raw_generated = cfg.get("generated_indexes") or {}
    if not isinstance(raw_generated, dict):
        raise ConfigError("`generated_indexes` musi mapować ścieżkę katalogu na powód")
    generated: dict[str, str] = {}
    for path, reason in raw_generated.items():
        norm = str(path).replace("\\", "/").strip("/")
        if not str(reason or "").strip():
            # Same bargain as `description_exclude`: a reason-less entry cannot be told from an
            # oversight, and nobody can later decide whether it still holds.
            raise ConfigError(f"`generated_indexes`: wpis `{norm}` bez powodu — wpis bez powodu jest "
                              "nieodróżnialny od przeoczenia; dopisz powód albo usuń wpis")
        generated[norm] = str(reason).strip()

    raw_kind = cfg.get("size_kind")
    if raw_kind is not None and (not isinstance(raw_kind, str) or not raw_kind.strip()):
        raise ConfigError("`size_kind` musi być identyfikatorem rodzaju pliku z limitów rozmiaru lintera "
                          "(pole `id` w `kinds` pliku `file_size:`)")

    for key in ("lint_config", "task_schema"):
        if not cfg.get(key):
            raise ConfigError(f"konfiguracja nie podaje `{key}`")
    lint_config_path = root / str(cfg["lint_config"])
    schema_path = root / str(cfg["task_schema"])
    try:
        lint_cfg = yaml.safe_load(lint_config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"konfiguracja lintera {lint_config_path} nie daje się wczytać: {exc}") from exc
    if not schema_path.is_file():
        raise ConfigError(f"kontrakt zadań {schema_path} nie istnieje — bez niego nie wiadomo, gdzie są encje")

    return Rules(
        root=root,
        listed_dirs=tuple(listed),
        description_exclude=exclude,
        exclude_dirs=frozenset(str(d) for d in (lint_cfg.get("catalog_exclude_dirs") or [])),
        self_index_marker=(str(lint_cfg["self_index_marker"]) if lint_cfg.get("self_index_marker") else None),
        structural_files=frozenset(str(f) for f in (lint_cfg.get("structural_files") or [])),
        schema_path=schema_path,
        lint_config_path=lint_config_path,
        generated_indexes=generated,
        file_size_path=(root / str(lint_cfg["file_size"])) if lint_cfg.get("file_size") else None,
        size_kind=raw_kind.strip() if raw_kind else None,
    )


# --- entities -----------------------------------------------------------------------------

def layout_module():
    if str(LAYOUT_DIR) not in sys.path:
        sys.path.insert(0, str(LAYOUT_DIR))
    import layout  # noqa: E402 — the one answer to "where are the entities"
    return layout


@dataclass
class Repo:
    """The entities of the repository at `root`, as the layout module resolves them."""

    root: Path
    entities: list[str]
    nested: frozenset[str]
    tops: frozenset[str]
    problems: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, rules: Rules) -> "Repo":
        layout = layout_module()
        lay = layout.load(rules.root, layout.load_schema(rules.schema_path))
        folder = lay.folder_entities()
        entities = sorted(_rel(rules.root, e) for e in folder)
        nested = frozenset(_rel(rules.root, p) for e in folder for p in lay.nested_entities(e))
        tops = frozenset(e.split("/", 1)[0] for e in entities)
        return cls(rules.root, entities, nested, tops, list(lay.problems))

    def owner(self, rel: str) -> str | None:
        """The innermost entity holding `rel` (a project before its department)."""
        best = None
        for e in self.entities:
            if rel == e or rel.startswith(e + "/"):
                if best is None or len(e) > len(best):
                    best = e
        return best

    def entity_arg(self, raw: str) -> str:
        """An entity named on the command line, as a repository path — or ConfigError."""
        path = Path(raw)
        if not path.is_absolute():
            path = self.root / path
        rel = _rel(self.root, path.resolve()) if path.exists() else raw.replace("\\", "/").strip("/")
        if rel not in self.entities:
            raise ConfigError(f"`{raw}` nie jest encją w układzie z kontraktu zadań")
        return rel


def _rel(root: Path, path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def join(*parts: str) -> str:
    return "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def under(rel: str, base: str) -> bool:
    return rel == base or rel.startswith(base + "/")


# --- trees: the working tree, or a git index / commit -------------------------------------

class WorkTree:
    """The files on disk under `root`."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._headers: dict[str, H.Header] = {}

    def is_dir(self, rel: str) -> bool:
        return (self.root / rel).is_dir()

    def is_file(self, rel: str) -> bool:
        return (self.root / rel).is_file()

    def children(self, rel: str) -> tuple[list[str], list[str]]:
        dirs, files = [], []
        try:
            with os.scandir(self.root / rel) as it:
                for e in it:
                    if e.name.startswith("."):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        dirs.append(e.name)
                    elif e.is_file():
                        files.append(e.name)
        except OSError:
            pass
        return sorted(dirs), sorted(files)

    def prefetch(self, rels) -> None:
        return None

    def header(self, rel: str) -> H.Header:
        if rel not in self._headers:
            try:
                self._headers[rel] = H.read_header(self.root / rel)
            except OSError as exc:
                self._headers[rel] = H.Header(False, None, f"nie da się otworzyć: {exc}")
        return self._headers[rel]

    def read_bytes(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()


class GitTree:
    """The files of a git index or commit: `entries` maps path → (mode, object id).

    Headers come from blobs, parsed line by line up to the closing delimiter like a file on
    disk; blobs are fetched in batches through `cat_file` (a callable taking object ids and
    returning id → bytes), so a section costs one git process, not one per file.
    """

    def __init__(self, entries: dict[str, tuple[str, str]], cat_file):
        self.entries = entries
        self._cat_file = cat_file
        self._dirs: dict[str, tuple[set, set]] = {"": (set(), set())}
        for path in entries:
            parts = path.split("/")
            for i in range(len(parts) - 1):
                parent = "/".join(parts[:i])
                self._dirs.setdefault(parent, (set(), set()))[0].add(parts[i])
                self._dirs.setdefault("/".join(parts[:i + 1]), (set(), set()))
            self._dirs.setdefault("/".join(parts[:-1]), (set(), set()))[1].add(parts[-1])
        self._headers: dict[str, H.Header] = {}
        self._bytes: dict[str, bytes] = {}

    def is_dir(self, rel: str) -> bool:
        return rel.strip("/") in self._dirs

    def is_file(self, rel: str) -> bool:
        return rel in self.entries

    def children(self, rel: str) -> tuple[list[str], list[str]]:
        dirs, files = self._dirs.get(rel.strip("/"), (set(), set()))
        return (sorted(d for d in dirs if not d.startswith(".")),
                sorted(f for f in files if not f.startswith(".")))

    def prefetch(self, rels, keep_bytes: bool = False) -> None:
        wanted = [r for r in rels if r in self.entries
                  and (r not in self._bytes if keep_bytes else r not in self._headers)]
        if not wanted:
            return
        blobs = self._cat_file([self.entries[r][1] for r in wanted])
        for r in wanted:
            raw = blobs.get(self.entries[r][1])
            if raw is None:
                self._headers[r] = H.Header(False, None, "obiekt niedostępny w repozytorium")
                continue
            if keep_bytes:
                self._bytes[r] = raw
            # From a blob only the header is parsed; the rest of its bytes is never decoded.
            self._headers[r] = H.header_of_bytes(raw)

    def header(self, rel: str) -> H.Header:
        if rel not in self._headers:
            self.prefetch([rel])
        return self._headers.get(rel, H.Header(False, None, "brak pliku"))

    def read_bytes(self, rel: str) -> bytes:
        if rel not in self._bytes:
            self.prefetch([rel], keep_bytes=True)
        if rel not in self._bytes:
            raise OSError(f"{rel}: brak w drzewie")
        return self._bytes[rel]


def cat_file_batch(git):
    """A `cat_file` for GitTree on top of a `git(*args, input=bytes) -> bytes` runner."""

    def fetch(shas: list[str]) -> dict[str, bytes]:
        out = git("cat-file", "--batch", input="".join(f"{s}\n" for s in shas).encode("ascii"))
        found: dict[str, bytes] = {}
        pos = 0
        for sha in shas:
            end = out.index(b"\n", pos)
            header = out[pos:end].split()
            pos = end + 1
            if len(header) < 3:  # "<id> missing"
                continue
            size = int(header[2])
            found[sha] = out[pos:pos + size]
            pos += size + 1
        return found

    return fetch


# --- what a listed directory lists --------------------------------------------------------

@dataclass
class Row:
    kind: str                 # "file" | "dir"
    rel: str                  # repository path (a directory without the trailing slash)
    name: str                 # relative to the listed directory; a directory ends with "/"
    description: str | None = None


def listing(tree, rules: Rules, dir_rel: str, skip: frozenset[str] = frozenset(),
            nested: frozenset[str] = frozenset()) -> list[Row]:
    """The rows of one listed directory, sorted by path, descriptions not yet read.

    Every Markdown file of the directory, at any depth, gets a row of its own — except under
    a subdirectory that indexes itself (its own `_index.md`) or whose name is on the
    linter's list of directories catalogued by folder: such a subdirectory gets ONE row and
    is not descended into. The directory named in the marker is listed per file whatever its
    own name; the list decides only about the subdirectories in it. `skip` holds
    subdirectories another section of the same catalog lists; `nested`, entities of their own.
    """
    rows: list[Row] = []

    def walk(cur: str) -> None:
        dirs, files = tree.children(cur)
        for f in files:
            if rules.listed_file(f):
                rel = join(cur, f)
                rows.append(Row("file", rel, posixpath.relpath(rel, dir_rel)))
        for d in dirs:
            sub = join(cur, d)
            if sub in nested or sub in skip:
                continue
            if d in rules.exclude_dirs or (rules.self_index_marker
                                           and tree.is_file(join(sub, rules.self_index_marker))):
                rows.append(Row("dir", sub, posixpath.relpath(sub, dir_rel) + "/"))
                continue
            walk(sub)

    walk(dir_rel)
    rows.sort(key=lambda r: r.name)
    return rows


def describe(tree, rules: Rules, rows: list[Row]) -> list[Row]:
    """Fill in each row's description — from headers only.

    A file row: its own `description`. A directory row: the `description` of its
    `_index.md`, else of its `README.md`, else none.
    """
    wanted = []
    for row in rows:
        if row.kind == "file":
            wanted.append(row.rel)
        else:
            for name in _dir_sources(rules):
                if tree.is_file(join(row.rel, name)):
                    wanted.append(join(row.rel, name))
    tree.prefetch(wanted)
    for row in rows:
        if row.kind == "file":
            row.description = tree.header(row.rel).description
        else:
            row.description = dir_description(tree, rules, row.rel)
    return rows


def _dir_sources(rules: Rules) -> tuple[str, ...]:
    return tuple(n for n in (rules.self_index_marker, "README.md") if n)


def dir_description(tree, rules: Rules, rel: str) -> str | None:
    for name in _dir_sources(rules):
        path = join(rel, name)
        if tree.is_file(path):
            desc = tree.header(path).description
            if desc:
                return desc
    return None


def listed_dir_instances(tree, rules: Rules, entity: str,
                         nested: frozenset[str] = frozenset()) -> list[str]:
    """Every directory of an entity named in `listed_dirs`, at any depth — `data/` of the
    entity as much as `<PROJECT>/data/` of an engagement inside it — but not one lying under
    material put down (a directory catalogued by folder, like `archive/`), under a subtree
    that indexes itself, inside another listed directory, or in a nested entity."""
    out: list[str] = []

    def walk(cur: str) -> None:
        dirs, _ = tree.children(cur)
        for d in dirs:
            sub = join(cur, d)
            if sub in nested:
                continue
            if d in rules.listed_dirs:
                out.append(sub)
                continue
            if d in rules.exclude_dirs or (rules.self_index_marker
                                           and tree.is_file(join(sub, rules.self_index_marker))):
                continue
            walk(sub)

    walk(entity)
    return sorted(out)


# --- markers and rendering ------------------------------------------------------------------

@dataclass(frozen=True)
class Region:
    start: int    # index of the START line
    end: int      # index of the END line
    dir: str      # listed directory, relative to the entity root
    line: int     # 1-based line of START, for messages


def split_lines(text: str) -> list[str]:
    """Lines with their endings, split on `\\n` only — str.splitlines would also split on
    form feeds and Unicode separators, and the text outside the markers must survive byte
    for byte."""
    out, start = [], 0
    while start < len(text):
        end = text.find("\n", start)
        if end == -1:
            out.append(text[start:])
            break
        out.append(text[start:end + 1])
        start = end + 1
    return out


def normalise_dir(raw: str, line: int) -> str:
    d = raw.replace("\\", "/").strip().strip("/")
    parts = d.split("/")
    if not d or raw.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise MarkerError(f"linia {line}: `{raw}` nie jest katalogiem wewnątrz encji")
    return d


def parse_regions(lines: list[str]) -> list[Region]:
    """The AUTO-CATALOG regions of a catalog, in order. MarkerError when they are malformed:
    an END without a START, a START inside an open region, a region left open, a marker not
    naming a directory, one directory in two regions. Markers inside fenced code are text."""
    regions: list[Region] = []
    open_at: tuple[int, str] | None = None
    fence: str | None = None
    seen: dict[str, int] = {}
    for i, raw in enumerate(lines):
        line = raw.rstrip("\r\n")
        m = FENCE_RE.match(line)
        if m:
            mark = m.group("fence")
            if fence is None:
                fence = mark
                continue
            if mark[0] == fence[0] and len(mark) >= len(fence) and not line.strip()[len(mark):].strip():
                fence = None
                continue
        if fence is not None or MARKER_TOKEN not in line:
            continue
        start, end = START_RE.match(line), END_RE.match(line)
        if start:
            if open_at is not None:
                raise MarkerError(f"linia {i + 1}: START przed zamknięciem sekcji otwartej w linii "
                                  f"{open_at[0] + 1}")
            d = normalise_dir(start.group("dir"), i + 1)
            if d in seen:
                raise MarkerError(f"katalog `{d}` ma dwie sekcje (linie {seen[d]} i {i + 1})")
            seen[d] = i + 1
            open_at = (i, d)
        elif end:
            if open_at is None:
                raise MarkerError(f"linia {i + 1}: END bez START")
            regions.append(Region(open_at[0], i, open_at[1], open_at[0] + 1))
            open_at = None
        else:
            raise MarkerError(f"linia {i + 1}: znacznik nie ma kształtu "
                              "`<!-- AUTO-CATALOG:START <directory> -->` ani `<!-- AUTO-CATALOG:END -->`")
    if open_at is not None:
        raise MarkerError(f"sekcja otwarta w linii {open_at[0] + 1} nie ma znacznika END")
    return regions


def _code_span(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _destination(path: str) -> str:
    if any(c in path for c in "<>"):
        return quote(path, safe="/._-~")
    if any(c in path for c in " ()"):
        return f"<{path}>"
    return path


def row_target(row: Row, entity: str) -> str:
    """The link destination of a row, relative to the catalog (the entity root), written as
    `render_row` writes it — the linter looks a folded subdirectory's row up by it."""
    return _destination(posixpath.relpath(row.rel, entity) + ("/" if row.kind == "dir" else ""))


def render_row(row: Row, entity: str) -> str:
    """One line of a generated section; the link is relative to the catalog (the entity
    root), so the linter's catalog check resolves it, and the file name is in its text."""
    line = f"- [{_code_span(row.name)}]({row_target(row, entity)})"
    if row.description:
        line += f" — {row.description}"
    return line


@dataclass
class SectionStats:
    dir: str
    bytes: int
    rows: int
    files: int
    dirs: int
    undescribed: int
    folded: int = 0           # subdirectory rows written for a catalog over its size (see `build`)


def _section(rows: list[Row], entity: str, dir_rel: str, newline: str,
             folded: int = 0) -> tuple[list[str], SectionStats]:
    lines = [render_row(r, entity) + newline for r in rows]
    stats = SectionStats(
        dir=dir_rel,
        bytes=sum(len(line.encode("utf-8")) for line in lines),
        rows=len(rows),
        files=sum(1 for r in rows if r.kind == "file"),
        dirs=sum(1 for r in rows if r.kind == "dir"),
        undescribed=sum(1 for r in rows if not r.description),
        folded=folded,
    )
    return lines, stats


def render_section(tree, rules: Rules, entity: str, dir_rel: str, newline: str,
                   skip: frozenset[str] = frozenset(),
                   nested: frozenset[str] = frozenset()) -> tuple[list[str], SectionStats]:
    rows = describe(tree, rules, listing(tree, rules, join(entity, dir_rel), skip, nested))
    return _section(rows, entity, dir_rel, newline)


# --- the size of a catalog: a subdirectory folded into one row --------------------------------
#
# A catalog grows with every file, and check #35 holds `catalog.md` to a size limit. Past the
# share `warn_at` of that limit the sections fold subdirectories — each one row, the way a
# subdirectory with its own index gets one — until the catalog is down to the share `clean_to`.
# The numbers are the linter's (`file_size:`), never copied here. Whether and what folds is
# decided on the catalog as it would be with nothing folded, so it is a function of the files
# alone: the same files give the same catalog, and a folded catalog is not unfolded by its own
# smaller size on the next run. What folds is only how the catalog lists a file — the file is
# still in the scope of every check (`scope_files`, `listing` are the unfolded rows).

@dataclass(frozen=True)
class SizeLimit:
    kind: str          # `id` of the kind of file in the size limits
    limit: int         # its `max`, bytes as git stores the file
    warn_at: float
    clean_to: float

    def over_warn(self, size: int) -> bool:
        """The comparison check #35 makes before its WARN."""
        return size > self.limit * self.warn_at

    @property
    def target(self) -> int:
        """The size #35 asks a cleanup to reach ("clean down to")."""
        return int(self.limit * self.clean_to)


_SIZE_SETTINGS: dict[tuple, object] = {}


def size_limit(rules: Rules) -> tuple[SizeLimit | None, str | None]:
    """The limit `catalog.md` is held to, with `warn_at` and `clean_to` — or None and why not.

    None and no reason when the tool is not set up to fold: no `size_kind` in its config, or
    no `file_size:` in the linter's. None with a reason when the size limits cannot be read or
    do not carry the kind; nothing is folded then, and check #35 reports a broken file itself.
    """
    if not rules.size_kind or rules.file_size_path is None:
        return None, None
    path = rules.file_size_path
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if key not in _SIZE_SETTINGS:
            _SIZE_SETTINGS[key] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        settings = _SIZE_SETTINGS[key]
    except (OSError, yaml.YAMLError) as exc:
        return None, f"limity rozmiaru {path} nie dają się wczytać: {exc}"
    if not isinstance(settings, dict):
        return None, f"limity rozmiaru {path} nie są mapą pól"
    shares: dict[str, float] = {}
    for name in ("warn_at", "clean_to"):
        value = settings.get(name)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value < 1:
            return None, f"`{name}` w {path} to {value!r}, nie liczba między 0 a 1"
        shares[name] = float(value)
    kind = next((k for k in settings.get("kinds") or []
                 if isinstance(k, dict) and str(k.get("id") or "").strip() == rules.size_kind), None)
    if kind is None:
        return None, f"limity rozmiaru {path} nie mają rodzaju `{rules.size_kind}` (`size_kind`)"
    limit = kind.get("max")
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        return None, f"rodzaj `{rules.size_kind}` w {path} ma `max` {limit!r}, nie dodatnią liczbę całkowitą"
    return SizeLimit(rules.size_kind, limit, shares["warn_at"], shares["clean_to"]), None


@dataclass(frozen=True)
class Fold:
    """What its size makes of one catalog's generated sections."""
    full_bytes: int                  # the catalog with nothing folded, as git stores it
    bytes: int                       # the catalog as written
    limit: SizeLimit | None
    dirs: tuple[str, ...] = ()       # repository paths of the folded subdirectories, sorted
    problem: str | None = None       # why the limit could not be read — nothing folded then

    @property
    def short(self) -> bool:
        """Folded, and still above `clean_to`: every subdirectory there was is folded, and the
        rest — files of the listed directories themselves, the hand-written part — is a cleanup
        for a person."""
        return bool(self.dirs) and self.limit is not None and self.bytes > self.limit.target


def git_size(data: bytes) -> int:
    """Bytes as git stores them — a CRLF counted as one line break, as check #35 counts."""
    return len(data.replace(b"\r\n", b"\n"))


def _row_bytes(row: Row, entity: str) -> int:
    return len(render_row(row, entity).encode("utf-8")) + 1     # one line break, as git stores it


def fold_candidates(tree, rules: Rules, entity: str, sections) -> list[tuple[int, str, int, Row]]:
    """The subdirectories a section could fold, most bytes saved first: (bytes saved, path,
    index of the section, the row that replaces its rows).

    A candidate is a subdirectory directly in a section's directory whose files the section
    lists one by one — everything under it, at any depth, becomes its one row. The row takes
    its description as any subdirectory row does (`_index.md`, then `README.md`, else none). A
    subdirectory saves nothing when its one row is not shorter than the rows it replaces, and
    is no candidate then. Ties go by path, so the order is a function of the files alone.
    """
    groups: dict[str, tuple[int, list[Row]]] = {}
    for i, (region, _newline, rows) in enumerate(sections):
        base = join(entity, region.dir)
        for row in rows:
            head, sep, rest = row.name.partition("/")
            if not sep or not rest:
                continue      # a file of the listed directory itself, or a subdirectory already one row
            groups.setdefault(join(base, head), (i, []))[1].append(row)
    tree.prefetch([join(rel, n) for rel in groups for n in _dir_sources(rules) if tree.is_file(join(rel, n))])
    out = []
    for rel, (i, members) in groups.items():
        row = Row("dir", rel, posixpath.basename(rel) + "/", dir_description(tree, rules, rel))
        saved = sum(_row_bytes(m, entity) for m in members) - _row_bytes(row, entity)
        if saved > 0:
            out.append((saved, rel, i, row))
    out.sort(key=lambda c: (-c[0], c[1]))
    return out


def _assemble(lines: list[str], sections) -> tuple[bytes, list[SectionStats]]:
    out: list[str] = []
    stats: list[SectionStats] = []
    pos = 0
    for region, rendered, st in sections:
        out.extend(lines[pos:region.start + 1])
        out.extend(rendered)
        stats.append(st)
        pos = region.end
    out.extend(lines[pos:])
    return "".join(out).encode("utf-8"), stats


def build(raw: bytes, entity: str, tree, rules: Rules,
          nested: frozenset[str] = frozenset()) -> tuple[bytes, list[SectionStats], Fold]:
    """The catalog `raw` with every AUTO-CATALOG section recomputed from `tree`, and what its
    size folded.

    Only the lines strictly between a START and its END are replaced; every other byte of
    the file — prose, headings, groupings, line endings, the marker lines themselves — is
    returned as it came. While the whole catalog, every section listed in full, is not above
    `warn_at` of its limit, that full catalog is the result; above it, subdirectories fold
    (`fold_candidates`, most bytes saved first) until the catalog is down to `clean_to`, or
    nothing is left to fold. Raises Unprepared when the catalog has no markers, MarkerError
    when they are malformed or name a directory the entity does not have.
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MarkerError("catalog.md nie jest zapisany w UTF-8") from exc
    lines = split_lines(text)
    regions = parse_regions(lines)
    if not regions:
        raise Unprepared()
    for r in regions:
        if not tree.is_dir(join(entity, r.dir)):
            raise MarkerError(f"linia {r.line}: katalog `{r.dir}` nie istnieje w encji")
    dirs = [r.dir for r in regions]
    sections = []
    for r in regions:
        newline = "\r\n" if lines[r.start].endswith("\r\n") else "\n"
        skip = frozenset(join(entity, d) for d in dirs if d != r.dir and under(d, r.dir))
        sections.append((r, newline, describe(tree, rules, listing(tree, rules, join(entity, r.dir), skip, nested))))

    def assemble(folded: dict[str, tuple[int, Row]]) -> tuple[bytes, list[SectionStats]]:
        parts = []
        for i, (region, newline, rows) in enumerate(sections):
            mine = [row for j, row in folded.values() if j == i]
            kept = [row for row in rows if not any(under(row.rel, f.rel) for f in mine)]
            rendered, st = _section(sorted(kept + mine, key=lambda row: row.name), entity, region.dir,
                                    newline, len(mine))
            parts.append((region, rendered, st))
        return _assemble(lines, parts)

    full, stats = assemble({})
    full_size = git_size(full)
    limit, problem = size_limit(rules)
    if limit is None or not limit.over_warn(full_size):
        return full, stats, Fold(full_size, full_size, limit, (), problem)
    size, chosen = full_size, {}
    for saved, rel, i, row in fold_candidates(tree, rules, entity, sections):
        if size <= limit.target:
            break
        chosen[rel] = (i, row)
        size -= saved
    if not chosen:
        return full, stats, Fold(full_size, full_size, limit)
    out, stats = assemble(chosen)
    return out, stats, Fold(full_size, git_size(out), limit, tuple(sorted(chosen)))


def regenerate(raw: bytes, entity: str, tree, rules: Rules,
               nested: frozenset[str] = frozenset()) -> tuple[bytes, list[SectionStats]]:
    """`build` without what the size folded — the catalog and its section statistics."""
    new, stats, _fold = build(raw, entity, tree, rules, nested)
    return new, stats


def fold_of(tree, rules: Rules, repo: "Repo", entity: str) -> Fold | None:
    """What the generator folds in the catalog of `entity` for `tree` — the one answer the
    linter's catalog check (#1) asks, so that a file the catalog lists by its folder's row is
    known there as listed. None when the entity has no catalog the generator writes (no
    `catalog.md`, no markers, malformed markers)."""
    path = join(entity, CATALOG)
    if not tree.is_file(path):
        return None
    try:
        _new, _stats, fold = build(tree.read_bytes(path), entity, tree, rules, repo.nested)
    except (Unprepared, MarkerError, OSError):
        return None
    return fold


def folded_link(entity: str, dir_rel: str) -> str:
    """`](<destination>)` of the row a folded subdirectory gets — what the catalog's text holds
    when the row is written."""
    return f"]({row_target(Row('dir', dir_rel, ''), entity)})"


def has_markers(raw: bytes) -> bool:
    try:
        return bool(parse_regions(split_lines(raw.decode("utf-8"))))
    except (MarkerError, UnicodeDecodeError):
        return True  # malformed markers are markers: the caller has to say what is wrong


# --- the description check ----------------------------------------------------------------

@dataclass
class CheckResult:
    findings: list[tuple[str, str, str, str]]          # level, check, path, message
    per_entity: dict[str, dict[str, int]]


CHECK_HINT = ("opis pliku mieszka w polu `description` jego nagłówka — jedno zdanie: czym plik jest "
              "i po co go otworzyć (rdzeń → Context Files & Data Storage Rules, reguła 2)")


def entity_rows(tree, rules: Rules, repo: Repo, entity: str) -> list[Row]:
    """Every row — file and subdirectory — the generated sections of one entity's listed
    directories would hold, descriptions not read. Each row's `name` is relative to the
    listed directory holding it, so `render_row` renders it as the generator does."""
    rows: list[Row] = []
    for inst in listed_dir_instances(tree, rules, entity, repo.nested):
        rows.extend(listing(tree, rules, inst, nested=repo.nested))
    return rows


def scope_files(tree, rules: Rules, repo: Repo, entity: str) -> list[Row]:
    """The files of one entity that owe a description — the file rows every section of its
    listed directories would hold, exemptions included (the caller filters them)."""
    return [r for r in entity_rows(tree, rules, repo, entity) if r.kind == "file"]


def row_limit(rules: Rules, default: int = 1000) -> int:
    """How long one entry of a catalog may be (`catalog_row_max_chars`, check #21) — read
    from the linter's configuration, where its one home is."""
    try:
        cfg = yaml.safe_load(rules.lint_config_path.read_text(encoding="utf-8")) or {}
        return int((cfg.get("thresholds") or {}).get("catalog_row_max_chars", default))
    except (OSError, yaml.YAMLError, TypeError, ValueError, AttributeError):
        return default


def run_check(tree, rules: Rules, repo: Repo, entities: list[str] | None = None) -> CheckResult:
    """Every file in scope without a non-empty `description` is an ERROR.

    `entities` narrows the run to the entities named (default: all) — the description plan
    asks for the same set of findings as the check, for the entities it was pointed at.

    What the check never looks at: whether a generated section matches the files — the
    freshness of a derivative is the heartbeat signal's to report, not the linter's — and the
    freshness fields `updated` / `review`, which the core owns.
    """
    findings = []
    per_entity: dict[str, dict[str, int]] = {}
    if not rules.listed_dirs:
        return CheckResult(findings, per_entity)
    for entity in (repo.entities if entities is None else entities):
        counts = {"in_scope": 0, "described": 0, "undescribed": 0, "unreadable": 0, "excluded": 0}
        rows = scope_files(tree, rules, repo, entity)
        tree.prefetch([r.rel for r in rows if not rules.excluded(r.rel)])
        for row in rows:
            if rules.excluded(row.rel):
                counts["excluded"] += 1
                continue
            counts["in_scope"] += 1
            header = tree.header(row.rel)
            problem = header.description_problem()
            if problem is None:
                counts["described"] += 1
            elif header.error:
                counts["unreadable"] += 1
                findings.append(("ERROR", "header", row.rel, f"{problem} — napraw nagłówek; {CHECK_HINT}"))
            else:
                counts["undescribed"] += 1
                findings.append(("ERROR", "description", row.rel, f"{problem} — {CHECK_HINT}"))
        if any(counts.values()):
            per_entity[entity] = counts
    findings.sort(key=lambda f: f[2])
    return CheckResult(findings, per_entity)
