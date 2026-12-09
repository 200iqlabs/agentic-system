#!/usr/bin/env python3
"""
The extension files of a skill, put into the context of the run that starts it.

The rules core (FOUNDATION.md -> "Foundation Skills and Company Content") keeps a foundation skill free of
company content: what the company or one department teaches a skill lives in an extension file at a fixed place —
`<company>/extensions/<skill>.md` for the whole company, `<department>/extensions/<skill>.md` for one department —
and the core tells the agent to read those files before it runs the skill. A sentence in the core is a request;
before this hook it reached a run only where the skill's own SKILL.md named the file. This script is the mechanism
under that sentence, built on the pattern of the lesson bank's hook (skills/sa-skill-creator/scripts/
lesson_bank.py hook) and answering on the same three events, each a fact the harness hands it:

  - `PostToolUse` of the `Skill` tool — the skill's name is the tool's argument;
  - `UserPromptSubmit` of a prompt that opens with `/<skill>`;
  - `PostToolUse` of `Read` on a `SKILL.md` — an agent, a role or a subagent opening a skill by reading its file;
    the skill's name is the name of the folder the file is in.

It looks for the company's file and every department's file of that name — where the company and the departments
are comes from the entity layout module (tools/tasks/layout.py) and the task contract, never from a list
kept here — and adds their text in the core's order, the company's first and then the departments', under a lead
that states the precedence: a department's file over the company's on content, an extension over the skill on
content, the skill on procedure, and a department's file binding only for work in that department. A skill with
no extension file: nothing at all.

Claude Code keeps at most 10 000 characters of a hook's output and turns anything longer into a short preview
(measured for the rule views, tools/rules/README.md), so the text stays under MAX_CHARS: a file that does not fit
is never cut in half — the hook names its path and its size and tells the agent to read it, and the files after
it are still given whole when they fit. Nothing here may stop a run: every fault answers nothing, or one line
saying what the agent has to read itself, and exits 0.

    extensions.py hook  [--root DIR] [--schema PATH] [--max-chars N]         one hook event on standard input
    extensions.py where SKILL [--root DIR] [--schema PATH]                   the skill's extension files, one a line;
                                                                             exit 1 when it has none
    extensions.py show  SKILL [--root DIR] [--schema PATH] [--max-chars N]   the text the hook would add, or nothing
    extensions.py settings SKILL [--department NAME] [--root DIR] [--schema PATH]
                                                                             the skill's settings as JSON; exit 1 with
                                                                             one line a problem

Settings. An extension wins on content and the skill on procedure, so a step with modes a deployment chooses is
declared by the skill — `skills/<skill>/settings.yaml`, every setting with its description, its allowed values or
its type, and its default — and set by an extension in one fenced YAML block under the heading `## Settings`.
`settings` merges them in the core's order — the default, the company's value, the department's value when
`--department` names the department the work is in — and checks every value against the declaration. A name the
skill does not declare, a value outside its list, a block that is not a mapping: exit 1, one line a problem, and
the skill stops and asks instead of guessing (change skille-fundamentu-dla-instancji, D4).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
LAYOUT_MODULE = REPO / "tools" / "tasks" / "layout.py"
DEFAULT_SCHEMA = "tools/tasks/schema.yaml"   # the task contract, from the repository root
EXTENSIONS_DIR = "extensions"
MAX_CHARS = 9500                             # Claude Code keeps 10 000 characters of a hook's output
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")  # a plugin's skill (`plugin:skill`) has no extension file here
SLASH = re.compile(r"\s*/([a-z0-9][a-z0-9_-]*)(?:\s|$)")
FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)


@dataclass(frozen=True)
class Extension:
    path: Path                 # absolute
    where: str                 # from the repository root, as the agent reads it
    department: str | None     # None for the company's file


def rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def plural(count: int, one: str, few: str, many: str) -> str:
    """The Polish form of a noun after a number: 1 plik, 2 pliki, 5 plików, 22 pliki, 12 plików."""
    if count == 1:
        return one
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return few
    return many


def size(text: str) -> int:
    """Length as the harness counts it — JavaScript string length, so a character outside the basic plane is two."""
    return len(text.encode("utf-16-le")) // 2


# --- which skill an event starts ------------------------------------------------------------------------------------

def skill_of(event: dict, cwd: Path) -> str | None:
    """The skill a hook event starts — the condition of the hook, read from the event alone."""
    name = event.get("hook_event_name")
    tool = event.get("tool_name")
    if name in ("PreToolUse", "PostToolUse") and tool == "Skill":
        skill = (event.get("tool_input") or {}).get("skill")
        return skill if isinstance(skill, str) and NAME.match(skill) else None
    if name == "UserPromptSubmit":
        match = SLASH.match(str(event.get("prompt") or ""))
        return match.group(1) if match else None
    if name == "PostToolUse" and tool == "Read":
        path = (event.get("tool_input") or {}).get("file_path")
        if not isinstance(path, str) or not path:
            return None
        file = Path(path)
        if file.name != "SKILL.md":
            return None
        file = file if file.is_absolute() else cwd / file
        if not file.is_file():
            return None
        folder = file.parent.name
        return folder if NAME.match(folder) else None
    return None


# --- where the extension files are ----------------------------------------------------------------------------------

def _layout():
    """The entity layout module, loaded by its path under a name of its own — no `sys.path` entry that could let
    another module named `layout` win the import."""
    name = "entity_layout"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, LAYOUT_MODULE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module        # dataclasses look their module up while the class is built
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


def homes(root: Path, schema: Path) -> list[tuple[Path, str | None]]:
    """The folders that may hold extension files, in the core's order: the company's, then every department's by
    name. Raises when the task contract or the layout module cannot be read — the caller says so."""
    layout = _layout()
    found = layout.load(root, layout.load_schema(schema))
    out: list[tuple[Path, str | None]] = []
    company = found.company_entity()
    if company is not None:
        out.append((company, None))
    for department in sorted(found.departments, key=lambda d: d.name):
        out.append((department.path, department.name))
    return out


def find(root: Path, skill: str, schema: Path) -> list[Extension]:
    """The skill's extension files that exist, in the order they are read."""
    if not NAME.match(skill):
        return []
    out = []
    for folder, department in homes(root, schema):
        path = folder / EXTENSIONS_DIR / f"{skill}.md"
        if path.is_file():
            out.append(Extension(path, rel(path, root), department))
    return out


# --- the text ------------------------------------------------------------------------------------------------------

def body_of(path: Path) -> str | None:
    """The file without its header — the header describes the file to tools, the body is what binds the run."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    return FRONT_MATTER.sub("", text, count=1).strip()


def who(ext: Extension) -> str:
    if ext.department is None:
        return "Firma"
    return f"dział {ext.department} — wiąże tylko przy pracy w tym dziale"


def lead(skill: str, found: list[Extension]) -> str:
    departments = any(ext.department is not None for ext in found)
    one = len(found) == 1
    sentences = [f"Skill `{skill}` ma {'plik rozszerzenia' if one else 'pliki rozszerzeń'} (rdzeń reguł → "
                 f"„Foundation Skills and Company Content”) — {'wiąże' if one else 'wiążą'} ten przebieg razem "
                 "z treścią skilla."]
    if departments:
        sentences.append("Kolejność: najpierw plik Firmy, potem plik działu, w którym toczy się praca; plik działu "
                         "wiąże tylko przy pracy w tym dziale. Gdzie plik działu mówi co innego niż plik Firmy, "
                         "wygrywa dział.")
    sentences.append("Gdzie rozszerzenie mówi o treści co innego niż skill, wygrywa rozszerzenie; o procedurze "
                     "rozstrzyga skill.")
    sentences.append("Plik podany niżej w całości jest już w kontekście — nie czytasz go drugi raz; plik podany "
                     "tylko ścieżką przeczytaj sam.")
    return f"## Rozszerzenia skilla `{skill}` — treść Firmy i działów\n\n" + " ".join(sentences)


def block(ext: Extension, body: str) -> str:
    return f"[początek — {who(ext)}: {ext.where}]\n{body}\n[koniec — {ext.where}]"


def pointer(ext: Extension, body: str | None, max_chars: int) -> str:
    if body is None:
        return (f"[{who(ext)}: {ext.where} — pliku nie dało się odczytać; przeczytaj go sam narzędziem Read, a gdy "
                "się nie da, powiedz w wyniku, że pracujesz bez niego]")
    length = size(body)
    chars = plural(length, "znak", "znaki", "znaków")
    return (f"[{who(ext)}: {ext.where} — plik ma {length} {chars} i nie mieści się w tym, co hak może podać (limit "
            f"{max_chars} znaków na całe wyjście), więc hak go nie ucina: przeczytaj go w całości narzędziem Read, "
            "zanim zaczniesz pracę skilla]")


def render(skill: str, found: list[Extension], max_chars: int = MAX_CHARS) -> str:
    """The lead and each file, whole or as a pointer to its path — never longer than max_chars."""
    if not found:
        return ""
    head = lead(skill, found)
    items = []
    for ext in found:
        body = body_of(ext.path)
        items.append((None if body is None else block(ext, body), pointer(ext, body, max_chars)))
    parts = [head]
    used = size(head)
    for index, (whole, short) in enumerate(items):
        reserve = sum(size(rest) + 2 for _, rest in items[index + 1:])
        chosen = whole if whole is not None and used + 2 + size(whole) + reserve <= max_chars else short
        parts.append(chosen)
        used += 2 + size(chosen)
    text = "\n\n".join(parts)
    while size(text) > max_chars and len(parts) > 1:      # even the pointers do not fit: name the rest by command
        parts.pop()
        left = len(found) - (len(parts) - 1)
        tail = (f"[i jeszcze {left} {plural(left, 'plik', 'pliki', 'plików')} rozszerzeń poza limitem haka — ścieżki: "
                f"`tools/py tools/extensions/extensions.py where {skill}`]")
        text = "\n\n".join(parts + [tail])
    return text if size(text) <= max_chars else ""


def broken(skill: str) -> str:
    return (f"[Skill `{skill}` może mieć pliki rozszerzeń, ale hak nie ustalił, gdzie leżą Firma i działy (kontrakt "
            f"zadań albo moduł układu encji się nie wczytał) — sprawdź sam, czy istnieje `<company>/extensions/{skill}.md` "
            f"albo `<department>/extensions/{skill}.md`, i przeczytaj je przed pracą skilla; układ pokazuje "
            "`tools/py tools/tasks/layout.py --schema tools/tasks/schema.yaml`]")


def text_for(root: Path, skill: str, schema: Path, max_chars: int = MAX_CHARS) -> str:
    try:
        found = find(root, skill, schema)
    except Exception:  # noqa: BLE001 — a contract that cannot be read is said once, never raised into a run
        return broken(skill)
    return render(skill, found, max_chars)


# --- settings ------------------------------------------------------------------------------------------------------

SETTINGS_FILE = "settings.yaml"
SETTINGS_HEADING = re.compile(r"(?m)^##[ \t]+Settings[ \t]*\r?$")
NEXT_HEADING = re.compile(r"(?m)^#{1,2}[ \t]+\S")
FENCE = re.compile(r"^```ya?ml[ \t]*\r?\n(.*?)^```[ \t]*$", re.S | re.M)
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class SettingsError(Exception):
    """One or more problems, each a line for the person."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def declared(root: Path, skill: str) -> dict:
    """The skill's declared settings: {name: {description, values | type, default, …}} — {} for a skill that
    declares none. Raises SettingsError for a declaration file that cannot be used."""
    import yaml
    path = root / "skills" / skill / SETTINGS_FILE
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise SettingsError([f"{rel(path, root)}: cannot be read — {exc}"]) from None
    found = data.get("settings") if isinstance(data, dict) else None
    if not isinstance(found, dict) or not all(isinstance(v, dict) and "default" in v for v in found.values()):
        raise SettingsError([f"{rel(path, root)}: `settings` must map every name to a declaration with a `default`"])
    return found


def block_of(ext: Extension, root: Path) -> dict:
    """The mapping an extension sets under `## Settings` — {} when it has no such section. Raises SettingsError."""
    import yaml
    text = body_of(ext.path)
    if text is None:
        raise SettingsError([f"{ext.where}: cannot be read"])
    heading = SETTINGS_HEADING.search(text)
    if heading is None:
        return {}
    rest = text[heading.end():]
    following = NEXT_HEADING.search(rest)
    section = rest[:following.start()] if following else rest
    fence = FENCE.search(section)
    if fence is None:
        raise SettingsError([f"{ext.where}: `## Settings` has no ```yaml block"])
    try:
        data = yaml.safe_load(fence.group(1))
    except yaml.YAMLError as exc:
        raise SettingsError([f"{ext.where}: the ```yaml block under `## Settings` cannot be read — {exc}"]) from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SettingsError([f"{ext.where}: the block under `## Settings` must be a mapping of setting to value"])
    return data


def value_problems(name: str, value, spec: dict) -> list[str]:
    """Why `value` cannot be the setting `name` — [] when it can."""
    if "values" in spec:
        allowed = spec["values"]
        return [] if value in allowed else [f"`{name}: {value}` is not one of {allowed}"]
    kind = spec.get("type", "text")
    if not isinstance(value, str):
        return [f"`{name}` must be a text"]
    if kind == "pattern":
        used = PLACEHOLDER.findall(value)
        allowed = spec.get("allowed", [])
        out = [f"`{name}`: `{{{p}}}` is not one of the placeholders {allowed}" for p in used if p not in allowed]
        out += [f"`{name}` must hold `{{{p}}}` once" for p in spec.get("required", []) if used.count(p) != 1]
        return out
    return []


def settings(root: Path, skill: str, schema: Path, department: str | None = None) -> dict:
    """{"skill", "values", "sources", "unapplied"}: every declared setting's value and where it
    came from, and what the other departments' files set — checked like the rest, applied only
    with their `--department`, and named so a department's value never goes unseen. Raises
    SettingsError."""
    if not NAME.match(skill):
        raise SettingsError([f"`{skill}` is not a skill name"])
    spec = declared(root, skill)
    values = {name: decl["default"] for name, decl in spec.items()}
    sources = {name: "default" for name in spec}
    try:
        found = find(root, skill, schema)
        known = {name for _, name in homes(root, schema) if name is not None}
    except Exception as exc:  # noqa: BLE001 — the contract or the layout module: said, not raised
        raise SettingsError([f"the extension files cannot be found — {exc}"]) from None
    if department is not None and department not in known:
        raise SettingsError([f"`{department}` is not a department of the task contract"])
    problems: list[str] = []
    unapplied: dict[str, dict] = {}
    for ext in found:
        applied = ext.department is None or ext.department == department
        block = block_of(ext, root)
        for name, value in block.items():
            if name not in spec:
                problems.append(f"{ext.where}: `{name}` is not a setting of {skill} "
                                f"(declared: {', '.join(sorted(spec)) or 'none'})")
                continue
            bad = value_problems(name, value, spec[name])
            if bad:
                problems += [f"{ext.where}: {line}" for line in bad]
                continue
            if applied:
                values[name], sources[name] = value, ext.where
            else:
                unapplied.setdefault(ext.department, {})[name] = value
    if problems:
        raise SettingsError(problems)
    return {"skill": skill, "values": values, "sources": sources, "unapplied": unapplied}


# --- commands ------------------------------------------------------------------------------------------------------

def schema_path(root: Path, given: Path | None) -> Path:
    if given is None:
        return root / DEFAULT_SCHEMA
    return given if given.is_absolute() else root / given


def cmd_hook(root: Path, schema: Path | None, max_chars: int) -> int:
    try:
        event = json.loads(sys.stdin.read() or "{}")
        if not isinstance(event, dict):
            return 0
        cwd = Path(event.get("cwd") or Path.cwd())
        skill = skill_of(event, cwd)
        if not skill:
            return 0
        text = text_for(root, skill, schema_path(root, schema), max_chars)
    except Exception:  # noqa: BLE001 — a hook never breaks a run over an extension file
        return 0
    if not text:
        return 0
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event.get("hook_event_name"),
                                             "additionalContext": text}}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deliver a skill's extension files to the run that starts it.")
    parser.add_argument("command", choices=("hook", "where", "show", "settings"))
    parser.add_argument("skill", nargs="?", help="the skill's name (where, show, settings)")
    parser.add_argument("--department", default=None, help="settings: the department the work is in")
    parser.add_argument("--root", type=Path, default=None, help="repository root (default: this script's)")
    parser.add_argument("--schema", type=Path, default=None, help=f"task contract (default: {DEFAULT_SCHEMA})")
    parser.add_argument("--max-chars", type=int, default=MAX_CHARS, help="the most the hook may print")
    args = parser.parse_args(argv)
    root = (args.root or REPO).resolve()
    if args.command == "hook":
        return cmd_hook(root, args.schema, args.max_chars)
    if not args.skill:
        parser.error(f"`{args.command}` needs the skill's name")
    schema = schema_path(root, args.schema)
    if args.command == "settings":
        try:
            result = settings(root, args.skill, schema, args.department)
        except SettingsError as exc:
            print("\n".join(exc.problems))
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "where":
        found = find(root, args.skill, schema)
        for ext in found:
            print(ext.where)
        return 0 if found else 1
    sys.stdout.write(text_for(root, args.skill, schema, args.max_chars))
    return 0


if __name__ == "__main__":
    sys.exit(main())
