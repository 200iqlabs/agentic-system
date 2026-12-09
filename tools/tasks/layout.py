#!/usr/bin/env python3
"""
Where the entities of a knowledge base live — one answer for every tool.

The task generator, the daily report, the linter, the link graph and the pre-commit
hook all need the same thing: the list of entity directories, and the places their
task directories may sit. Each of them used to derive it on its own, from a list of
scope roots with `context/` wired in underneath. Five derivations of one fact is four
too many — the first layout change would have been carried into some of them and not
the others, and the one left behind reports nothing: it simply stops seeing entities.

Two layouts and one fixed place, all declared in the task contract (`schema.yaml`):

1. **Flat scope roots** — `entity_roots`. Every directory directly under a root is an
   entity. This is how a knowledge base starts, and how this one looked before
   departments existed.

2. **Departments** — the `departments` section. A department is a directory directly
   under one of `departments.roots` that carries the marker file (`box.yaml` by
   default). What a department holds is disclosed in layers:

   - the contract says only where departments are looked for and what the marker is
     called;
   - the department itself is an entity;
   - its projects are `<projects_dir>/<PROJECT>/` — the same path in every department,
     so the marker does not repeat it and never lists projects by name (the folders
     already are that list, and a second copy drifts with the first new project);
   - anything else it holds as entities — customers, prospects — is declared in its
     own marker, under `collections`, with the shape of one entity:

         collections:
           customers:
             shape: folder        # one directory per entity, the full entity layout
             anchor: customer.md  # the anchor file every such entity carries
           prospects:
             shape: file          # one Markdown file per entity

   A department holds departments never, and a project holds projects never: department
   → project is the whole of the nesting.

3. **The company** — `company`, optional. One entity in one fixed place, named by the
   contract rather than found under a root: the organisation as a whole, with a board, a
   catalog and tasks like any other entity. It is nobody's child, so no container lists
   it and no `_index.md` carries its row — its own `catalog.md` is the map of its files.
   It holds projects and collections the way a department does — the same
   `<projects_dir>/<PROJECT>/` path, the same `collections` with the same shape, declared
   in `company.yaml` (its declaration file, where the marker of a department is `box.yaml`)
   — and its `_index.md` lists them. It holds no departments: the departments of the
   company are the ones under the department roots, and a path that would put a declared
   root inside the company is reported and ignored, because company → project is the whole
   of the nesting, as department → project is.
   A contract without the key has no company entity, and every tool behaves as before.

Both layouts may be declared at once. That is deliberate — a repository moving from the
first to the second reads both until the last folder has moved, and the move ends by
deleting the old roots from the contract. A directory reached both ways (a department
still standing in a flat root) is one entity, not two.

Nothing here writes, and nothing here reads a tool's own config: the contract is the
only input, so every tool asking this module gets the same answer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

# PyYAML's C loader (libyaml) when the interpreter's PyYAML carries it, else SafeLoader, as on the copy
# bundled in tools/_vendor/: the same values, 8-12 times faster (measured 6.12.2026). Read on every
# session start and prompt, by the hooks.
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

DEFAULT_MARKER = "box.yaml"
DEFAULT_PROJECTS_DIR = "projects"
COMPANY_DECLARATION = "company.yaml"
SHAPES = ("folder", "file")
# The folders of the entity layout: a collection among them would take an entity's own files for entities.
ENTITY_FOLDERS = ("data", "deliverables", "output", "archive", "communication", "tasks", "decisions")


@dataclass(frozen=True)
class Collection:
    """Entities a department declares in its marker, besides its projects."""

    name: str            # the directory, relative to the department
    path: Path           # absolute
    shape: str           # "folder" | "file"
    anchor: str | None   # folder-shaped only: the anchor file each entity carries


@dataclass(frozen=True)
class Department:
    """What holds projects and collections: a department, read from its marker — and the
    company's `Layout.company_holder`, the same record read from `company.yaml`, which is
    never in `Layout.departments` (the company is not a department)."""

    path: Path
    name: str
    prefix: str | None
    marker: Path
    projects: Path       # absolute path of the projects directory (may not exist yet)
    collections: tuple[Collection, ...] = ()
    # `number_prefix` of the marker: the prefix the department's task numbers are drawn under when it
    # differs from `prefix` (the start of its skill and role names). None — numbers take `prefix`.
    number_prefix: str | None = None


@dataclass(frozen=True)
class Container:
    """A directory whose children are entities of one shape.

    `index` is the file listing those children. For every container that is the
    `_index.md` inside it, with one exception carried over from the department model:
    a department's projects are listed by the department's own `_index.md`, because the
    department is the scope its projects belong to. The company's projects are listed by
    `company/_index.md` the same way.
    """

    path: Path
    shape: str                      # "folder" | "file"
    kind: str                       # "scope" | "departments" | "projects" | "collection"
    index: Path
    # The holder of a projects or collection container: the department's path, or the
    # company's. The field keeps its name — the department model came first.
    department: Path | None = None
    anchor: str | None = None
    # A department root that is not also a flat scope root: every directory in it must
    # be a department. In a root shared with the flat layout, a directory without the
    # marker is simply a project that has not moved yet.
    strict: bool = False


@dataclass
class Layout:
    root: Path
    entity_roots: tuple[Path, ...]
    department_roots: tuple[Path, ...]
    marker: str
    projects_dir: str
    departments: list[Department] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    # The single entity the contract names under `company` (absolute), None when the
    # contract names none. An entity only while its directory exists.
    company: Path | None = None
    # What the company holds besides its own files — projects and collections, read from
    # `company.yaml`. None while `company_entity()` is None. Not part of `departments`.
    company_holder: Department | None = None

    # --- derived views ------------------------------------------------------------

    def containers(self) -> list[Container]:
        """Every container, flat roots first, in a stable order."""
        out: list[Container] = []
        seen: set[Path] = set()

        def add(c: Container) -> None:
            key = c.path.resolve()
            if key in seen:
                return
            seen.add(key)
            out.append(c)

        flat = {r.resolve() for r in self.entity_roots}
        for r in self.entity_roots:
            add(Container(r, "folder", "scope", r / "_index.md"))
        for r in self.department_roots:
            if r.resolve() in flat:
                continue
            add(Container(r, "folder", "departments", r / "_index.md", strict=True))
        for d in self.departments:
            add(Container(d.projects, "folder", "projects", d.path / "_index.md",
                          department=d.path))
            for c in d.collections:
                add(Container(c.path, c.shape, "collection", c.path / "_index.md",
                              department=d.path, anchor=c.anchor))
        holder = self.company_holder
        if holder is not None:
            add(Container(holder.projects, "folder", "projects", holder.path / "_index.md",
                          department=holder.path))
            for c in holder.collections:
                add(Container(c.path, c.shape, "collection", c.path / "_index.md",
                              department=holder.path, anchor=c.anchor))
        return out

    def holders(self) -> list[Department]:
        """Everything that holds projects and collections: the departments, then the company."""
        return [*self.departments, *([self.company_holder] if self.company_holder else [])]

    def folder_entities(self) -> list[Path]:
        """Every entity directory, each once, sorted by path."""
        found: dict[Path, Path] = {}
        for c in self.containers():
            if c.shape != "folder" or c.kind == "departments":
                continue
            for p in children(c.path):
                found.setdefault(p.resolve(), p)
        for d in self.departments:
            found.setdefault(d.path.resolve(), d.path)
        company = self.company_entity()
        if company is not None:
            found.setdefault(company.resolve(), company)
        return [found[k] for k in sorted(found, key=lambda p: p.as_posix())]

    def company_entity(self) -> Path | None:
        """The company's directory when the contract names one and it exists, else None.

        Not a container: the company is one entity, not a place entities are found in, so
        it never appears in `containers()` and has no `_index.md` row anywhere.
        """
        if self.company is not None and self.company.is_dir():
            return self.company
        return None

    def nested_entities(self, entity: Path) -> list[Path]:
        """Entities strictly inside `entity` — a department's (or the company's) projects and collections.

        The daily report measures silence per entity, and a department whose projects
        are busy is not thereby busy itself; without subtracting these, one active
        project would keep its whole department off the silence list.
        """
        e = entity.resolve()
        out = []
        for d in self.holders():
            if d.path.resolve() != e:
                continue
            out.append(d.projects)
            out.extend(c.path for c in d.collections)
        return out

    def task_dirs(self, entity_dir_name: str) -> list[Path]:
        """Every directory a task is allowed in, besides the registry itself."""
        return [e / entity_dir_name for e in self.folder_entities()]

    def search_bases(self, extra: tuple[Path, ...] = ()) -> list[Path]:
        """Top-level directories that hold entities — where a misplaced `tasks/` is looked for.

        The first path component of every declared root, not the roots themselves: a
        `tasks/` directory put one level too high (`context/tasks` in a repository whose
        registry moved) is exactly the mistake worth catching, and it sits above them.
        The company's directory counts as one more such path: without it, nothing would
        look for the company's `tasks/` or its board.
        """
        tops: dict[Path, Path] = {}
        company = (self.company,) if self.company is not None else ()
        for p in (*self.entity_roots, *self.department_roots, *company, *extra):
            try:
                first = p.relative_to(self.root).parts[0]
            except (ValueError, IndexError):
                continue
            top = self.root / first
            tops.setdefault(top.resolve(), top)
        return [tops[k] for k in sorted(tops, key=lambda p: p.as_posix())]

    def entity_names(self) -> dict[str, list[Path]]:
        """Folder name → entity directories carrying it (casefolded, for collisions)."""
        out: dict[str, list[Path]] = {}
        for e in self.folder_entities():
            out.setdefault(e.name.casefold(), []).append(e)
        return out


def children(path: Path) -> list[Path]:
    """Entity directories directly under `path`: no `_` prefix, no dot prefix."""
    if not path.is_dir():
        return []
    return sorted(
        (p for p in path.iterdir()
         if p.is_dir() and not p.name.startswith(("_", "."))),
        key=lambda p: p.name,
    )


def rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def read_collections(root: Path, base: Path, declared_in: Path, data: dict, projects_dir: str,
                     problems: list[str]) -> tuple[Collection, ...]:
    """The collections a declaration lists under `collections` — a department's marker or the
    company's `company.yaml`, one reading for both. `base` is the holder's directory, the
    collections' paths lie under it, and `declared_in` is the file the messages name."""
    collections: list[Collection] = []
    raw = data.get("collections") or {}
    if not isinstance(raw, dict):
        problems.append(f"{rel(root, declared_in)}: `collections` must map a directory "
                        "name to its shape — ignored")
        raw = {}
    for cname, spec in raw.items():
        cname = str(cname)
        spec = spec if isinstance(spec, dict) else {}
        shape = spec.get("shape")
        if shape not in SHAPES:
            problems.append(f"{rel(root, declared_in)}: collection `{cname}` has "
                            f"`shape: {shape}` — expected one of {list(SHAPES)}; ignored")
            continue
        parts = Path(cname).parts
        if Path(cname).is_absolute() or ".." in parts or not parts:
            problems.append(f"{rel(root, declared_in)}: collection `{cname}` must be a "
                            "directory inside the holder; ignored")
            continue
        if cname == projects_dir:
            problems.append(f"{rel(root, declared_in)}: collection `{cname}` repeats the "
                            "projects directory, which every holder has already; ignored")
            continue
        if parts[0] in ENTITY_FOLDERS:
            problems.append(f"{rel(root, declared_in)}: collection `{cname}` lies in `{parts[0]}/`, "
                            "a folder of the entity layout; ignored")
            continue
        anchor = spec.get("anchor")
        collections.append(Collection(cname, base / cname, shape,
                                      str(anchor) if anchor and shape == "folder" else None))
    return tuple(collections)


def read_department(root: Path, path: Path, marker: str, projects_dir: str,
                    problems: list[str]) -> Department | None:
    marker_path = path / marker
    try:
        data = yaml.load(marker_path.read_text(encoding="utf-8"), Loader=LOADER) or {}  # noqa: S506
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        problems.append(f"{rel(root, marker_path)}: unreadable ({exc.__class__.__name__}) — "
                        "the department is skipped, its entities are invisible")
        return None
    if not isinstance(data, dict):
        problems.append(f"{rel(root, marker_path)}: not a mapping of fields — "
                        "the department is skipped, its entities are invisible")
        return None

    name = str(data.get("name") or path.name)
    if name != path.name:
        problems.append(f"{rel(root, marker_path)}: `name: {name}` differs from the folder "
                        f"name `{path.name}` — the folder name is the commit scope and wins")

    collections = read_collections(root, path, marker_path, data, projects_dir, problems)

    prefix = data.get("prefix")
    number_prefix = data.get("number_prefix")
    return Department(
        path=path,
        name=path.name,
        prefix=str(prefix) if prefix else None,
        marker=marker_path,
        projects=path / projects_dir,
        collections=collections,
        number_prefix=str(number_prefix) if number_prefix else None,
    )


def load(root: Path, schema: dict) -> Layout:
    """The layout a task contract declares, read from disk now."""
    root = Path(root)
    section = schema.get("departments") or {}
    marker = str(section.get("marker") or DEFAULT_MARKER)
    projects_dir = str(section.get("projects_dir") or DEFAULT_PROJECTS_DIR)
    layout = Layout(
        root=root,
        entity_roots=tuple(root / r for r in (schema.get("entity_roots") or ())),
        department_roots=tuple(root / r for r in (section.get("roots") or ())),
        marker=marker,
        projects_dir=projects_dir,
    )
    seen: set[Path] = set()
    for droot in layout.department_roots:
        for p in children(droot):
            if not (p / marker).is_file() or p.resolve() in seen:
                continue
            seen.add(p.resolve())
            dept = read_department(root, p, marker, projects_dir, layout.problems)
            if dept is not None:
                layout.departments.append(dept)
    layout.company = read_company(root, schema, layout)
    layout.company_holder = read_company_holder(root, layout)
    return layout


def read_company(root: Path, schema: dict, layout: Layout) -> Path | None:
    """The company directory the contract names, or None — with the reason recorded when
    the value cannot be one.

    Refused, rather than guessed at: a path outside the repository; a path holding a
    declared root, which would make the company a container of entities (department →
    project is the whole of the nesting); and a registry that is the company's own task
    directory, which would make one directory both the place for tasks with no entity and
    the company's — the generator could no longer tell which a task in it is.
    """
    raw = schema.get("company")
    if raw in (None, ""):
        return None
    where = "task contract: `company`"
    written = str(raw).replace("\\", "/").strip("/")
    parts = Path(written).parts
    if not isinstance(raw, str) or not parts or Path(str(raw)).is_absolute() \
            or ".." in parts or written in (".", ""):
        layout.problems.append(f"{where}: `{raw}` is not a directory inside the repository "
                               "— the company is not an entity in this run")
        return None
    path = root / written
    for declared in (*layout.entity_roots, *layout.department_roots):
        try:
            declared.relative_to(path)
        except ValueError:
            continue
        layout.problems.append(f"{where}: `{written}` holds the declared root "
                               f"`{rel(root, declared)}` — the company is one entity and "
                               "holds none; the company is not an entity in this run")
        return None
    registry = schema.get("registry_path")
    entity_dir = str(schema.get("entity_dir_name") or "tasks")
    if registry and (root / str(registry)).resolve() == (path / entity_dir).resolve():
        layout.problems.append(f"{where}: `{written}/{entity_dir}` is the task registry "
                               "(`registry_path`) — tasks with no entity and the company's "
                               "own would share one directory; move the registry first. "
                               "The company is not an entity in this run")
        return None
    return path


def read_company_holder(root: Path, layout: Layout) -> Department | None:
    """What the company holds besides its own files, read from `company.yaml` — None while the
    company is no entity. A missing declaration is the normal state of a repository that has
    declared nothing yet: no collections, projects at the default place. A declaration the
    tools cannot read is reported and read as empty, never guessed at."""
    company = layout.company_entity()
    if company is None:
        return None
    declaration = company / COMPANY_DECLARATION
    data: dict = {}
    if declaration.is_file():
        try:
            loaded = yaml.load(declaration.read_text(encoding="utf-8"), Loader=LOADER) or {}  # noqa: S506
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            layout.problems.append(f"{rel(root, declaration)}: unreadable ({exc.__class__.__name__}) — "
                                   "the company's collections are invisible")
            loaded = {}
        if isinstance(loaded, dict):
            data = loaded
        else:
            layout.problems.append(f"{rel(root, declaration)}: not a mapping of fields — "
                                   "the company's collections are invisible")
    prefix = data.get("prefix")
    return Department(
        path=company,
        name=company.name,
        prefix=str(prefix) if prefix else None,
        marker=declaration,
        projects=company / layout.projects_dir,
        collections=read_collections(root, company, declaration, data, layout.projects_dir,
                                     layout.problems),
    )


def load_schema(path: Path) -> dict:
    return yaml.load(Path(path).read_text(encoding="utf-8"), Loader=LOADER) or {}  # noqa: S506


if __name__ == "__main__":  # pragma: no cover — a look at what the contract resolves to
    import argparse
    import subprocess

    ap = argparse.ArgumentParser(description="Print the entity layout a task contract declares.")
    ap.add_argument("--schema", default=str(Path(__file__).resolve().parent / "schema.yaml"))
    ap.add_argument("--root", default=None)
    args = ap.parse_args()
    if args.root:
        repo = Path(args.root).resolve()
    else:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, encoding="utf-8")
        repo = Path(out.stdout.strip() or ".").resolve()
    lay = load(repo, load_schema(Path(args.schema)))
    print(f"departments: {len(lay.departments)}")
    for d in lay.departments:
        cols = ", ".join(f"{c.name} ({c.shape})" for c in d.collections) or "—"
        numbers = f"  number_prefix={d.number_prefix}" if d.number_prefix else ""
        print(f"  {rel(repo, d.path)}  prefix={d.prefix or '—'}{numbers}  collections: {cols}")
    print("containers:")
    for c in lay.containers():
        print(f"  {c.kind:<11} {c.shape:<6} {rel(repo, c.path)}  index={rel(repo, c.index)}")
    if lay.company is None:
        print("company: —")
    elif lay.company_entity() is None:
        print(f"company: {rel(repo, lay.company)}  (no such directory — not an entity yet)")
    else:
        cols = ", ".join(f"{c.name} ({c.shape})" for c in lay.company_holder.collections) or "—"
        print(f"company: {rel(repo, lay.company)}  collections: {cols}")
    print(f"folder entities: {len(lay.folder_entities())}")
    for msg in lay.problems:
        print(f"  [!] {msg}")
