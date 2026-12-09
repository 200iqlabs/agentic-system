#!/usr/bin/env python3
"""What the system can do — skills and processes, read from the files at the moment of the call.

    tools/py skills/sa-help/scripts/capabilities.py                         # everything, Markdown for a person
    tools/py skills/sa-help/scripts/capabilities.py --layer company         # one layer
    tools/py skills/sa-help/scripts/capabilities.py --layer department:SALES
    tools/py skills/sa-help/scripts/capabilities.py --area user-guidance    # one area of responsibility
    tools/py skills/sa-help/scripts/capabilities.py --json                  # the same, for another script

Why a script: the skill list a model sees is cut to a budget, and the skills whose
descriptions are dropped are exactly the ones nobody has used yet. So "what can you do" is
answered from the files, by this script, never from that list and never counted by a model.
Nothing is committed: every call reads the tree as it is now.

What it lists:

  skills      by layer — the foundation, the company, each department, then the repository's own
              sources the configuration names — and inside a layer by `metadata.area`: the name, the
              first sentence of the description, and the mark of a skill only the person starts
              (`disable-model-invocation: true`), shown as a command. External and plugin sources are
              not listed; one line names them.
  processes   the `processes` each layer declares (a department in its marker file, the company in its
              file, the foundation in `foundation-processes.yaml`), with the skills of that layer whose
              area is the process.

The skills are read by the one skill reader, the skill validator of `sa-skill-creator`
(`resolve_sources`, `read_skill`, its configuration), imported, never re-implemented here. Options:
`--root` (default: the git work tree of the current directory), `--config` and `--schema` (as the
validator takes them; the defaults are the validator's).

Exit 0 — the list was printed, with a note wherever a source is missing; 2 — a bad argument (an
unknown layer form, a department that does not exist, a configuration that cannot be read).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

SCRIPT = Path(__file__).resolve()
# This file is `<foundation>/skills/sa-help/scripts/capabilities.py`; the skill reader lies beside it.
VALIDATOR = SCRIPT.parents[2] / "sa-skill-creator" / "scripts" / "validate.py"
READER_MODULE = "sa_help_skill_reader"

SUMMARY_MAX = 200           # a summary longer than this is cut at a word in the Markdown form
NO_AREA = "no area"
# Words a period follows without ending a sentence ("e.g. a list" is not two sentences).
ABBREVIATIONS = {"e.g", "i.e", "etc", "vs", "cf", "approx", "np", "tj", "itd", "itp", "m.in", "ds", "wg", "ok"}
SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*(?=\s|$)")
LAYER_FORMS = "foundation, company, local or department:<NAME>"


class BadArgument(Exception):
    """An argument the script cannot work with — exit code 2."""


# ─────────────────────────────── small readers ───────────────────────────────

def first_sentence(text: str) -> str:
    """The first sentence of `text`, whitespace folded; the whole text when no sentence ends in it."""
    text = " ".join(str(text or "").split())
    for match in SENTENCE_END.finditer(text):
        before = text[:match.start()].rsplit(" ", 1)[-1].lstrip("(\"'“‘[").lower()
        if before in ABBREVIATIONS or (len(before) == 1 and before.isalpha()):
            continue
        return text[:match.end()]
    return text



def shorten(text: str, limit: int = SUMMARY_MAX) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit - 1].rsplit(" ", 1)[0].rstrip(",;:—–- ")
    return cut + "…"


def user_only(header: dict) -> bool:
    value = header.get("disable-model-invocation")
    return value is True or str(value).strip().lower() == "true"


def load_reader():
    """(the skill validator as a module, why it could not be loaded)."""
    if READER_MODULE in sys.modules:
        return sys.modules[READER_MODULE], None
    if not VALIDATOR.is_file():
        return None, f"the skill reader {VALIDATOR} is missing — skills and processes are not listed"
    try:
        spec = importlib.util.spec_from_file_location(READER_MODULE, VALIDATOR)
        module = importlib.util.module_from_spec(spec)
        sys.modules[READER_MODULE] = module         # its dataclasses look the module up while it loads
        spec.loader.exec_module(module)
        return module, None
    except Exception as exc:  # noqa: BLE001 — a reader that does not load is a note, not a crash
        sys.modules.pop(READER_MODULE, None)
        return None, (f"the skill reader {VALIDATOR} could not be loaded ({exc.__class__.__name__}: {exc}) — "
                      "skills and processes are not listed")


def git_root(start: Path) -> Path | None:
    try:
        done = subprocess.run(["git", "-C", str(start), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True, encoding="utf-8")
    except OSError:
        return None
    out = done.stdout.strip()
    return Path(out).resolve() if done.returncode == 0 and out else None


def schema_file(reader, root: Path, given: str | None) -> Path:
    """The task contract, chosen the way the skill validator chooses it."""
    if given:
        return Path(given)
    own = root / "tools" / "tasks" / "schema.yaml"
    return own if own.is_file() else reader.SCRIPT.parents[3] / "tools" / "tasks" / "schema.yaml"


def parse_layer(value: str) -> str:
    value = value.strip()
    if value in ("foundation", "company", "local"):
        return value
    if value.startswith("department:") and value.split(":", 1)[1].strip():
        return "department:" + value.split(":", 1)[1].strip()
    raise argparse.ArgumentTypeError(f"`{value}` is not a layer — use {LAYER_FORMS}")


# ─────────────────────────────── layers and skills ───────────────────────────────

def describe_layer(source, examples: list[str]) -> dict:
    """The layer a skill source stands for: its key (what `--layer` matches), title and path."""
    if source.kind == "foundation":
        return {"key": "foundation", "kind": "foundation", "title": "Foundation", "path": source.path}
    if source.kind == "company":
        return {"key": "company", "kind": "company", "title": "Company", "path": source.path}
    if source.kind == "department":
        home = source.department or source.path.rsplit("/", 1)[0]
        name = Path(home).name
        example = home in examples
        title = f"Department {name}" + (" (the template's example)" if example else "")
        return {"key": f"department:{name}", "kind": "department", "name": name, "title": title,
                "path": source.path, "example": example}
    return {"key": f"local:{source.path}", "kind": source.kind, "title": "Repository's own source (transitional)",
            "path": source.path}


def layer_matches(layer: dict, wanted: str | None) -> bool:
    if wanted is None:
        return True
    if wanted.startswith("department:"):
        return layer["kind"] == "department" and layer.get("name", "").lower() == wanted.split(":", 1)[1].lower()
    if wanted == "local":
        return layer["kind"] == "local"
    return layer["key"] == wanted


def skill_entry(skill) -> dict:
    header = skill.header or {}
    description = " ".join(str(header.get("description") or "").split())
    area = skill.metadata.get("area")
    return {
        "name": skill.name,
        "path": skill.rel,
        "area": str(area).strip() if area not in (None, "") else None,
        "summary": first_sentence(description),
        "description": description,
        "user_only": user_only(header),
        "contract": skill.contract,
        "problem": skill.header_error,
    }


def read_skills(reader, root: Path, config: dict, sources: list, examples: list[str]) -> tuple[list[dict], list[dict]]:
    """(the listed layers, each with its skills; the sources not listed — external and plugin)."""
    tree = reader.WorkTree(root)
    skip = re.compile(config["skip_pattern"])
    layers: list[dict] = []
    not_listed: list[dict] = []
    order = {"foundation": 0, "company": 1, "department": 2, "local": 3}
    for source in sorted(sources, key=lambda s: order.get(s.kind, 4)):
        names = [n for n in tree.skill_dirs(source.path)
                 if not skip.search(n) and tree.has(f"{source.path}/{n}/{reader.SKILL_FILE}")]
        if source.kind == "external":
            not_listed.append({"path": source.path, "kind": "external", "present": (root / source.path).is_dir(),
                               "count": len(names)})
            continue
        layer = describe_layer(source, examples)
        layer["source"] = source
        layer["skills"] = [skill_entry(s) for s in (reader.read_skill(tree, source, n) for n in names) if s]
        layers.append(layer)
    for plugin in config.get("plugin_sources") or []:
        base = (root / plugin).resolve()
        present = base.is_dir()
        count = sum(1 for e in base.iterdir() if (e / reader.SKILL_FILE).is_file()) if present else 0
        not_listed.append({"path": str(plugin), "kind": "plugin", "present": present, "count": count})
    return layers, not_listed


def processes_of(layers: list[dict]) -> tuple[list[dict], list[str]]:
    """(each layer that declares processes, with the skills of that layer per process; the layers that declare none)."""
    found: list[dict] = []
    none: list[str] = []
    for layer in layers:
        source = layer["source"]
        if layer["kind"] == "local":
            continue            # a repository's own source is no layer with processes of its own
        if not source.processes and not source.processes_problem:     # no list, or an empty one
            none.append(layer["title"])
            continue
        entry = {"layer": layer["key"], "title": layer["title"], "file": source.processes_file,
                 "problem": source.processes_problem, "processes": []}
        for process in source.processes or ():
            entry["processes"].append({"name": process,
                                       "skills": sorted(s["name"] for s in layer["skills"] if s["area"] == process)})
        found.append(entry)
    return found, none




# ─────────────────────────────── the report ───────────────────────────────

def build(args) -> dict:
    """Everything the two forms print, as data; raises BadArgument for an argument it cannot use."""
    if args.root:
        root = Path(args.root).resolve()
        if not root.is_dir():
            raise BadArgument(f"--root {args.root} is not a directory")
    else:
        root = git_root(Path.cwd())
        if root is None:
            raise BadArgument("not inside a git work tree — pass --root")
    report = {"root": str(root), "filters": {"layer": args.layer, "area": args.area},
              "skills": {"layers": [], "not_listed": [], "areas": [], "notes": []},
              "processes": {"layers": [], "none": [], "notes": []}}

    reader, problem = load_reader()
    if reader is None:
        for section in ("skills", "processes"):
            report[section]["notes"].append(problem)
        return report
    try:
        config = reader.load_config(args.config or reader.default_config(root))
    except reader.Unusable as exc:
        raise BadArgument(str(exc)) from exc
    sources, notes, examples = reader.resolve_sources(root, config, args.schema)
    report["skills"]["notes"].extend(notes)
    layers, not_listed = read_skills(reader, root, config, sources, examples)

    if args.layer and args.layer.startswith("department:"):
        departments = [layer["name"] for layer in layers if layer["kind"] == "department"]
        if departments and not any(layer_matches(layer, args.layer) for layer in layers):
            raise BadArgument(f"no department named `{args.layer.split(':', 1)[1]}` — the departments are: "
                              + ", ".join(departments))
    layers = [layer for layer in layers if layer_matches(layer, args.layer)]
    report["skills"]["areas"] = sorted({s["area"] for layer in layers for s in layer["skills"] if s["area"]})

    processes, none = processes_of(layers)
    if args.area:
        for entry in processes:
            entry["processes"] = [p for p in entry["processes"] if p["name"] == args.area]
        processes = [entry for entry in processes if entry["processes"]]
        none = []
        for layer in layers:
            layer["skills"] = [s for s in layer["skills"] if s["area"] == args.area]
    report["processes"]["layers"] = processes
    report["processes"]["none"] = none
    report["skills"]["layers"] = [{k: v for k, v in layer.items() if k != "source"} for layer in layers]
    report["skills"]["not_listed"] = [] if args.layer else not_listed

    return report


def skill_line(skill: dict) -> str:
    name = f"`/{skill['name']}`" if skill["user_only"] else f"`{skill['name']}`"
    if skill["problem"]:
        return f"- {name} — the header cannot be read: {skill['problem']}"
    line = f"- {name} — {shorten(skill['summary']) or 'no description'}"
    if skill["user_only"]:
        line += " · only the person starts it"
    return line


def render_markdown(report: dict) -> str:
    out: list[str] = ["# What the system can do", "",
                      "Read from the files now, by a script — the skill list a model sees is cut to a budget; "
                      "this one is not."]
    layer, area = report["filters"]["layer"], report["filters"]["area"]
    if layer or area:
        narrowed = [f"layer `{layer}`" if layer else "", f"area `{area}`" if area else ""]
        out.append("Narrowed to " + " and ".join(p for p in narrowed if p) + ".")

    # skills
    skills = report["skills"]
    shown = [lay for lay in skills["layers"] if lay["skills"]]
    total = sum(len(lay["skills"]) for lay in shown)
    out += ["", f"## Skills — {total}"]
    for lay in shown:
        out += ["", f"### {lay['title']} — {len(lay['skills'])} · `{lay['path']}`"]
        groups: dict[str, list[dict]] = {}
        for skill in lay["skills"]:
            groups.setdefault(skill["area"] or NO_AREA, []).append(skill)
        for group in sorted(groups, key=lambda g: (g == NO_AREA, g)):
            out += ["", f"*{group}*"]
            out += [skill_line(s) for s in sorted(groups[group], key=lambda s: s["name"])]
    empty = [lay for lay in skills["layers"] if not lay["skills"]]
    if not total:
        out += ["", f"No skill has the area `{area}`. The areas: " + ", ".join(skills["areas"]) + "."
                if area and skills["areas"] else "No skill is listed."]
    elif empty and not area:
        out += ["", "No skills yet: " + ", ".join(f"{lay['title']} (`{lay['path']}`)" for lay in empty) + "."]
    if skills["not_listed"]:
        parts = []
        for src in skills["not_listed"]:
            count = f"{src['count']} skill(s)" if src["present"] else "not on this station"
            parts.append(f"`{src['path']}` ({src['kind']}, {count})")
        out += ["", "Not listed here, they reach the agent through their own channel: " + ", ".join(parts) + "."]
    out += [f"- note: {n}" for n in skills["notes"]]

    # processes
    processes = report["processes"]
    out += ["", "## Processes"]
    for entry in processes["layers"]:
        out += ["", f"### {entry['title']} · `{entry['file']}`"]
        if entry["problem"]:
            out.append(f"- the list cannot be used: {entry['problem']}")
        for process in entry["processes"]:
            names = ", ".join(f"`{n}`" for n in process["skills"]) or "no skill has this area yet"
            out.append(f"- **{process['name']}** — {names}")
    if area and not processes["layers"]:
        out += ["", f"No layer declares the process `{area}`."]
    elif not processes["layers"] and not processes["none"]:
        out += ["", "No layer declares processes."]
    if processes["none"]:
        out += ["", "Declaring no processes: " + ", ".join(processes["none"]) + "."]
    out += [f"- note: {n}" for n in processes["notes"]]

    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", help="the repository root (default: the git work tree of the current directory)")
    parser.add_argument("--config", help="the skill validator's configuration (default: the validator's own choice)")
    parser.add_argument("--schema", help="the task contract the departments are read from")
    parser.add_argument("--layer", type=parse_layer, help=f"only one layer: {LAYER_FORMS}")
    parser.add_argument("--area", help="only the skills and processes of one area of responsibility")
    parser.add_argument("--json", action="store_true", help="print the list as JSON, for another script")
    args = parser.parse_args(argv)
    try:
        report = build(args)
    except BadArgument as exc:
        print(f"capabilities.py: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        sys.stdout.write(render_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
