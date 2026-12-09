#!/usr/bin/env python3
"""
Autoload — the files through which every agent tool loads the rules by itself.

The root rules file, `AGENTS.md`, imports the template core and the company part with
`@path` lines. Only Claude Code expands them; every other tool reads `AGENTS.md` alone and
gets the rest only when the agent obeys the instruction to read both files. Each tool has
its own "always on" mechanism instead, and this script sets those files up and keeps them in
step with their sources — the same pattern `tools/sync-skills.sh` follows for skills.

What it writes, per tool (the imported files are read from `AGENTS.md` and, depth-first, from the
files it imports — never listed here):

  Cursor          .cursor/rules/regula-rdzen-i-czesc-firmowa.mdc         git    alwaysApply rule, `@path` references
  Copilot VS Code .github/instructions/regula-rdzen-i-czesc-firmowa.instructions.md
                                                                         git    applyTo "**", Markdown links
                  .github/instructions/regula-dzialu-<dept>.instructions.md
                                                                         git    applyTo "<dept>/**", link to its AGENTS.md
                  .vscode/settings.json → chat.includeReferencedInstructions: true
                                                                         local  VS Code follows the links only with it
  Antigravity     .agents/rules/regula-<name>.md, one per imported file  git    `@[label](path)`, pasted by the tool —
                                                                                only when it fits the per-file limit
  Codex           AGENTS.override.md                                     local  a copy: `collect.py --print` of the root —
                                                                                only when it fits the chain limit
  Claude Code     <dept>/CLAUDE.md with `@AGENTS.md`                      git    only where it is missing

Files in git carry references only; the one file holding a copy of the rules' text
(`AGENTS.override.md`) is written only while git ignores it. Every file the script composes
starts with the header "Generowany przez tools/rules/autoload.py — nie edytuj", and the script
removes or rewrites only files carrying that header: anything else in the way is reported and
left alone.

The size limits of Antigravity and Codex are read from the linter configuration
(`rules_size.limits.<name>.max` in tools/context-lint/config.yaml, set by the task on rules
file length limits). The script keeps no copy of them: while they are missing, the
two tools are reported as waiting and get no file.

Usage:
    tools/py tools/rules/autoload.py            write what is missing or stale, report
    tools/py tools/rules/autoload.py --check    change nothing; exit 1 when something is
                                               missing, stale, to be removed or in the way
    tools/py tools/rules/autoload.py --hook     pre-commit: when a source is staged, compose
                                               the files in git from what the commit holds
                                               and stage them; refresh the working tree's for
                                               the eye and the local files. Prints the paths
                                               it staged; messages go to stderr; exit code
                                               always 0.

Exit code (write and check): 0; 1 on a conflict (check: also on pending changes).

What the hook stages comes from what the commit holds — the git index — and never from the
working tree, which is shared with other sessions' work in progress: until 10.10 a commit that
staged one source composed the files in git from every source on the disk and staged them, so
another session's unstaged change to another source — an import added to `company/RULES.md`, a
department's new rules file — rode along in it. The index is read into a snapshot —
the rules files and what they import, the department markers, the task contract, the linter
configuration and the files already in the managed directories — the files are composed there
and staged from there with the task registry generator's staging (tools/tasks/regen.py,
its --stage; borrowed, not copied). The working tree is composed for the eye; nothing of it is
staged.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The root of the code this script runs with: the repository, or the copy the pre-commit hook
# took out of the index — which holds the template's tools beside ours.
CODE_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import yaml  # noqa: E402

from collect import RULES_FILES, expand, import_candidates, render  # noqa: E402
from store import ALWAYS_BINDING, StoreShapeError, default_root, rel  # noqa: E402

MARKER = "Generowany przez tools/rules/autoload.py — nie edytuj"
ROOT_RULES = "AGENTS.md"
SCHEMA = "tools/tasks/schema.yaml"
LAYOUT_MODULE_DIR = "tools/tasks"
LINT_CONFIG = "tools/context-lint/config.yaml"
LIMITS_KEY = "rules_size"          # rules_size.limits.<name>.max
ANTIGRAVITY_LIMIT = "antigravity_rule_file"
CODEX_LIMIT = "codex_chain"

CURSOR_RULE = ".cursor/rules/regula-rdzen-i-czesc-firmowa.mdc"
COPILOT_RULE = ".github/instructions/regula-rdzen-i-czesc-firmowa.instructions.md"
COPILOT_DEPT = ".github/instructions/regula-dzialu-{slug}.instructions.md"
ANTIGRAVITY_RULE = ".agents/rules/regula-{slug}.md"
CODEX_OVERRIDE = "AGENTS.override.md"
VSCODE_SETTINGS = ".vscode/settings.json"
VSCODE_KEY = "chat.includeReferencedInstructions"

# Directories whose files carrying MARKER the script owns: a file there with the header
# that the plan no longer names is removed.
MANAGED_DIRS = (".cursor/rules", ".github/instructions", ".agents/rules")

# Readable names of the files AGENTS.md imports today; any other import gets its path.
KNOWN_IMPORTS = {
    "FOUNDATION.md": ("rdzen-szablonu", "Rdzeń szablonu"),
    "IDENTITY.md": ("tozsamosc-agenta", "Tożsamość agenta"),
    "company/RULES.md": ("czesc-firmowa", "Część firmowa"),
}


@dataclass
class Planned:
    path: str                 # repo-relative, posix
    tool: str
    tracked: bool             # in git (True) or local to the station (False)
    content: str | None       # None: the file must not exist (removed if it carries MARKER)
    why_absent: str = ""      # for content None: the reason, reported


@dataclass
class Outcome:
    path: str
    tool: str
    tracked: bool
    action: str               # ok | create | update | remove | skip | conflict
    detail: str = ""


# --- sources ---------------------------------------------------------------------------


def root_imports(root: Path) -> list[Path]:
    """Files the root AGENTS.md imports — directly or through a file it imports, depth-first,
    the way Claude Code expands them — inside the repository, each once.

    A tool whose rule names only the direct imports would miss a file the core itself imports:
    the identity file, which `FOUNDATION.md` pulls in with its own `@IDENTITY.md` line.
    """
    found: list[tuple[Path, str]] = []
    expand(root / ROOT_RULES, set(), found, "")
    out: list[Path] = []
    for path, _ in found[1:]:
        try:
            path.relative_to(root)
        except ValueError:
            continue
        out.append(path)
    return out


@lru_cache(maxsize=None)
def departments(root: Path) -> tuple[tuple[str, Path], ...]:
    """Departments (folders with the marker file) that carry their own AGENTS.md.

    The layout module is code, so it is loaded from beside this script — the version the commit
    holds when the hook runs a copy — and from the data root only where the code has none."""
    schema_path = root / SCHEMA
    layout_dir = next((base / LAYOUT_MODULE_DIR for base in (CODE_ROOT, root)
                       if (base / LAYOUT_MODULE_DIR / "layout.py").is_file()), None)
    if not schema_path.is_file() or layout_dir is None:
        return ()
    sys.path.insert(0, str(layout_dir))
    import layout  # noqa: E402 — template code, located at run time

    lay = layout.load(root, layout.load_schema(schema_path))
    found = [(d.name, d.path) for d in lay.departments if (d.path / ROOT_RULES).is_file()]
    return tuple(sorted(found, key=lambda item: rel(item[1], root)))


def limits(root: Path) -> dict[str, int | None]:
    """Per-tool byte limits from the linter configuration; None where not set."""
    wanted = {ANTIGRAVITY_LIMIT: None, CODEX_LIMIT: None}
    path = root / LINT_CONFIG
    if not path.is_file():
        return wanted
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return wanted
    section = _find_key(data, LIMITS_KEY)
    table = section.get("limits") if isinstance(section, dict) else None
    if not isinstance(table, dict):
        return wanted
    for name in wanted:
        entry = table.get(name)
        value = entry.get("max") if isinstance(entry, dict) else None
        if isinstance(value, int) and value > 0:
            wanted[name] = value
    return wanted


def _find_key(data, key, depth: int = 0):
    """The value under `key`, at the top level or one section down."""
    if not isinstance(data, dict) or depth > 1:
        return None
    if key in data:
        return data[key]
    for value in data.values():
        found = _find_key(value, key, depth + 1)
        if found is not None:
            return found
    return None


def git_ignores(root: Path, path: str) -> bool:
    result = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", path],
                            capture_output=True)
    return result.returncode == 0


def staged_paths(root: Path) -> set[str]:
    result = subprocess.run(["git", "-C", str(root), "diff", "--cached", "--name-only", "-z"],
                            capture_output=True)
    if result.returncode != 0:
        return set()
    return {p for p in result.stdout.decode("utf-8", "replace").split("\0") if p}


# --- what each tool gets ---------------------------------------------------------------


def num(n: int) -> str:
    """57024 → "57 024" — the way the rest of the repository writes byte counts."""
    return f"{n:,}".replace(",", " ")


def header(extra: str) -> str:
    return f"<!-- {MARKER}. {extra} -->"


def import_name(root: Path, path: Path) -> tuple[str, str]:
    key = rel(path, root)
    if key in KNOWN_IMPORTS:
        return KNOWN_IMPORTS[key]
    return re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-"), key


def to_file(target: str, from_file: str) -> str:
    """Relative path from the directory of `from_file` to `target` (both repo-relative)."""
    depth = len(Path(from_file).parent.parts)
    return "/".join([".."] * depth + [target])


def cursor_rule(root: Path, imports: list[Path]) -> Planned:
    refs = "\n".join(f"@{rel(p, root)}" for p in imports)
    content = (
        "---\n"
        "description: Rdzeń szablonu i część firmowa reguł repozytorium — wczytywane w każdej rozmowie\n"
        "alwaysApply: true\n"
        "---\n"
        f"{header('Zmieniasz importy w AGENTS.md, potem: tools/py tools/rules/autoload.py')}\n"
        "\n"
        "Główny plik reguł to `AGENTS.md` w korzeniu. Ta reguła dołącza do każdej rozmowy pliki,\n"
        "które on importuje, wprost albo przez plik, który sam importuje — ich treść masz\n"
        "w kontekście, więc polecenie przeczytania ich z `AGENTS.md` jest już spełnione:\n"
        "\n"
        f"{refs}\n"
    )
    return Planned(CURSOR_RULE, "Cursor", True, content)


def copilot_rule(root: Path, imports: list[Path]) -> Planned:
    links = "\n".join(
        f"- [{import_name(root, p)[1]} — {rel(p, root)}]({to_file(rel(p, root), COPILOT_RULE)})"
        for p in imports
    )
    content = (
        "---\n"
        'applyTo: "**"\n'
        "description: Rdzeń szablonu i część firmowa reguł repozytorium — wczytywane w każdej rozmowie\n"
        "---\n"
        f"{header('Zmieniasz importy w AGENTS.md, potem: tools/py tools/rules/autoload.py')}\n"
        "\n"
        "Główny plik reguł to `AGENTS.md` w korzeniu. Pliki, które on importuje (wprost albo\n"
        "przez plik, który sam importuje), dołączają tu\n"
        f"odnośniki niżej — przy ustawieniu `{VSCODE_KEY}` w\n"
        "`.vscode/settings.json`, które zakłada ten sam skrypt. Masz ich treść w kontekście —\n"
        "polecenie przeczytania ich z `AGENTS.md` jest spełnione; nie masz — wykonaj je.\n"
        "\n"
        f"{links}\n"
    )
    return Planned(COPILOT_RULE, "Copilot w VS Code", True, content)


def copilot_department(root: Path, name: str, path: Path) -> Planned:
    dept = rel(path, root)
    target = COPILOT_DEPT.format(slug=re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"))
    content = (
        "---\n"
        f'applyTo: "{dept}/**"\n'
        f"description: Plik reguł działu {name} — przy pracy z plikami działu\n"
        "---\n"
        f"{header('Reguły działu piszesz w jego AGENTS.md, nie tutaj')}\n"
        "\n"
        f"Pracujesz na plikach działu {name}. Obowiązuje wtedy plik reguł działu, razem\n"
        "z rdzeniem i częścią firmową:\n"
        "\n"
        f"- [Plik reguł działu {name} — {dept}/{ROOT_RULES}]({to_file(f'{dept}/{ROOT_RULES}', target)})\n"
    )
    return Planned(target, "Copilot w VS Code", True, content)


def antigravity_rules(root: Path, imports: list[Path], limit: int | None) -> list[Planned]:
    out: list[Planned] = []
    for path in imports:
        slug, label = import_name(root, path)
        target = ANTIGRAVITY_RULE.format(slug=slug)
        source = rel(path, root)
        content = (
            "---\n"
            "trigger: always_on\n"
            f"description: {label} reguł repozytorium — {source}, importowany przez AGENTS.md\n"
            "---\n"
            f"{header('Zmieniasz importy w AGENTS.md, potem: tools/py tools/rules/autoload.py')}\n"
            "\n"
            f"@[{label} — {source}]({to_file(source, target)})\n"
        )
        pasted = len(content.encode("utf-8")) + path.stat().st_size
        if limit is None:
            out.append(Planned(target, "Antigravity", True, None,
                               "progi nieustalone — czekają na zadanie o limitach długości plików reguł"))
        elif pasted > limit:
            out.append(Planned(target, "Antigravity", True, None,
                               f"{source}: {num(pasted)} B po wklejeniu, limit {num(limit)} B — "
                               f"brakuje {num(pasted - limit)} B"))
        else:
            out.append(Planned(target, "Antigravity", True, content))
    return out


def root_rules_files(root: Path) -> list[Path]:
    """The root rules files with everything they import — the files the Codex copy is made of."""
    files: list[tuple[Path, str]] = []
    seen: set[Path] = set()
    for name in RULES_FILES:
        if (root / name).is_file():
            expand(root / name, seen, files, "")
    return [path for path, _ in files]


def codex_override(root: Path, limit: int | None, hook: bool = False) -> Planned:
    def absent(why: str) -> Planned:
        return Planned(CODEX_OVERRIDE, "Codex", False, None, why)

    if limit is None:
        return absent("progi nieustalone — czekają na zadanie o limitach długości plików reguł")
    parts = root_rules_files(root)
    floor = sum(p.stat().st_size for p in parts)
    if floor > limit:
        # The copy holds at least these files; composing it (every store is loaded) is not needed.
        return absent(f"same pliki reguł mają {num(floor)} B, limit {num(limit)} B — brakuje co najmniej "
                      f"{num(floor - limit)} B")
    if not git_ignores(root, CODEX_OVERRIDE):
        return absent(f"{CODEX_OVERRIDE} nie jest ignorowany przez gita — kopia treści reguł nie może "
                      "trafić do repozytorium")
    target = root / CODEX_OVERRIDE
    if hook and target.is_file() and managed(target):
        # A commit is not the place to pay for loading every store: the copy is recomposed only
        # when one of its sources is newer than the copy itself.
        stores = [root / store for store in ALWAYS_BINDING]
        newest = max(p.stat().st_mtime for p in parts + stores if p.is_file())
        if newest <= target.stat().st_mtime:
            return Planned(CODEX_OVERRIDE, "Codex", False, target.read_text(encoding="utf-8"))
    body = render(root, root, print_text=True)
    content = (
        f"{header('Lokalny, poza gitem. Codex czyta go zamiast AGENTS.md w korzeniu; źródła to pliki wymienione niżej, a ten plik składa na nowo tools/py tools/rules/autoload.py')}\n"
        "\n"
        f"{body}"
    )
    size = len(content.encode("utf-8"))
    if size > limit:
        return absent(f"złożona treść {num(size)} B, limit {num(limit)} B — brakuje {num(size - limit)} B")
    return Planned(CODEX_OVERRIDE, "Codex", False, content)


def department_claude(root: Path, name: str, path: Path) -> Planned:
    target = f"{rel(path, root)}/CLAUDE.md"
    content = (
        f"{header('Reguły działu piszesz w AGENTS.md obok; ten plik tylko go importuje, bo Claude Code w naszym trybie sam nie czyta zagnieżdżonego AGENTS.md')}\n"
        f"@{ROOT_RULES}\n"
    )
    return Planned(target, "Claude Code", True, content)


def plan(root: Path, hook: bool = False, local: bool = True) -> list[Planned]:
    """Every file the script owns under `root`; without `local`, only the files in git."""
    imports = root_imports(root)
    caps = limits(root)
    out: list[Planned] = []
    if imports:
        out.append(cursor_rule(root, imports))
        out.append(copilot_rule(root, imports))
    for name, path in departments(root):
        out.append(copilot_department(root, name, path))
    out += antigravity_rules(root, imports, caps[ANTIGRAVITY_LIMIT])
    if local:
        out.append(codex_override(root, caps[CODEX_LIMIT], hook))
    for name, path in departments(root):
        out.append(department_claude(root, name, path))
    # Managed files the plan no longer names — a removed import or department.
    named = {p.path for p in out}
    for directory in MANAGED_DIRS:
        folder = root / directory
        if not folder.is_dir():
            continue
        for file in sorted(folder.iterdir()):
            key = rel(file, root)
            if file.is_file() and key not in named and managed(file):
                out.append(Planned(key, "—", True, None, "źródło już go nie wymaga"))
    return out


# --- applying ----------------------------------------------------------------------------


def managed(path: Path) -> bool:
    try:
        return MARKER in path.read_text(encoding="utf-8")[:2000]
    except (OSError, UnicodeDecodeError):
        return False


def only_import(text: str) -> bool:
    """True for a CLAUDE.md that does nothing but import the AGENTS.md next to it."""
    stripped = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    return [ln.strip() for ln in stripped.splitlines() if ln.strip()] == [f"@{ROOT_RULES}"]


def settle(root: Path, item: Planned, write: bool) -> Outcome:
    path = root / item.path
    exists = path.is_file()
    if item.content is None:
        if exists and managed(path):
            if write:
                path.unlink()
            return Outcome(item.path, item.tool, item.tracked, "remove", item.why_absent)
        if exists:
            return Outcome(item.path, item.tool, item.tracked, "conflict",
                           f"plik bez nagłówka skryptu stoi tam, gdzie nie powinno być pliku ({item.why_absent})")
        return Outcome(item.path, item.tool, item.tracked, "skip", item.why_absent)

    if exists:
        current = path.read_text(encoding="utf-8")
        if current == item.content:
            return Outcome(item.path, item.tool, item.tracked, "ok")
        if item.path.endswith("/CLAUDE.md") and only_import(current):
            return Outcome(item.path, item.tool, item.tracked, "ok", "ręczny, sam import — zostaje")
        if not managed(path):
            return Outcome(item.path, item.tool, item.tracked, "conflict",
                           "plik bez nagłówka skryptu — nie nadpisuję; reguły z niego przenieś do AGENTS.md")
        action = "update"
    else:
        action = "create"
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(item.content)
    return Outcome(item.path, item.tool, item.tracked, action)


def settle_vscode(root: Path, write: bool) -> Outcome:
    path = root / VSCODE_SETTINGS
    tool = "Copilot w VS Code"
    if not path.is_file():
        if write:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps({VSCODE_KEY: True}, indent=2) + "\n")
        return Outcome(VSCODE_SETTINGS, tool, False, "create", f"{VSCODE_KEY}: true")
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # VS Code allows comments; a file with them is not rewritten, only read.
        if re.search(rf'"{re.escape(VSCODE_KEY)}"\s*:\s*true', text):
            return Outcome(VSCODE_SETTINGS, tool, False, "ok")
        return Outcome(VSCODE_SETTINGS, tool, False, "conflict",
                       f"plik z komentarzami — dopisz ręcznie \"{VSCODE_KEY}\": true")
    if not isinstance(data, dict):
        return Outcome(VSCODE_SETTINGS, tool, False, "conflict", "to nie jest obiekt JSON")
    if data.get(VSCODE_KEY) is True:
        return Outcome(VSCODE_SETTINGS, tool, False, "ok")
    if write:
        data[VSCODE_KEY] = True
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return Outcome(VSCODE_SETTINGS, tool, False, "update", f"{VSCODE_KEY}: true")


def sources(root: Path, items: list[Planned]) -> set[str]:
    """Paths whose change can change what the script writes to tracked files."""
    found = {ROOT_RULES, "CLAUDE.md", SCHEMA, LINT_CONFIG, "tools/rules/autoload.py",
             "tools/rules/collect.py"}
    found |= {rel(p, root) for p in root_imports(root)}
    for name, path in departments(root):
        base = rel(path, root)
        found |= {f"{base}/{ROOT_RULES}", f"{base}/CLAUDE.md", f"{base}/box.yaml"}
    found |= {i.path for i in items if i.tracked}
    return found


# --- the hook: what the commit holds ----------------------------------------------------


def regen_module(root: Path):
    """The task registry generator, bound to `root`. Only its git helpers are used — the
    snapshot of the index and the staging that mirrors `git add` — and they need nothing of a
    contract but the root, so it is bound to the template's own contract, which comes with the
    same copy of the code and cannot be out of step with it."""
    sys.path.insert(0, str(CODE_ROOT / LAYOUT_MODULE_DIR))
    import regen  # noqa: E402 — template code, located at run time, imported only by the hook

    regen.configure(root, regen.DEFAULT_SCHEMA)
    return regen


def snapshot_index(snapshot: Path, entries: dict[str, tuple[str, str]], regen) -> None:
    """Write under `snapshot` what plan() reads, as the index holds it: the task contract, the
    linter configuration, the files already in the managed directories, every rules file and
    department marker, every `.gitattributes` (which `git add` reads when it stages), and,
    depth-first, everything the root rules files import."""
    fixed = {SCHEMA, LINT_CONFIG, ROOT_RULES, *RULES_FILES}
    names = {ROOT_RULES, "CLAUDE.md", ".gitattributes"}
    first = [p for p in entries
             if p in fixed or p.rsplit("/", 1)[-1] in names
             or any(p.startswith(d + "/") for d in MANAGED_DIRS)]
    regen.write_snapshot(snapshot, first, entries)
    written = set(first)
    # The department marker is named by the contract the commit holds.
    marker = "box.yaml"
    if (snapshot / SCHEMA).is_file():
        section = (yaml.safe_load((snapshot / SCHEMA).read_text(encoding="utf-8")) or {})
        section = section.get("departments") if isinstance(section, dict) else None
        if isinstance(section, dict) and section.get("marker"):
            marker = str(section["marker"])
    markers = [p for p in entries if p.rsplit("/", 1)[-1] == marker and p not in written]
    regen.write_snapshot(snapshot, markers, entries)
    written |= set(markers)
    # What the root rules files import, file by file: a candidate the index holds is an import.
    # A file already written (a rules file is, by its name) is still read for its own imports.
    todo = [p for p in RULES_FILES if p in written]
    read: set[str] = set(todo)
    while todo:
        found: list[str] = []
        for path in todo:
            try:
                text = (snapshot / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for candidates in import_candidates(text):
                for candidate in candidates:
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(path), candidate))
                    if target in entries:
                        if target not in read:
                            read.add(target)
                            found.append(target)
                        break
        regen.write_snapshot(snapshot, [p for p in found if p not in written], entries)
        written |= set(found)
        todo = found


def stage_from_index(root: Path, say) -> list[str]:
    """Compose the files in git from what the commit holds and stage them; the paths staged."""
    regen = regen_module(root)
    regen.absolute_git_env()
    entries = regen.index_entries()
    with tempfile.TemporaryDirectory(prefix="autoload-stage-", ignore_cleanup_errors=True) as tmp:
        snapshot = Path(tmp).resolve()
        snapshot_index(snapshot, entries, regen)
        outcomes = [settle(snapshot, item, write=True) for item in plan(snapshot, local=False)]
        for o in outcomes:
            if o.action in ("create", "update", "remove", "conflict"):
                say(describe(o, check=False))
        written = [o.path for o in outcomes if o.action in ("create", "update")]
        staged = regen.stage_files(snapshot, written, entries)
    removed = [o.path for o in outcomes if o.action == "remove" and o.path in entries]
    if removed:
        try:
            regen.git("update-index", "--force-remove", "--", *removed)
            staged += removed
        except regen.GitError as refused:
            say(f"autoload: {', '.join(removed)} — nie zdjęte z commita: {refused}")
    return staged


SYMBOLS = {"ok": "✓", "create": "＋", "update": "↻", "remove": "−", "skip": "·", "conflict": "✗"}
VERBS = {"ok": "aktualny", "create": "założony", "update": "zaktualizowany", "remove": "usunięty",
         "skip": "nie powstał", "conflict": "konflikt"}
CHECK_VERBS = {"create": "brakuje", "update": "nieaktualny", "remove": "do usunięcia"}


def describe(o: Outcome, check: bool) -> str:
    verb = CHECK_VERBS.get(o.action, VERBS[o.action]) if check else VERBS[o.action]
    where = "git" if o.tracked else "lokalny"
    line = f"{SYMBOLS[o.action]} {o.tool}: {o.path} ({where}) — {verb}"
    return f"{line}: {o.detail}" if o.detail else line


def readable_output() -> None:
    """Print UTF-8 whoever started the script.

    tools/py starts Python in UTF-8 mode, but the script may be started another way — a bare
    `python` into a pipe on Windows writes in the locale code page, and cp1250 has no ✓, so
    the report died on its first line. The fix: a stream
    already in UTF-8 keeps its error handler: in UTF-8 mode that one escapes bytes that are
    not UTF-8, so a path printed for the hook's `git add` comes back unchanged.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        if (getattr(stream, "encoding", None) or "").lower().replace("_", "-") in ("utf-8", "utf8"):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass  # a stream that refuses is still one we can write to


def hook(root: Path, say) -> int:
    """--hook. The files in git are touched only in a commit that stages one of their sources —
    a rules file anywhere counts, so a department's rules file the commit deletes does too — and
    then composed from what the commit holds and staged here; the working tree's are composed
    for the eye. The local files are refreshed on every commit. Prints the paths it staged.
    Nothing here fails the commit: a working tree the plan cannot be made of costs only the
    working tree's files, never what the commit holds."""
    try:
        items = plan(root, hook=True)
        known = sources(root, items)
    except Exception as exc:  # noqa: BLE001 — the hook must never block a commit
        say(f"autoload: pliki w katalogu roboczym pominięte — {exc}")
        items, known = [], {SCHEMA, LINT_CONFIG}
    staged = staged_paths(root)
    in_play = bool(staged & known) or any(
        p.rsplit("/", 1)[-1] in (ROOT_RULES, "CLAUDE.md") for p in staged)
    printed: list[str] = []
    if in_play:
        try:
            printed = stage_from_index(root, say)
        except Exception as exc:  # noqa: BLE001 — the hook must never block a commit
            say(f"autoload: pliki reguł w gicie nie przeliczone dla tego commita — {exc}")
    outcomes = [settle(root, item, write=True) for item in items if in_play or not item.tracked]
    outcomes.append(settle_vscode(root, True))
    for o in outcomes:
        if not o.tracked and o.action in ("create", "update", "remove", "conflict"):
            say(describe(o, check=False))
    # A machine contract, read line by line by the hook: a bare \n on every platform.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")
    for path in printed:
        print(path)
    return 0


def main() -> int:
    readable_output()
    parser = argparse.ArgumentParser(description="Set up the files through which every agent tool loads the rules.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="change nothing; exit 1 when anything is pending")
    mode.add_argument("--hook", action="store_true",
                      help="pre-commit mode: compose the files in git from the index, stage them, print their paths")
    parser.add_argument("--root", type=Path, default=None, help="repository root")
    args = parser.parse_args()
    root = (args.root or default_root()).resolve()
    say = (lambda s: print(s, file=sys.stderr)) if args.hook else print

    if args.hook:
        return hook(root, say)
    try:
        items = plan(root)

        outcomes: list[Outcome] = []
        for item in items:
            outcomes.append(settle(root, item, write=not args.check))
    except StoreShapeError as err:   # a root store in the old shape: nothing is composed from it
        print(f"autoload: {err}", file=sys.stderr)
        return 2
    outcomes.append(settle_vscode(root, not args.check))

    changed = [o for o in outcomes if o.action in ("create", "update", "remove")]
    conflicts = [o for o in outcomes if o.action == "conflict"]

    for o in outcomes:
        say(describe(o, check=args.check))
    say("")
    counts = {a: sum(1 for o in outcomes if o.action == a) for a in SYMBOLS}
    say(f"Pliki automatycznego wczytywania reguł: {counts['ok']} aktualnych, "
        f"{counts['create'] + counts['update'] + counts['remove']} "
        f"{'do zmiany' if args.check else 'zmienionych'}, {counts['skip']} niezałożonych, "
        f"{counts['conflict']} konfliktów")
    if args.check:
        return 1 if changed or conflicts else 0
    return 1 if conflicts else 0


if __name__ == "__main__":
    sys.exit(main())
