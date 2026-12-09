#!/usr/bin/env python3
"""
Rules collector — every rule that applies in one directory, gathered from its homes.

Rules are never merged into one file: the core is overwritten from the template, the company
part and the rules files of departments are written by hand, the stores are data. When an
agent needs all of them at once — to hand them to a subagent, or in a tool that did not load
them by itself — this script collects them from where they live, in the order they apply:

  1. the rules files of the repository root (`CLAUDE.md`, `AGENTS.md`) and every file they
     import with an `@path` line, depth-first, the way Claude Code expands them (outside code,
     relative to the importing file, at most four hops);
  2. the rules files of every directory on the way from the root down to the target, with
     their imports;
  3. the rule stores that bind everywhere — the foundation store at the root and the company
     store (`store.ALWAYS_BINDING`) — then the stores whose directory contains the target. A
     store still waiting outside its home (`target_home` in its header) is listed apart: its
     home is a kind of work, not a path, so no path can say whether it applies.

Nothing is written to disk: the output is a view, and the homes stay the only source.

Usage:
    tools/py tools/rules/collect.py [PATH] [--print] [--root ROOT]

    PATH     the directory (or a file in it) whose rules are wanted; default: the root
    --print  write the text of every file, each under a header line, and each store as the
             light view of its binding rules (accepted and proposed); default: only the list

Exit code: 0; 2 when PATH lies outside the repository.
"""

import argparse
import re
import sys
from pathlib import Path

from store import ALWAYS_BINDING, StoreShapeError, default_root, load_all, refuse_old_home, rel
from view import ordered, render_rule

RULES_FILES = ("CLAUDE.md", "AGENTS.md")
MAX_IMPORT_HOPS = 4
BINDING_STATES = ("accepted", "proposed")

FENCE_RX = re.compile(r"^\s*(```|~~~)")
CODE_SPAN_RX = re.compile(r"`+[^`]*`+")
IMPORT_RX = re.compile(r"(?:(?<=\s)|^)@([^\s`]+)")


def import_candidates(text: str) -> list[tuple[str, ...]]:
    """What may be an `@path` import in the text of one rules file, in order of appearance:
    per `@` token, the paths it may name, most literal first — the token itself, then without
    the punctuation a sentence puts after it. Which of them is an import depends on which file
    exists; `imports_of` decides that against the disk, tools/rules/autoload.py against what a
    commit holds. Tokens inside inline code or a fenced block, and `~` paths, are left out."""
    found: list[tuple[str, ...]] = []
    in_fence = False
    for line in text.splitlines():
        if FENCE_RX.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in IMPORT_RX.finditer(CODE_SPAN_RX.sub(" ", line)):
            token = match.group(1)
            if not token.startswith("~"):
                found.append((token, token.rstrip(".,;:)")))
    return found


def imports_of(path: Path) -> list[Path]:
    """Files imported by `@path` lines of one rules file, in order of appearance.

    Only paths that exist are imports — `@` inside an e-mail address, inside inline code or a
    fenced block, or naming a missing file is text, as it is for Claude Code.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    found: list[Path] = []
    for candidates in import_candidates(text):
        for candidate in candidates:
            target = (path.parent / candidate).resolve()
            if target.is_file():
                found.append(target)
                break
    return found


def expand(path: Path, seen: set[Path], out: list[tuple[Path, str]], note: str, hop: int = 0) -> None:
    """Add a rules file and, depth-first, what it imports; each file once."""
    path = path.resolve()
    if path in seen:
        return
    seen.add(path)
    out.append((path, note))
    if hop >= MAX_IMPORT_HOPS:
        return
    for target in imports_of(path):
        expand(target, seen, out, f"import z {path.name}", hop + 1)


def chain(root: Path, target_dir: Path) -> list[Path]:
    """Directories from the root down to the target, both included."""
    parts = target_dir.relative_to(root).parts
    return [root] + [root.joinpath(*parts[: i + 1]) for i in range(len(parts))]


def collect(root: Path, target: Path):
    root = root.resolve()
    target = target.resolve()
    target_dir = target if target.is_dir() else target.parent
    target_dir.relative_to(root)  # ValueError outside the repository

    files: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    for directory in chain(root, target_dir):
        where = rel(directory, root) if directory != root else "korzeń"
        for name in RULES_FILES:
            candidate = directory / name
            if candidate.is_file():
                expand(candidate, seen, files, f"plik reguł katalogu: {where}")

    stores, _ = load_all(root)
    refuse_old_home(stores)   # a store still named by an old home is not composed into the view as if it were new
    applying, elsewhere = [], []
    for store in stores:
        if store.header.get("target_home"):
            elsewhere.append(store)
            continue
        store_dir = store.path.resolve().parent
        if store.rel in ALWAYS_BINDING or target_dir == store_dir or store_dir in target_dir.parents:
            applying.append(store)

    def order(store):
        # the stores binding everywhere first, in their own order; then from the root down
        if store.rel in ALWAYS_BINDING:
            return (0, ALWAYS_BINDING.index(store.rel))
        return (1, len(store.path.resolve().parent.parts))

    applying.sort(key=order)
    return files, applying, elsewhere


def binding(store) -> list[dict]:
    """The rules of a store that bind, in the order every view shows them."""
    return [r for r in ordered(store.rules) if r.get("state") in BINDING_STATES]


def render(root: Path, target: Path, print_text: bool) -> str:
    """The view `main` prints: the list of rules files and stores, or with `print_text` their text.

    Raises ValueError when the target lies outside the repository. `autoload.py` builds the
    local copy for Codex from this, so the view and that copy cannot drift apart.
    """
    root = root.resolve()
    target = target.resolve()
    files, applying, elsewhere = collect(root, target)

    label = rel(target, root) if target != root else "korzeń repozytorium"
    out: list[str] = []
    if not print_text:
        out += [f"# Reguły obowiązujące w: {label}", "", "Pliki reguł, w kolejności wczytania:", ""]
        for i, (path, note) in enumerate(files, start=1):
            out.append(f"{i}. `{rel(path, root)}` — {path.stat().st_size} B — {note}")
        out += ["", "Magazyny reguł, których dom obejmuje tę ścieżkę:", ""]
        for store in applying:
            out.append(f"- `{store.rel}` — dom `{store.home}` — obowiązujących reguł: {len(binding(store))}")
        if elsewhere:
            out += ["", "Magazyny czekające poza swoim domem — obowiązują według nazwy domu, nie ścieżki:", ""]
            for store in elsewhere:
                out.append(f"- `{store.rel}` — dom `{store.home}` — obowiązujących reguł: {len(binding(store))}")
        out += ["", "Treść wszystkich naraz: dodaj `--print`."]
    else:
        out += [f"# Reguły obowiązujące w: {label}",
                "",
                "*Zebrane przez `tools/rules/collect.py` z domów reguł — widok, nie źródło: "
                "poprawki idą do plików wskazanych w nagłówkach.*"]
        for path, note in files:
            out += ["", f"<!-- ==== {rel(path, root)} ({note}) ==== -->", ""]
            out.append(path.read_text(encoding="utf-8").rstrip("\n"))
        for store in applying:
            out += ["", f"<!-- ==== {store.rel} (magazyn reguł, dom {store.home}) ==== -->", "",
                    f"## Magazyn reguł — dom `{store.home}`", ""]
            rules = binding(store)
            if not rules:
                out.append("*(brak obowiązujących reguł)*")
            for rule in rules:
                out += render_rule(rule, full=False)
        if elsewhere:
            out += ["", "Magazyny czekające poza swoim domem — obowiązują według nazwy domu, nie ścieżki "
                        "(`tools/py tools/rules/view.py --home <dom>`):", ""]
            for store in elsewhere:
                out.append(f"- `{store.rel}` — dom `{store.home}`")
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect every rule that applies in one directory.")
    parser.add_argument("path", nargs="?", type=Path, default=None, help="directory or file; default: the root")
    parser.add_argument("--print", action="store_true", dest="print_text", help="write the text, not only the list")
    parser.add_argument("--root", type=Path, default=None, help="repository root")
    args = parser.parse_args()
    root = (args.root or default_root()).resolve()
    target = (args.path or root).resolve()
    try:
        text = render(root, target, args.print_text)
    except ValueError:
        sys.stderr.write(f"{target} lies outside the repository {root}\n")
        return 2
    except StoreShapeError as err:
        sys.stderr.write(f"collect.py: {err}\n")
        return 2
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
