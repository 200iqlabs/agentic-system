"""The wave of descriptions written by subagents (D7): the plan that cuts the work into
batches, and the application of what the subagents return.

Files that stay without a description after the migration, and subdirectory rows that have no
source of one, are described by subagents working in batches. Two steps frame that work and
neither writes a description of its own:

- **the plan** (`describe-plan`) lists what the wave has to describe — the files the
  description check reports, and the subdirectory rows of the generated sections with no
  index or README carrying a description — and cuts the list into batches by what a subagent
  will have to read. Nothing is written.
- **the application** (`describe-apply`) puts the returned descriptions into the headers,
  through the same text-level insertion the migration uses, after validating each one; every
  refusal comes back with its reason.

What a subagent reads per file is the first `head_chars` characters and the heading tree of
the whole file (`tools/sections/`), so the cost of an item is counted from exactly that — the
tree is produced by the sections module, not approximated.
"""

from __future__ import annotations

import importlib.util
import json
import posixpath
import sys
from dataclasses import dataclass, field
from pathlib import Path

import catalog_core as C
import catalog_header as H
import catalog_migrate as M

DEFAULT_BUDGET_CHARS = 150_000
DEFAULT_HEAD_CHARS = 6_000

SECTIONS_SCRIPT = C.TOOL_REPO / "tools" / "sections" / "sections.py"
_SECTIONS = None

FILE, DIR = "file", "directory"


def sections_module():
    """The heading-tree module of the template, loaded by its path — the template's way of
    exporting a library (`tools/README.md`): its dataclasses look their module up in
    `sys.modules` while it loads, and no folder of the template goes onto `sys.path`."""
    global _SECTIONS
    if _SECTIONS is None:
        try:
            spec = importlib.util.spec_from_file_location("catalog_sections", SECTIONS_SCRIPT)
            module = importlib.util.module_from_spec(spec)
            sys.modules["catalog_sections"] = module
            spec.loader.exec_module(module)
        except (OSError, ImportError, SyntaxError, AttributeError) as exc:
            sys.modules.pop("catalog_sections", None)
            raise C.ConfigError(f"narzędzie drzewa nagłówków {SECTIONS_SCRIPT} nie daje się wczytać: {exc}") from exc
        _SECTIONS = module
    return _SECTIONS


# =========================================================================================
# the plan
# =========================================================================================

@dataclass
class PlanItem:
    kind: str                     # FILE | DIR
    path: str                     # repository path (a directory without the trailing slash)
    chars: int                    # what the subagent reads for it, in characters
    target: str | None = None     # for a directory: the file its description goes into
    md_files: int | None = None   # for a directory: how many Markdown files lie under it

    def as_json(self) -> dict:
        out: dict = {"kind": self.kind, "path": self.path}
        if self.target is not None:
            out["target"] = self.target
        out["chars"] = self.chars
        if self.md_files is not None:
            out["md_files"] = self.md_files
        return out


@dataclass
class Plan:
    head_chars: int
    budget_chars: int
    items: list[PlanItem] = field(default_factory=list)
    unreadable: list[dict] = field(default_factory=list)
    batches: list[list[PlanItem]] = field(default_factory=list)


def decode(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def tree_chars(rel: str, raw: bytes) -> int:
    """Characters of the output of `sections.py tree <rel>` for a file — counted from the
    module's own rendering, line ends included. A file that is not UTF-8 yields an error
    message from the script and no tree, so it costs nothing here."""
    sections = sections_module()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return 0
    # The script reads with universal newlines, so a CRLF file is parsed as LF.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return len(sections.render_tree(rel, sections.parse(text))) + 1


def file_cost(tree, rel: str, head_chars: int) -> int:
    """The head of the file (at most `head_chars` characters of it) and the whole heading tree."""
    raw = tree.read_bytes(rel)
    return min(len(decode(raw)), head_chars) + tree_chars(rel, raw)


def dir_cost(tree, rel: str, head_chars: int) -> tuple[int, int]:
    """(characters, Markdown files) for a subdirectory: its Markdown files together, at most
    `head_chars` — the subagent gets the list of files and the directory's own README or
    index, which lie among them. The count is of every Markdown file; contents are read only
    while the cap has not been reached."""
    total = 0
    files = 0

    def walk(cur: str) -> None:
        nonlocal total, files
        dirs, names = tree.children(cur)
        for name in names:
            if name.endswith(".md"):
                files += 1
                if total < head_chars:
                    total += len(decode(tree.read_bytes(C.join(cur, name))))
        for d in dirs:
            walk(C.join(cur, d))

    walk(rel)
    return min(total, head_chars), files


def make_batches(items: list[PlanItem], budget: int) -> list[list[PlanItem]]:
    """Greedy, in the order given: an item joins the open batch while the batch stays within
    the budget; one that does not fit opens the next. An item above the budget on its own
    goes alone — it closes the open batch, takes one of its own, and the next item opens
    another."""
    batches: list[list[PlanItem]] = []
    current: list[PlanItem] = []
    used = 0

    def close() -> None:
        nonlocal current, used
        if current:
            batches.append(current)
        current, used = [], 0

    for item in items:
        if item.chars > budget:
            close()
            batches.append([item])
            continue
        if current and used + item.chars > budget:
            close()
        current.append(item)
        used += item.chars
    close()
    return batches


def build_plan(rules: C.Rules, repo: C.Repo, entities: list[str] | None,
               budget: int, head: int) -> Plan:
    tree = C.WorkTree(rules.root)
    selected = list(entities) if entities else list(repo.entities)
    plan = Plan(head, budget)

    # Files: exactly the findings of `check` — the same code decides which files are in scope.
    result = C.run_check(tree, rules, repo, selected)
    for _level, check, rel, _message in result.findings:
        if check == "header":
            plan.unreadable.append({"kind": FILE, "path": rel, "reason": tree.header(rel).error})
        else:
            plan.items.append(PlanItem(FILE, rel, file_cost(tree, rel, head)))

    # Subdirectory rows of the generated sections with no source of a description — the rule
    # the migration reports them by (`catalog_migrate.analyse`).
    for entity in selected:
        for row in C.entity_rows(tree, rules, repo, entity):
            if row.kind != "dir" or C.dir_description(tree, rules, row.rel) is not None:
                continue
            target, how = M.dir_target(tree, rules, row.rel)
            if how != M.DIR_NEW_README and tree.header(target).error:
                plan.unreadable.append({"kind": DIR, "path": row.rel, "target": target,
                                        "reason": tree.header(target).error})
                continue
            chars, md_files = dir_cost(tree, row.rel, head)
            plan.items.append(PlanItem(DIR, row.rel, chars, target, md_files))

    plan.items.sort(key=lambda i: i.path)
    plan.unreadable.sort(key=lambda u: u["path"])
    plan.batches = make_batches(plan.items, budget)
    return plan


def plan_json(plan: Plan) -> str:
    payload = {
        "head_chars": plan.head_chars,
        "budget_chars": plan.budget_chars,
        "batches": [{"number": n, "chars": sum(i.chars for i in batch),
                     "items": [i.as_json() for i in batch]}
                    for n, batch in enumerate(plan.batches, 1)],
        "unreadable_headers": plan.unreadable,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def plan_text(plan: Plan) -> str:
    files = sum(1 for i in plan.items if i.kind == FILE)
    dirs = len(plan.items) - files
    total = sum(i.chars for i in plan.items)
    out = ["# describe-plan — plan fali opisów (nic nie zapisano)", ""]
    out.append(f"- pozycji do opisania: {len(plan.items)} (pliki {files}, podkatalogi {dirs}); "
               f"partii: {len(plan.batches)}; znaków do przeczytania łącznie: {total}")
    out.append(f"- budżet partii: {plan.budget_chars} znaków; głowa pliku: {plan.head_chars} znaków "
               "i drzewo nagłówków całego pliku")
    out.append(f"- nagłówki nieczytelne (do poprawy ręcznej, poza partiami): {len(plan.unreadable)}")
    out.append("")
    out.append("## Partie")
    out.append("")
    if not plan.batches:
        out.append("- brak pozycji do opisania")
    for n, batch in enumerate(plan.batches, 1):
        bf = sum(1 for i in batch if i.kind == FILE)
        span = f"`{batch[0].path}`" if len(batch) == 1 else f"od `{batch[0].path}` do `{batch[-1].path}`"
        alone = " — pozycja ponad budżet, sama" if len(batch) == 1 and batch[0].chars > plan.budget_chars else ""
        out.append(f"- partia {n}: {sum(i.chars for i in batch)} znaków, pozycji {len(batch)} "
                   f"(pliki {bf}, podkatalogi {len(batch) - bf}) — {span}{alone}")
    out.append("")
    out.append("## Nagłówki nieczytelne")
    out.append("")
    if not plan.unreadable:
        out.append("- brak")
    for u in plan.unreadable:
        where = f" (opis podkatalogu → `{u['target']}`)" if "target" in u else ""
        out.append(f"- `{u['path']}`{where} — {u['reason']}")
    return "\n".join(out) + "\n"


# =========================================================================================
# the application
# =========================================================================================

def load_results(paths: list[Path]) -> list:
    """The entries of one or several result files. A result file is a list of
    `{"path": …, "description": …}`; a mapping holding exactly one list is read as that list."""
    entries: list = []
    for path in paths:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise C.ConfigError(f"wynik {path} nie daje się wczytać: {exc}") from exc
        if isinstance(data, dict):
            lists = [v for v in data.values() if isinstance(v, list)]
            if len(lists) != 1:
                raise C.ConfigError(f"wynik {path} nie jest listą opisów (mapa bez jednej listy)")
            data = lists[0]
        if not isinstance(data, list):
            raise C.ConfigError(f"wynik {path} nie jest listą opisów")
        entries.extend(data)
    return entries


def normalise_path(raw, root: Path) -> tuple[str | None, str]:
    """(repository path, reason) — the path of a result entry as the repository spells it,
    or None with the reason it cannot be one."""
    if not isinstance(raw, str) or not raw.strip():
        return None, "pozycja bez ścieżki"
    text = raw.strip().replace("\\", "/")
    if Path(text).is_absolute():
        try:
            text = Path(text).resolve().relative_to(Path(root).resolve()).as_posix()
        except (ValueError, OSError):
            return None, "ścieżka poza repozytorium"
    norm = posixpath.normpath(text)
    if norm in ("", ".", "..") or norm.startswith(("../", "/")):
        return None, "ścieżka poza repozytorium"
    return norm, ""


def clean_text(value) -> tuple[str | None, str]:
    """(the description as one line, reason): white space is glued into single spaces; an
    empty text and a Markdown link are refused — a description is shown in two places with
    two bases, and a relative link is right in at most one of them."""
    if not isinstance(value, str):
        return None, "opis nie jest tekstem"
    text = " ".join(value.split())
    if not text:
        return None, "opis pusty"
    if "](" in text:
        return None, "opis zawiera odnośnik Markdown (`](`) — opis ma być zwykłym zdaniem"
    return text, ""


@dataclass
class ApplyReport:
    dry_run: bool
    entries: int = 0
    written: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)


class Applier:
    def __init__(self, rules: C.Rules, repo: C.Repo, dry_run: bool):
        self.rules, self.repo, self.dry_run = rules, repo, dry_run
        self.tree = C.WorkTree(rules.root)
        self.limit = C.row_limit(rules)
        self.dirty = M.dirty_paths(rules.root)
        self._rows: dict[str, dict[str, C.Row]] = {}
        self.report = ApplyReport(dry_run)

    def rows_of(self, entity: str) -> dict[str, C.Row]:
        if entity not in self._rows:
            self._rows[entity] = {r.rel: r for r in C.entity_rows(self.tree, self.rules, self.repo, entity)}
        return self._rows[entity]

    def reject(self, path: str, reason: str) -> None:
        self.report.rejected.append({"path": path, "reason": reason})

    def skip(self, path: str, reason: str) -> None:
        self.report.skipped.append({"path": path, "reason": reason})

    def apply_all(self, entries: list) -> ApplyReport:
        seen: set[str] = set()
        for entry in entries:
            self.report.entries += 1
            if not isinstance(entry, dict):
                self.reject(str(entry)[:80], "pozycja nie jest mapą {path, description}")
                continue
            raw_path = entry.get("path", entry.get("file"))   # some subagents hand it back as `file`
            rel, why = normalise_path(raw_path, self.rules.root)
            if rel is None:
                self.reject(str(raw_path), why)
                continue
            if rel in seen:
                self.reject(rel, "ścieżka powtórzona w wyniku — liczy się pierwsza pozycja")
                continue
            seen.add(rel)
            self.apply_one(rel, entry.get("description"))
        return self.report

    def apply_one(self, rel: str, raw_description) -> None:
        tree = self.tree
        if tree.is_dir(rel):
            kind = DIR
        elif tree.is_file(rel):
            kind = FILE
        else:
            self.reject(rel, "ścieżka nie wskazuje istniejącego pliku ani katalogu")
            return

        # Scope: the rows the generated sections of the owning entity hold.
        owner = self.repo.owner(rel)
        row = self.rows_of(owner).get(rel) if owner else None
        if row is None or row.kind != ("file" if kind == FILE else "dir"):
            self.reject(rel, "spoza zakresu — to nie " + ("plik, który sekcja listuje per plik"
                                                         if kind == FILE else "wiersz podkatalogu sekcji generowanej"))
            return
        if kind == FILE and self.rules.excluded(rel):
            self.reject(rel, "spoza zakresu — poddrzewo wyłączone z wymogu opisu (description_exclude)")
            return

        if kind == FILE:
            target, how = rel, None
            has_description = tree.header(rel).description is not None
        else:
            target, how = M.dir_target(tree, self.rules, rel)
            has_description = C.dir_description(tree, self.rules, rel) is not None
        if has_description:
            self.skip(rel, "ma już niepusty opis — bez zmian")
            return

        description, why = clean_text(raw_description)
        if description is None:
            self.reject(rel, why)
            return
        line = C.render_row(C.Row(row.kind, rel, row.name, description), owner)
        if len(line) > self.limit:
            self.reject(rel, f"wiersz katalogu miałby {len(line)} znaków, próg to {self.limit} "
                             "(catalog_row_max_chars) — opis do skrócenia")
            return

        if self.dirty is not None and target in self.dirty:
            self.skip(rel, f"`{target}` ma niezacommitowane zmiany — praca w toku innego czatu")
            return

        if how == M.DIR_NEW_README:
            self.create_readme(rel, target, description)
            return
        header = tree.header(target)
        if header.error:
            self.reject(rel, f"nagłówek `{target}` nieczytelny ({header.error}) — do poprawy ręcznej")
            return
        raw = tree.read_bytes(target)
        try:
            new, outcome = H.add_description(raw, description)
        except H.HeaderEditError as exc:
            self.reject(rel, f"nagłówek `{target}`: {exc}")
            return
        if outcome == "kept":
            self.skip(rel, "ma już niepusty opis — bez zmian")
            return
        if not self.dry_run and new != raw:
            (self.rules.root / target).write_bytes(new)
        self.report.written.append({"kind": kind, "path": rel, "target": target, "outcome": outcome})

    def create_readme(self, rel: str, target: str, description: str) -> None:
        try:
            data = H.header_only(description)
        except H.HeaderEditError as exc:
            self.reject(rel, f"nowy README.md: {exc}")
            return
        if self.dry_run:
            if (self.rules.root / target).exists():
                self.reject(rel, f"`{target}` już istnieje — nie jest nadpisywany")
                return
        else:
            try:
                with open(self.rules.root / target, "xb") as fh:   # never over a file that appeared meanwhile
                    fh.write(data)
            except FileExistsError:
                self.reject(rel, f"`{target}` już istnieje — nie jest nadpisywany")
                return
        self.report.written.append({"kind": DIR, "path": rel, "target": target, "outcome": "new-readme"})


def apply_results(rules: C.Rules, repo: C.Repo, entries: list, dry_run: bool) -> ApplyReport:
    return Applier(rules, repo, dry_run).apply_all(entries)


def apply_text(report: ApplyReport) -> str:
    verb = "do zapisu" if report.dry_run else "zapisane"
    title = ("przebieg próbny, nic nie zapisano" if report.dry_run else "z zapisem")
    out = [f"# describe-apply — zapis opisów z wyniku fali ({title})", ""]
    files = sum(1 for w in report.written if w["kind"] == FILE)
    out.append(f"- pozycji w wyniku: {report.entries}")
    out.append(f"- {verb}: {len(report.written)} (pliki {files}, podkatalogi {len(report.written) - files})")
    out.append(f"- pominięte: {len(report.skipped)} (opis już jest albo plik ma niezacommitowane zmiany)")
    out.append(f"- odrzucone: {len(report.rejected)}")
    out.append("")
    out.append(f"## {verb[0].upper() + verb[1:]} ({len(report.written)})")
    out.append("")
    out.extend(f"- `{w['path']}` → `{w['target']}` ({w['outcome']})" for w in report.written)
    if not report.written:
        out.append("- brak")
    out.append("")
    out.append(f"## Pominięte ({len(report.skipped)})")
    out.append("")
    out.extend(f"- `{s['path']}` — {s['reason']}" for s in report.skipped)
    if not report.skipped:
        out.append("- brak")
    out.append("")
    out.append(f"## Odrzucone ({len(report.rejected)})")
    out.append("")
    out.extend(f"- `{r['path']}` — {r['reason']}" for r in report.rejected)
    if not report.rejected:
        out.append("- brak")
    return "\n".join(out) + "\n"
