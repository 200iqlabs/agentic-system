#!/usr/bin/env python3
"""The one deterministic reader of skills: placement, completeness, delivery channel.

    tools/py <this skill>/scripts/validate.py                      # every skill, as the working tree holds it
    tools/py <this skill>/scripts/validate.py <skill dir> ...      # the named skills
    tools/py <this skill>/scripts/validate.py --staged             # the skills this commit stages, as staged
    tools/py <this skill>/scripts/validate.py --require-contract <skill dir>   # a skill just created
    tools/py <this skill>/scripts/validate.py --list               # the channel inventory, one row per skill
    tools/py <this skill>/scripts/validate.py --pending            # what the banks hold for a person: proposals, open cases

Options: `--root ROOT` (default: the git work tree of the current directory), `--config FILE`
(this repository's sources, heading names, exceptions, thresholds — every key optional;
default: `tools/skills/config.yaml` under the root, when it exists), `--schema FILE` (the task
contract the departments are read from).

What it checks is a skill's **shape**, never its content — whether a rule in a skill is a
good rule is a person's judgement, and the contract keeps that judgement with a person.

Every skill, in every source:
  header       SKILL.md has a front matter that reads as YAML, with `name` and `description`
  name         `name` equals the folder name — linking shows only the folder name
  placement    the prefix says where the skill lies: foundation `sa-`, a department its own prefix, the
               company the prefix `company/company.yaml` declares; a repository's own source (`kind: local`)
               is transitional — a warning at every skill in it, an error at a skill a commit adds to it
  channel      the skill arrives once: one source, no tracked copy in an editor directory, no twin in a plugin
  uses         what `metadata` declares the skill uses (`tools`, `shell_commands`, `write_dirs`, `web_domains`,
               `subagents`) is text — a bad one is an error
               under the contract or not
  hard-coded   a warning when a department's or the company's skill — SKILL.md or a text file beside it, not its
               lesson bank and not an `extensions/` folder — names a person of the people registry or a brand whose
               folder lies in `<company folder>/brand/`; the names come from those two homes, never from this file.
               A skill built for one platform declares it in `metadata.platform` (brand folder names, separated by
               spaces) and may name that brand; a declared name with no brand folder is a warning of its own
  description-length, length, heavy — warnings for a skill outside the contract

A skill that declares the contract (`metadata.contract`), and every new skill:
  contract     the version is known; the contract is not dropped once declared
  area         `metadata.area` names the area of responsibility the skill belongs to
  gates        `metadata.gates` names the skill's gates, or `none`
  sections     Output contract · Gates · Edge cases · After the run — each present and not empty
  bank         the lesson bank is valid and named in SKILL.md — `lessons.yaml` beside it, or for a foundation
               skill `lessons/<skill>.yaml` at the root, and no bank with records in a foundation skill's folder
  unrouted     every file beside SKILL.md is named in it — a file nothing routes to is never read
  heavy        no dependency folder and no large asset inside the skill
  foundation   a foundation skill names no department, no department's skill and no company skill
  naming       a warning when the name and the area disagree with the processes the skill's layer lists —
               a department under `processes` in its marker file, the company in `company/company.yaml`,
               the foundation in `foundation-processes.yaml`

The company's skills lie in `<company folder>/skills` — the company folder is `company`, or the
configuration's `company` key — and are found without being configured, like the departments'.

Exit code 0 — no error (warnings do not change it); 1 — at least one ERROR; 2 — the
validator cannot judge (no repository, an unreadable configuration).

`--staged` is the pre-commit hook's form: it judges only the skills the commit stages, from
the staged content, and prints nothing when the commit stages none — another session's
unstaged edit of a skill cannot stop somebody else's commit. There a skill added by the
commit must declare the contract and may not lie in a transitional source, and a skill that
declared the contract in HEAD must still declare it.
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

SCRIPT = Path(__file__).resolve()
sys.path.insert(0, str(SCRIPT.parent))
import lesson_bank  # noqa: E402 — the bank's own checks live with its reader and writer

SKILL_FILE = "SKILL.md"
CONFIG_PATH = Path("tools") / "skills" / "config.yaml"
CONTRACT_VERSIONS = ("1",)
FOUNDATION_PREFIX = "sa-"
# The foundation's processes, in the shape a department lists its own under `processes` in its marker file.
FOUNDATION_PROCESSES = SCRIPT.parents[1] / "foundation-processes.yaml"
# The company layer: its folder has a fixed place, so the file beside its skills declares — it marks nothing.
COMPANY_DIR = "company"
COMPANY_FILE = "company.yaml"
SOURCE_KINDS = ("foundation", "local", "company", "external", "department")

# The four sections a skill under the contract carries, by the start of their heading. A
# deployment whose skills are written in another language adds its own names in `headings`.
SECTIONS = {
    "output_contract": ["output contract"],
    "gates": ["gates"],
    "edge_cases": ["edge cases"],
    "after_the_run": ["after the run"],
}

DEFAULTS = {
    "skip_pattern": r"(-workspace|skill-snapshot)",
    "editor_dirs": [".claude/skills", ".github/skills", ".cursor/skills", ".agents/skills"],
    "description_max": 250,       # the list of skills a model sees has a character budget; a long entry pushes other skills out of it
    "skill_lines_warn": 500,
    "skill_chars_warn": 15000,    # SKILL.md is read in full on every run: the procedure and gates in it, the rest beside it
    "heavy_file_kb": 500,
    "bank_review_days": lesson_bank.DEFAULT_REVIEW_DAYS,
}
CONFIG_KEYS = set(DEFAULTS) | {"foundation", "company", "sources", "plugin_sources", "headings",
                                "placement_exceptions", "labels"}
HEAVY_DIRS = ("node_modules", "venv", ".venv", "site-packages")
# Beside SKILL.md these need no mention in it: the bank has a check of its own, the rest is
# read by a tool, not routed to by the skill.
UNROUTED_EXEMPT = {SKILL_FILE, lesson_bank.FILE_NAME, lesson_bank.LEGACY_FILE_NAME, "AGENTS.md", "CLAUDE.md", "LICENSE",
                   "LICENSE.md", "LICENSE.txt", "__pycache__"}
# What the skeleton leaves for the author to fill with a real path; a run cannot use them as they are.
TEMPLATE_PLACEHOLDERS = ("<path to sa-skill-creator>", "<this skill's folder>")
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
# What a skill may declare it uses (contract.md, part 2 → What the skill uses).
USES = ("tools", "shell_commands", "write_dirs", "web_domains", "subagents")
# What a skill of a department or of the company may not carry as it stands: the people come from
# the people registry, read through its reader in the foundation's `tools/people/`; the brands are
# the folders of `<company folder>/brand/`, where a brand's system lies. Neither list lives here.
PEOPLE_TOOL = SCRIPT.parents[3] / "tools" / "people" / "people_registry.py"
BRAND_DIR = "brand"
HARD_CODED_RULE = "skill-bez-nazw-na-sztywno"
# The text files of a skill: its instructions, data, scripts and the patterns it fills (styles, pages, templates).
HARD_CODED_SUFFIXES = (".md", ".yaml", ".yml", ".py", ".css", ".html", ".htm", ".json", ".txt", ".csv", ".toml",
                       ".svg", ".js", ".mjs", ".ts", ".sh", ".j2", ".jinja", ".jinja2", ".tmpl", ".tpl")
# Not judged: an extension may carry names (the rule's anti-scope), and so may the evidence of a case in a bank.
HARD_CODED_SKIP_DIRS = ("extensions", "__pycache__", *HEAVY_DIRS)
HARD_CODED_SKIP_FILES = (lesson_bank.FILE_NAME, lesson_bank.LEGACY_FILE_NAME)
HARD_CODED_FILES_SHOWN = 3


class Unusable(Exception):
    """The validator cannot judge — exit code 2."""


# ─────────────────────────────── the tree, two ways ───────────────────────────────

def git(root: Path, *args: str) -> tuple[int, str]:
    try:
        done = subprocess.run(["git", "-C", str(root), "-c", "core.quotePath=false", *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError:
        return 1, ""
    return done.returncode, done.stdout


class WorkTree:
    """The files as they lie on disk."""

    def __init__(self, root: Path):
        self.root = root

    def skill_dirs(self, source: str) -> list[str]:
        base = self.root / source
        if not base.is_dir():
            return []
        return sorted(p.name for p in base.iterdir() if p.is_dir() and not p.name.startswith("."))

    def entries(self, rel: str) -> list[str]:
        base = self.root / rel
        return sorted(p.name for p in base.iterdir()) if base.is_dir() else []

    def has(self, rel: str) -> bool:
        return (self.root / rel).is_file()

    def read(self, rel: str) -> str | None:
        path = self.root / rel
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8", errors="replace")

    def files(self, rel: str) -> list[str]:
        base = self.root / rel
        if not base.is_dir():
            return []
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file())


class Index:
    """The files as the commit would record them — the git index."""

    def __init__(self, root: Path):
        self.root = root
        code, out = git(root, "ls-files", "-z")
        if code != 0:
            raise Unusable("not a git repository — `--staged` reads the index")
        self.paths = [p for p in out.split("\0") if p]
        self._known = set(self.paths)

    def _under(self, rel: str) -> list[str]:
        prefix = rel.rstrip("/") + "/"
        return [p for p in self.paths if p.startswith(prefix)]

    def skill_dirs(self, source: str) -> list[str]:
        prefix = source.rstrip("/") + "/"
        return sorted({p[len(prefix):].split("/", 1)[0] for p in self._under(source) if "/" in p[len(prefix):]})

    def entries(self, rel: str) -> list[str]:
        prefix = rel.rstrip("/") + "/"
        return sorted({p[len(prefix):].split("/", 1)[0] for p in self._under(rel)})

    def has(self, rel: str) -> bool:
        return rel in self._known

    def read(self, rel: str) -> str | None:
        if rel not in self._known:
            return None
        code, out = git(self.root, "show", f":{rel}")
        return out if code == 0 else None

    def files(self, rel: str) -> list[str]:
        return sorted(self._under(rel))


# ─────────────────────────────── configuration and sources ───────────────────────────────

@dataclass(frozen=True)
class Source:
    path: str               # repository-relative
    kind: str               # foundation | local | company | external | department
    prefix: str | None = None       # a department's or the company's prefix
    department: str | None = None   # a department's repository-relative path
    processes: tuple[str, ...] | None = None    # the processes the layer lists; None — it lists none
    processes_file: str | None = None           # the file that lists them — and the company's prefix — as findings name it
    processes_problem: str | None = None        # why the list cannot be used
    prefix_problem: str | None = None           # why the company has no prefix to judge its skills by


def read_processes(path: Path) -> tuple[tuple[str, ...] | None, str | None]:
    """(the layer's processes, a problem) from the `processes` list of a marker-shaped YAML file.

    No file, or no `processes` in it, is a layer that lists none, and the naming check does not
    run for it. A list the check cannot use is a problem, said at every skill of the layer under
    the contract — never a silent skip."""
    if not path.is_file():
        return None, None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        return None, f"unreadable ({exc.__class__.__name__})"
    if not isinstance(data, dict) or data.get("processes") is None:
        return None, None
    raw = data["processes"]
    if not isinstance(raw, list) or not all(isinstance(p, str) and SLUG.match(p) for p in raw):
        return None, "`processes` must be a list of process names in kebab-case"
    return tuple(raw), None


def read_company_prefix(path: Path) -> tuple[str | None, str | None]:
    """(the company's prefix, why there is none) from the company's file. Its skills are judged by the prefix it
    declares, so a missing one is said at every company skill — never a silent skip."""
    if not path.is_file():
        return None, "does not exist"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        return None, f"is unreadable ({exc.__class__.__name__})"
    raw = data.get("prefix") if isinstance(data, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        return None, "declares no `prefix`"
    return raw.strip(), None


def default_config(root: Path) -> str | None:
    """The repository's own configuration, at its fixed place — picked up without being asked for."""
    path = root / CONFIG_PATH
    return str(path) if path.is_file() else None


def load_config(path: str | None) -> dict:
    config = dict(DEFAULTS)
    if not path:
        return config
    try:
        given = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise Unusable(f"cannot read the configuration {path}: {exc}") from exc
    if not isinstance(given, dict):
        raise Unusable(f"the configuration {path} is not a mapping")
    unknown = sorted(set(given) - CONFIG_KEYS)
    if unknown:
        raise Unusable(f"unknown key(s) in the configuration {path}: {', '.join(unknown)}")
    config.update(given)
    for source in config.get("sources") or []:
        if not isinstance(source, dict) or not source.get("path") or source.get("kind") not in ("local", "external"):
            raise Unusable("every entry of `sources` needs `path` and `kind` (`local` or `external`) — the foundation "
                           "source is `foundation`, the company's is found in its folder, the departments' come "
                           "from the layout")
    if "company" in given and (not isinstance(given["company"], str) or not given["company"].strip()):
        raise Unusable("`company` names the company folder, relative to the repository root")
    for entry in config.get("placement_exceptions") or []:
        if not isinstance(entry, dict) or not entry.get("skill") or not str(entry.get("reason") or "").strip():
            raise Unusable("every entry of `placement_exceptions` needs `skill` and `reason`")
    headings = config.get("headings") or {}
    if not isinstance(headings, dict) or set(headings) - set(SECTIONS):
        raise Unusable(f"`headings` maps {', '.join(SECTIONS)} to lists of heading names")
    return config


def _load_module(path: Path, name: str):
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module
    except Exception:  # noqa: BLE001 — a module that does not load is reported by the caller
        sys.modules.pop(name, None)
        return None



def _inside(root: Path, path: Path) -> str | None:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def own_path(root: Path) -> PurePosixPath | None:
    """This file's path in the repository `root`. Under the root, it is where the file lies. Run
    from a copy of the code outside it — the pre-commit hook may run one taken out of the git
    index — it is the longest tail of the copy's path that names a file under the root: the
    copy keeps the repository's layout. None when neither finds it."""
    inside = _inside(root, SCRIPT)
    if inside is not None:
        return PurePosixPath(inside)
    for i in range(1, len(SCRIPT.parts)):
        tail = PurePosixPath(*SCRIPT.parts[i:])
        if (root / tail).is_file():
            return tail
    return None


def resolve_sources(root: Path, config: dict, schema_path: str | None) -> tuple[list[Source], list[str], list[str]]:
    """(sources, notes, example department paths). Departments come from the layout module."""
    notes: list[str] = []
    # The foundation is the folder of skills this file ships in (`<foundation>/sa-skill-creator/
    # scripts/validate.py`), by its path in the repository — not by where a copy of it lies.
    own = own_path(root)
    foundation = (config.get("foundation") or (own.parents[2].as_posix() if own and len(own.parts) >= 3 else None)
                  or "skills")
    processes_rel = own.parents[1] / FOUNDATION_PROCESSES.name if own and len(own.parts) >= 2 else None
    # The processes file lies beside the skill, outside `scripts/`; a copy of the scripts alone
    # has none, and then the repository's is read — what a run from the repository reads.
    processes_path = (FOUNDATION_PROCESSES if FOUNDATION_PROCESSES.is_file() or processes_rel is None
                      else root / processes_rel)
    processes, problem = read_processes(processes_path)
    sources = [Source(str(foundation).rstrip("/"), "foundation", processes=processes, processes_problem=problem,
                      processes_file=processes_rel.as_posix() if processes_rel else FOUNDATION_PROCESSES.as_posix())]
    for entry in config.get("sources") or []:
        sources.append(Source(str(entry["path"]).rstrip("/"), entry["kind"]))

    # The company's skills — found without being configured; its prefix and processes come from its own file.
    company = str(config.get("company") or COMPANY_DIR).strip().rstrip("/")
    company_file = root / company / COMPANY_FILE
    prefix, prefix_problem = read_company_prefix(company_file)
    processes, problem = read_processes(company_file)
    sources.append(Source(f"{company}/skills", "company", prefix, processes=processes,
                          processes_file=f"{company}/{COMPANY_FILE}", processes_problem=problem,
                          prefix_problem=prefix_problem))

    examples: list[str] = []
    template_root = SCRIPT.parents[3]
    layout = _load_module(template_root / "tools" / "tasks" / "layout.py", "skills_layout")
    schema_file = Path(schema_path) if schema_path else root / "tools" / "tasks" / "schema.yaml"
    if not schema_file.is_file() and not schema_path:
        schema_file = template_root / "tools" / "tasks" / "schema.yaml"
    if layout is None or not schema_file.is_file():
        notes.append("the entity layout could not be read — the departments' skills are not judged")
    else:
        try:
            schema = layout.load_schema(schema_file)
            example = schema.get("template_example_entity")
            for dept in layout.load(root, schema).departments:
                rel = _inside(root, dept.path) or dept.path.as_posix()
                if example and (rel == str(example).rstrip("/") or str(example).startswith(rel + "/")):
                    examples.append(rel)
                processes, problem = read_processes(dept.marker)
                sources.append(Source(f"{rel}/skills", "department", dept.prefix, rel, processes=processes,
                                      processes_file=_inside(root, dept.marker) or dept.marker.as_posix(),
                                      processes_problem=problem))
        except Exception as exc:  # noqa: BLE001 — an unreadable contract is a note, not a crash
            notes.append(f"the departments are unreadable ({exc.__class__.__name__}) — their skills are not judged")

    seen: set[str] = set()
    unique = []
    for source in sources:
        if source.path not in seen:
            seen.add(source.path)
            unique.append(source)
    return unique, notes, examples


# ─────────────────────────────── one skill ───────────────────────────────

@dataclass
class Finding:
    level: str      # ERROR | WARN
    where: str      # repository-relative skill folder
    check: str
    message: str


@dataclass
class Skill:
    name: str
    rel: str
    source: Source
    text: str
    entries: list[str]
    header: dict | None = None
    header_error: str | None = None
    body: str = ""
    findings: list[Finding] = field(default_factory=list)

    @property
    def metadata(self) -> dict:
        meta = (self.header or {}).get("metadata")
        return meta if isinstance(meta, dict) else {}

    @property
    def contract(self) -> str | None:
        value = self.metadata.get("contract")
        return None if value is None else str(value)

    def error(self, check: str, message: str) -> None:
        self.findings.append(Finding("ERROR", self.rel, check, message))

    def warn(self, check: str, message: str) -> None:
        self.findings.append(Finding("WARN", self.rel, check, message))


def split_header(text: str) -> tuple[dict | None, str | None, str]:
    match = FRONT_MATTER.match(text)
    if not match:
        return None, "no front matter — the file must open with a YAML header between `---` lines", text
    try:
        header = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return None, f"the front matter is not readable as YAML: {str(exc).splitlines()[0]} — quote a value that " \
                     "holds a colon", text[match.end():]
    if not isinstance(header, dict):
        return None, "the front matter is not a mapping", text[match.end():]
    return header, None, text[match.end():]


def sections(body: str) -> dict[str, str]:
    """Second-level headings outside code fences, each with the text under it."""
    found: dict[str, str] = {}
    current: str | None = None
    fence = False
    for line in body.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        if not fence and re.match(r"^#{1,2} +\S", line):
            current = None
            if line.startswith("## "):
                current = normalise_heading(line[3:])
                found.setdefault(current, "")
            continue
        if current is not None:
            found[current] += line + "\n"
    return found


def normalise_heading(text: str) -> str:
    text = re.sub(r"^[\d.\s)]+", "", text.strip().lower())     # "4. Gates" → "gates"
    return re.sub(r"\s+", " ", text)


def read_skill(tree, source: Source, name: str) -> Skill | None:
    rel = f"{source.path}/{name}"
    text = tree.read(f"{rel}/{SKILL_FILE}")
    if text is None:
        return None
    skill = Skill(name=name, rel=rel, source=source, text=text, entries=tree.entries(rel))
    skill.header, skill.header_error, skill.body = split_header(text)
    return skill


# ─────────────────────────────── the checks ───────────────────────────────

def check_base(skill: Skill, config: dict, exceptions: dict[str, str], departments: dict[str, str],
               company: Source | None, *, new: bool = False) -> None:
    """`departments` maps each department's prefix to its path; `company` is the company's source; `new` — the
    commit adds this skill's SKILL.md."""
    if skill.header is None:
        skill.error("header", skill.header_error or "the front matter is unreadable")
        return
    name = skill.header.get("name")
    description = skill.header.get("description")
    if not isinstance(name, str) or not name.strip():
        skill.error("header", "`name` is missing from the front matter")
    elif name != skill.name:
        skill.error("name", f"`name` is `{name}`, the folder is `{skill.name}` — linking shows the folder name, "
                            "so the two must be one")
    if not isinstance(description, str) or not description.strip():
        skill.error("header", "`description` is missing from the front matter — it is what the skill is chosen by")
    else:
        length = len(description)
        if length > config["description_max"]:
            message = (f"`description` has {length} characters, the limit is {config['description_max']} — "
                       "the list of skills a model sees has a character budget, and a long entry pushes other "
                       "skills out of it")
            (skill.error if skill.contract else skill.warn)("description-length", message)

    check_placement(skill, exceptions, departments, company, new=new)

    lines = skill.text.count("\n") + 1
    chars = len(skill.text)
    over = []
    if chars > config["skill_chars_warn"]:
        over.append(f"{chars} characters (limit {config['skill_chars_warn']})")
    if lines > config["skill_lines_warn"]:
        over.append(f"{lines} lines (limit {config['skill_lines_warn']})")
    if over:
        skill.warn("length", f"SKILL.md has {' and '.join(over)} — keep the procedure and its gates in it and move "
                   "examples, tables and edge cases into files beside it, read by the step that needs them")


def own_homes(company: Source | None) -> str:
    """Where a repository's own skill lies — said wherever a skill lies where no own skill should."""
    folder = company.path if company else f"{COMPANY_DIR}/skills"
    declared = company.processes_file if company else f"{COMPANY_DIR}/{COMPANY_FILE}"
    return (f"an own skill lies in the `skills/` folder of the department whose work it does, with the prefix its "
            f"marker file declares, or in `{folder}/` for work of the whole company that no department runs, with "
            f"the prefix `{declared}` declares")


def check_placement(skill: Skill, exceptions: dict[str, str], departments: dict[str, str], company: Source | None,
                    *, new: bool = False) -> None:
    """The prefix must say what the path says. An exception with its reason silences every finding here."""
    if skill.name in exceptions:
        return
    source = skill.source
    kind = source.kind
    problem = None
    transitional = False
    if kind == "foundation" and not skill.name.startswith(FOUNDATION_PREFIX):
        problem = (f"a foundation skill's name starts with `{FOUNDATION_PREFIX}` — this source is the foundation's, "
                   f"where every update from the template writes, so {own_homes(company)}")
    elif kind == "department":
        if not source.prefix:
            problem = f"the department {source.department} declares no `prefix` in its marker file"
        elif not skill.name.startswith(source.prefix + "-"):
            problem = f"a skill of this department starts with `{source.prefix}-`"
    elif kind == "company":
        where = f"`{source.processes_file}`"
        if not source.prefix:
            problem = (f"a company skill's name starts with the prefix the company declares, and {where} "
                       f"{source.prefix_problem or 'declares no `prefix`'} — declare it in that file as "
                       "`prefix: <word>` (create the file when it is missing): a short word naming the company "
                       "layer, not the company's name")
        elif source.prefix + "-" == FOUNDATION_PREFIX:
            problem = (f"the company's prefix `{source.prefix}` in {where} is the foundation's — give the company "
                       "a prefix of its own, or the two layers cannot be told apart where skills are listed")
        elif source.prefix in departments:
            problem = (f"the company's prefix `{source.prefix}` in {where} is also the prefix of the department "
                       f"{departments[source.prefix]} — give the company a prefix of its own, or the two layers "
                       "cannot be told apart where skills are listed")
        elif not skill.name.startswith(source.prefix + "-"):
            problem = f"a company skill starts with `{source.prefix}-`, the prefix {where} declares"
    elif kind == "local":
        if skill.name.startswith(FOUNDATION_PREFIX):
            problem = f"the prefix `{FOUNDATION_PREFIX}` belongs to foundation skills, and this source is not the foundation's"
        else:
            for prefix in sorted(departments, key=len, reverse=True):
                if skill.name.startswith(prefix + "-"):
                    problem = f"the prefix `{prefix}-` belongs to a department — the skill lies outside its folder"
                    break
            else:
                if company and company.prefix and skill.name.startswith(company.prefix + "-"):
                    problem = (f"the prefix `{company.prefix}-` belongs to the company — the skill lies outside "
                               f"`{company.path}/`")
                else:
                    transitional = True
    if kind == "local" and new:
        skill.error("placement", f"a skill added by this commit does not go into `{source.path}`, a transitional "
                    f"source of this repository — {own_homes(company)}"
                    + (f"; besides, {problem}" if problem else "") + f" (the folder is `{skill.rel}`)")
    elif problem:
        skill.error("placement", f"{problem} (the folder is `{skill.rel}`)")
    elif transitional:
        skill.warn("placement", f"`{source.path}` is a transitional source of this repository — {own_homes(company)}; "
                   "move the skill there, or record why it waits in `placement_exceptions` with its reason "
                   f"(the folder is `{skill.rel}`)")


def check_uses(skill: Skill) -> None:
    """The declaration of what the skill uses (contract.md, part 2 → What the skill uses) is text — an error for
    every skill that carries it otherwise."""
    meta = skill.metadata
    for key in (k for k in USES if k in meta):
        if not isinstance(meta[key], str):
            how = "one command a line" if key == "shell_commands" else "items separated by white space"
            skill.error("uses", f"`metadata.{key}` must be text — `metadata` carries text only; write {how}")


def check_heavy(skill: Skill, tree, root: Path, config: dict) -> None:
    report = skill.error if skill.contract else skill.warn
    for path in tree.files(skill.rel):
        parts = path[len(skill.rel) + 1:].split("/")
        heavy = next((p for p in parts[:-1] if p in HEAVY_DIRS), None)
        if heavy:
            report("heavy", f"`{heavy}/` lies inside the skill — dependencies and runners live in a tool folder, "
                   "and the skill routes to it")
            return
    for path in tree.files(skill.rel):
        full = root / path
        if full.is_file() and full.stat().st_size > config["heavy_file_kb"] * 1024:
            report("heavy", f"`{path[len(skill.rel) + 1:]}` is over {config['heavy_file_kb']} kB — large assets live "
                   "in a tool folder or in the knowledge base, and the skill routes to them")


def check_contract(skill: Skill, tree, config: dict, gate_ids: set[str] | None) -> None:
    meta = skill.metadata
    if skill.contract not in CONTRACT_VERSIONS:
        skill.error("contract", f"`metadata.contract` is {skill.contract!r} — the known version is "
                    f"{', '.join(CONTRACT_VERSIONS)}")
    for key, value in meta.items():
        if not isinstance(value, str) and key not in USES:      # `uses` reports those
            skill.error("contract", f"`metadata.{key}` must be a string (quote it) — every tool that reads a skill "
                        "header expects text there")

    area = meta.get("area")
    if not isinstance(area, str) or not SLUG.match(area):
        skill.error("area", "`metadata.area` must name the area of responsibility the skill belongs to, in kebab-case")

    gates = meta.get("gates")
    if not isinstance(gates, str) or not gates.strip():
        skill.error("gates", "`metadata.gates` must list the gates that guard the skill's acts, "
                    "separated by spaces — or `none`, when the skill performs no irreversible act and holds no rule")
    elif gates.strip() != "none":
        ids = gates.split()
        if "none" in ids:
            skill.error("gates", "`metadata.gates` is either `none` or a list of gates, not both")
        else:
            for gid in ids:
                if gid not in skill.body:
                    skill.error("gates", f"the header names the gate `{gid}` and the skill's text never does — the "
                                "Gates section says where each gate stands and who judges it")

    found = sections(skill.body)
    names = {key: [normalise_heading(n) for n in SECTIONS[key] + list((config.get("headings") or {}).get(key) or [])]
             for key in SECTIONS}
    for key, aliases in names.items():
        heading = next((h for h in found if any(h.startswith(a) for a in aliases)), None)
        shown = " / ".join(f"“{a}”" for a in aliases)
        if heading is None:
            skill.error("sections", f"no section whose heading starts with {shown} (a `## ` heading)")
        elif not found[heading].strip():
            skill.error("sections", f"the section {shown} is empty")

    rel = bank_rel(skill)
    shown = rel if skill.source.kind == "foundation" else lesson_bank.FILE_NAME
    bank_text = tree.read(rel)
    if bank_text is None and skill.source.kind != "foundation":
        if tree.read(f"{skill.rel}/{lesson_bank.LEGACY_FILE_NAME}") is not None:
            skill.error("bank", f"`{lesson_bank.LEGACY_FILE_NAME}` is the bank's old name — rename it `{lesson_bank.FILE_NAME}` "
                        "(`git mv`) and change the name in SKILL.md")
        else:
            skill.error("bank", f"`{lesson_bank.FILE_NAME}` is missing beside SKILL.md — create it with the bank script's "
                        "`init`")
    else:
        if shown not in skill.text:
            where = "at the repository root" if skill.source.kind == "foundation" else "beside it"
            skill.error("bank", f"SKILL.md never names `{shown}`, its lesson bank {where} — the section on what to "
                        "do after a run must send the reader to the bank")
        try:
            doc = lesson_bank.parse(bank_text) if bank_text is not None else lesson_bank.empty(skill.name)
        except lesson_bank.BankError as exc:
            skill.error("bank", f"`{shown}`: {exc}")
        else:
            errors, warnings = lesson_bank.check(doc, skill.name, review_days=config["bank_review_days"])
            for message in errors:
                skill.error("bank", f"`{shown}`: {message}")
            for message in warnings:
                skill.warn("bank", f"`{shown}`: {message}")

    for placeholder in TEMPLATE_PLACEHOLDERS:
        if placeholder in skill.text:
            skill.error("sections", f"the template's placeholder `{placeholder}` is still in SKILL.md — replace it "
                        "with the real path from the repository root")

    for entry in skill.entries:
        if entry in UNROUTED_EXEMPT or entry.startswith("."):
            continue
        if entry not in skill.text:
            skill.error("unrouted", f"`{entry}` lies beside SKILL.md and SKILL.md never names it — a file nothing "
                        "routes to is never read")


def check_naming(skill: Skill) -> None:
    """The name and the area against the processes the skill's layer lists (contract.md, part 2).

    A warning, never an error: a name stands in commands, role files, links and documents, so a
    skill named before the standard keeps its name until a person decides otherwise. A process of
    several words is matched against the whole start of the name, the longest one first. A process id that
    already starts with the layer's prefix is matched as it is — `<process id>-<work>` — not after the prefix."""
    source = skill.source
    if source.kind == "foundation":
        prefix = FOUNDATION_PREFIX
    elif source.kind in ("department", "company") and source.prefix:
        prefix = source.prefix + "-"
    else:
        return
    if source.processes_problem:
        skill.warn("naming", f"`{source.processes_file}`: {source.processes_problem} — the name and the area were "
                   "not checked against the layer's processes")
        return
    area = skill.metadata.get("area")
    if not source.processes or not isinstance(area, str) or not SLUG.match(area) or not skill.name.startswith(prefix):
        return
    # A process id may carry the layer's prefix itself (the standard for new processes since 06.11.2026:
    # unique across departments); the skill of such a process is `<process id>-<work>`, the prefix written once.
    def stem(process: str) -> str:
        return process if process.startswith(prefix) else prefix + process

    named = max((p for p in source.processes if skill.name == stem(p) or skill.name.startswith(stem(p) + "-")),
                key=lambda p: len(stem(p)), default=None)
    where = f"`{source.processes_file}`"
    keep = "renaming a skill that already exists is a person's decision"
    if area in source.processes and named != area:
        skill.warn("naming", f"`metadata.area` is `{area}`, a process of this layer ({where}), and the name does not "
                   f"start with `{stem(area)}` — a skill of a process is named `{stem(area)}-<work>`, or "
                   f"`{stem(area)}` when it is the whole process; a skill outside the process takes an area named "
                   f"after its kind of work ({keep})")
    elif named is not None and area != named:
        skill.warn("naming", f"the name starts with `{stem(named)}`, a process of this layer ({where}), and "
                   f"`metadata.area` is `{area}` — a skill named after a process belongs to it and takes it as its "
                   f"area; a skill outside the process is named `{prefix}<work>` ({keep})")


def bank_rel(skill: Skill) -> str:
    """Where the skill's lesson bank lies, from the repository root. A foundation skill's folder holds the files every
    update from the template overwrites and, in the repository that builds the template, lies in the folder that is
    published — so its bank lies at the root, outside every path an update writes."""
    if skill.source.kind == "foundation":
        return f"{lesson_bank.FOUNDATION_DIR}/{skill.name}.yaml"
    return f"{skill.rel}/{lesson_bank.FILE_NAME}"


def check_stray_bank(skill: Skill, tree) -> None:
    """A bank in a foundation skill's folder is never read; with records in it, it is lost at the next update and
    published with the template. Judged for every foundation skill, under the contract or not."""
    if skill.source.kind != "foundation":
        return
    errors, warnings = lesson_bank.stray_findings(skill.name, lambda name: tree.read(f"{skill.rel}/{name}"))
    for message in errors:
        skill.error("bank", message)
    for message in warnings:
        skill.warn("bank", message)


def check_foundation(skill: Skill, tree, department_sources: list[Source], department_skills: list[str],
                     examples: list[str], company_skills: list[str]) -> None:
    """A foundation skill names no department, no department's skill and no company skill."""
    if skill.source.kind != "foundation":
        return
    needles: list[tuple[re.Pattern, str]] = []
    for source in department_sources:
        if source.department and source.department not in examples:
            needles.append((re.compile(re.escape(source.department) + r"(?![\w-])"),
                            f"the department `{source.department}`"))
    for name in department_skills:
        needles.append((re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])"), f"the department skill `{name}`"))
    for name in company_skills:
        needles.append((re.compile(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])"), f"the company skill `{name}`"))
    if not needles:
        return
    reported: set[str] = set()
    for path in tree.files(skill.rel):
        if not path.endswith((".md", ".yaml", ".yml")) or "/__pycache__/" in path:
            continue
        text = tree.read(path) or ""
        for pattern, what in needles:
            if what not in reported and pattern.search(text):
                reported.add(what)
                skill.error("foundation", f"`{path[len(skill.rel) + 1:]}` names {what} — a foundation skill works "
                            "unchanged in every deployment, so what belongs to one department or to the company "
                            "goes to the extension file of the department the skill serves")


@dataclass(frozen=True)
class Needle:
    """One name a skill of a department or of the company may not carry as it stands."""
    patterns: tuple[re.Pattern, ...]
    what: str       # how a finding names it
    home: str       # where the name comes from — the home the skill points to instead
    brand: str = "" # the brand folder's name, for a brand — what `metadata.platform` declares


def person_needles(root: Path) -> tuple[list[Needle], str | None]:
    """(a needle per person of the people registry, why there are none). A person is an entry that carries a
    first name — the registry's own mark of an entry that is a person, not a vendor's support. The first name is
    matched as written, as a whole word; the id as a whole token (`owner: <id>`, `human:<id>`)."""
    module = _load_module(PEOPLE_TOOL, "skills_validate_people")
    if module is None:
        return [], ("this foundation has no reader of the people registry (tools/people/) — the skills of the "
                    "departments and of the company were not checked for the names of people")
    path = root / module.REGISTRY_REL
    if not path.is_file():
        return [], None         # no registry, no people to name
    try:
        registry = module.load(path)
    except module.RegistryError as exc:
        return [], (f"the people registry is unreadable ({str(exc).splitlines()[0]}) — the skills of the departments "
                    "and of the company were not checked for the names of people")
    needles = []
    home = PurePosixPath(module.REGISTRY_REL).as_posix()
    for person in registry.people:
        if not person.name:
            continue
        needles.append(Needle(
            (re.compile(r"(?<!\w)" + re.escape(person.name) + r"(?!\w)"),
             re.compile(r"(?<![\w-])" + re.escape(person.id) + r"(?![\w-])")),
            f"the person `{person.name}` (`{person.id}`)", f"the people registry (`{home}`)"))
    return needles, None


def brand_needles(root: Path, company_dir: str) -> list[Needle]:
    """A needle per brand whose system lies in `<company folder>/brand/<brand>/`. The folder's name is matched
    case-blind, its words joined by any run of spaces or hyphens — `acme-studio` finds “Acme Studio”,
    “ACME STUDIO”, `acmestudio.com` and the path `brand/acme-studio/`. Not an underscore: a folder name such as
    `ACME_STUDIO` is the name of an entity (a department), which a department's skill may name."""
    base = root / company_dir / BRAND_DIR
    if not base.is_dir():
        return []
    needles = []
    for entry in sorted(p for p in base.iterdir() if p.is_dir() and not p.name.startswith(".")):
        words = re.findall(r"[^\W_]+", entry.name.lower())
        if not words:
            continue
        pattern = re.compile(r"(?<!\w)" + r"[\s-]*".join(re.escape(w) for w in words) + r"(?!\w)", re.IGNORECASE)
        needles.append(Needle((pattern,), f"the brand `{entry.name}`",
                              f"its brand system (`{company_dir}/{BRAND_DIR}/{entry.name}/`)", entry.name))
    return needles


def check_hard_coded(skill: Skill, tree, needles: list[Needle], examples: list[str]) -> None:
    """A skill of a department or of the company names no person of the people registry and no brand of the company
    (rule `skill-bez-nazw-na-sztywno`). A warning: the skill still works here, it only does not work unchanged in
    another company or department; whether a name is the evidence of a case or an example is a person's judgement.
    A skill built for one platform — it makes or does something in that platform and works with no other — declares
    it in `metadata.platform` and may name that one brand; people stay judged."""
    source = skill.source
    if source.kind not in ("department", "company") or not needles or source.department in examples:
        return
    platform = skill.metadata.get("platform")
    declared = set(platform.split()) if isinstance(platform, str) else set()
    brands = {n.brand for n in needles if n.brand}
    for name in sorted(declared - brands):
        skill.warn("hard-coded", f"`metadata.platform` names `{name}`, which is no brand folder in "
                   f"`{BRAND_DIR}/` of the company — declare the folder name of the platform's brand, or drop the "
                   f"declaration (rule `{HARD_CODED_RULE}`)")
    needles = [n for n in needles if n.brand not in declared]
    found: dict[str, list[str]] = {}
    for path in tree.files(skill.rel):
        rel = path[len(skill.rel) + 1:]
        parts = rel.split("/")
        if (not rel.lower().endswith(HARD_CODED_SUFFIXES) or parts[-1] in HARD_CODED_SKIP_FILES
                or any(p in HARD_CODED_SKIP_DIRS for p in parts[:-1])):
            continue
        text = tree.read(path) or ""
        for needle in needles:
            if any(p.search(text) for p in needle.patterns):
                found.setdefault(needle.what, []).append(rel)
    layer = source.department if source.kind == "department" else source.path.rsplit("/", 1)[0]
    for needle in needles:
        files = found.get(needle.what)
        if not files:
            continue
        shown = ", ".join(f"`{f}`" for f in files[:HARD_CODED_FILES_SHOWN])
        if len(files) > HARD_CODED_FILES_SHOWN:
            shown += f" and {len(files) - HARD_CODED_FILES_SHOWN} more"
        skill.warn("hard-coded", f"{shown} name{'s' if len(files) == 1 else ''} {needle.what} — a skill we deliver "
                   "to clients works unchanged in another company or department when only the files it points to "
                   f"are swapped, so it points to {needle.home} or takes the value from the run's input, and what "
                   f"belongs to one company or department goes to the skill's extension file "
                   f"(`{layer}/extensions/{skill.name}.md`; rule `{HARD_CODED_RULE}`)")


# ─────────────────────────────── the run ───────────────────────────────

def load_gate_ids(root: Path) -> tuple[set[str] | None, str | None]:
    """None: a skill's Gates section is the record of its gates."""
    return None, None


def staged_changes(root: Path, sources: list[Source]) -> tuple[set[tuple[str, str]], set[str]]:
    """((source path, skill name) touched by the commit, SKILL.md paths the commit adds)."""
    code, out = git(root, "diff", "--cached", "--name-only", "--no-renames", "--diff-filter=AMD", "-z")
    if code != 0:
        raise Unusable("not a git repository — `--staged` reads the index")
    touched: set[tuple[str, str]] = set()
    foundation = next((s.path for s in sources if s.kind == "foundation"), None)
    banks = lesson_bank.FOUNDATION_DIR + "/"
    for path in (p for p in out.split("\0") if p):
        for source in sources:
            prefix = source.path + "/"
            if path.startswith(prefix) and "/" in path[len(prefix):]:
                touched.add((source.path, path[len(prefix):].split("/", 1)[0]))
        rest = path[len(banks):]
        if foundation and path.startswith(banks) and "/" not in rest and rest.endswith(".yaml"):
            touched.add((foundation, rest[:-len(".yaml")]))
    # With rename detection a moved skill is a rename, not an addition — it is not a new skill.
    _, out = git(root, "diff", "--cached", "--name-status", "-M", "--diff-filter=A", "-z")
    fields = [f for f in out.split("\0") if f]
    added = {fields[i + 1] for i in range(0, len(fields) - 1, 2) if fields[i] == "A"}
    return touched, added


def head_text(root: Path, rel: str) -> str | None:
    code, out = git(root, "show", f"HEAD:{rel}")
    return out if code == 0 else None


def check_bank_history(skill: Skill, tree, root: Path) -> None:
    """In a commit, no record of the bank is deleted and no state moves backwards — also when a foundation skill's
    bank moves out of its folder, and when its file at the root is deleted (no file there reads as an empty bank)."""
    rel = bank_rel(skill)
    old_bank = head_text(root, rel)
    if old_bank is None and skill.source.kind == "foundation":
        for name in (lesson_bank.FILE_NAME, lesson_bank.LEGACY_FILE_NAME):      # the bank as it lay before it moved out
            old_bank = head_text(root, f"{skill.rel}/{name}")
            if old_bank is not None:
                break
    new_bank = tree.read(rel)
    if old_bank is None or (new_bank is None and skill.source.kind != "foundation"):
        return
    shown = rel if skill.source.kind == "foundation" else lesson_bank.FILE_NAME
    try:
        new_doc = lesson_bank.parse(new_bank) if new_bank is not None else lesson_bank.empty(skill.name)
        for message in lesson_bank.compare(lesson_bank.parse(old_bank), new_doc):
            skill.error("bank", f"`{shown}`: {message}")
    except lesson_bank.BankError:
        pass        # an unreadable bank is already reported, or was unreadable before


def run(root: Path, config: dict, *, staged: bool = False, paths: list[str] | None = None,
        require_contract: bool = False, schema_path: str | None = None,
        read_all: bool = False) -> tuple[list[Skill], list[Finding], list[str], dict]:
    """(skills judged, findings outside any skill, notes, inventory).

    Only the judged skills are read; the rest are known by name, which is all the channel and
    placement checks need of them — so a commit that stages no skill costs two git calls."""
    sources, notes, examples = resolve_sources(root, config, schema_path)
    exceptions = {str(e["skill"]): str(e["reason"]) for e in config.get("placement_exceptions") or []}
    empty = {"sources": sources, "every": [], "exceptions": exceptions, "tracked_in_editors": {}, "plugin_names": {}}
    touched: set[tuple[str, str]] = set()
    added: set[str] = set()
    if staged:
        touched, added = staged_changes(root, sources)
        if not touched:
            return [], [], notes, empty
    tree = Index(root) if staged else WorkTree(root)
    skip = re.compile(config["skip_pattern"])
    loose: list[Finding] = []

    known: list[tuple[Source, str]] = []       # every skill of every source, by name
    for source in sources:
        for name in tree.skill_dirs(source.path):
            if skip.search(name):
                continue
            if not tree.has(f"{source.path}/{name}/{SKILL_FILE}"):
                if not staged:
                    loose.append(Finding("WARN", f"{source.path}/{name}", "header",
                                         "no SKILL.md — the folder is not a skill and is never linked"))
                continue
            known.append((source, name))

    # which of them this run judges
    new_skills: set[str] = set()
    if staged:
        chosen = [(s, n) for s, n in known if (s.path, n) in touched]
        new_skills = {f"{s.path}/{n}" for s, n in chosen if f"{s.path}/{n}/{SKILL_FILE}" in added}
    elif paths:
        wanted = set()
        for raw in paths:
            path = Path(raw)
            path = path.parent if path.name == SKILL_FILE else path
            rel = _inside(root, path if path.is_absolute() else Path.cwd() / path)
            if rel is None:
                raise Unusable(f"{raw} lies outside the repository {root}")
            wanted.add(rel)
        chosen = [(s, n) for s, n in known if f"{s.path}/{n}" in wanted]
        missing = sorted(wanted - {f"{s.path}/{n}" for s, n in chosen})
        if missing:
            raise Unusable("not a skill of any source this repository declares: " + ", ".join(missing)
                           + " — a skill lies directly in a source folder and holds SKILL.md")
    else:
        chosen = [(s, n) for s, n in known if s.kind != "external"]
    judged = [read_skill(tree, s, n) for s, n in chosen]
    every = [read_skill(tree, s, n) for s, n in known] if read_all else judged

    department_sources = [s for s in sources if s.kind == "department"]
    departments: dict[str, str] = {}            # a department's prefix → its path
    for source in department_sources:
        if source.prefix:
            departments.setdefault(source.prefix, source.department or source.path)
    department_skills = sorted(n for s, n in known if s.kind == "department" and s.department not in examples)
    company = next((s for s in sources if s.kind == "company"), None)
    company_skills = sorted(n for s, n in known if s.kind == "company")

    # channel — a name arrives once
    by_name: dict[str, list[str]] = {}
    for source, name in known:
        by_name.setdefault(name, []).append(f"{source.path}/{name}")
    tracked_in_editors: dict[str, str] = {}
    code, out = git(root, "ls-files", "-z", "--", *config["editor_dirs"])
    if code == 0:
        for path in (p for p in out.split("\0") if p):
            for editor in config["editor_dirs"]:
                prefix = editor.rstrip("/") + "/"
                if path.startswith(prefix) and "/" in path[len(prefix):]:
                    tracked_in_editors.setdefault(path[len(prefix):].split("/", 1)[0], editor)
    plugin_names: dict[str, str] = {}
    for plugin in config.get("plugin_sources") or []:
        base = (root / plugin).resolve()
        if base.is_dir():
            for entry in base.iterdir():
                if (entry / SKILL_FILE).is_file():
                    plugin_names.setdefault(entry.name, str(plugin))
        else:
            notes.append(f"the plugin source {plugin} is not on this station — a twin in the plugin is not checked")

    needles: list[Needle] = []
    if any(s.source.kind in ("department", "company") for s in judged):
        needles, people_note = person_needles(root)
        if people_note:
            notes.append(people_note)
        needles += brand_needles(root, str(config.get("company") or COMPANY_DIR).strip().rstrip("/"))

    needs_gates = any(s.contract or s.rel in new_skills or require_contract for s in judged)
    gate_ids, gate_note = load_gate_ids(root) if needs_gates else (None, None)
    if gate_note and any((s.metadata.get("gates") or "none").strip() != "none" for s in judged if s.contract):
        notes.append(gate_note)

    for skill in judged:
        check_base(skill, config, exceptions, departments, company, new=skill.rel in new_skills)
        if skill.header is not None:
            check_uses(skill)

        twins = [rel for rel in by_name[skill.name] if rel != skill.rel]
        if twins:
            skill.error("channel", f"the name `{skill.name}` also comes from {', '.join(twins)} — "
                        "a skill that arrives twice is two entries nobody can tell apart")
        if skill.name in tracked_in_editors:
            skill.error("channel", f"`{tracked_in_editors[skill.name]}/{skill.name}` is tracked in git — a copy in an "
                        "editor directory is a second channel beside the link made from this source")
        if skill.name in plugin_names:
            skill.error("channel", f"the plugin source {plugin_names[skill.name]} carries a skill of the same name")
        else:
            bare = skill.name
            if skill.source.kind == "foundation" and bare.startswith(FOUNDATION_PREFIX):
                bare = bare[len(FOUNDATION_PREFIX):]
            elif (skill.source.kind in ("department", "company") and skill.source.prefix
                  and bare.startswith(skill.source.prefix + "-")):
                bare = bare[len(skill.source.prefix) + 1:]
            if bare != skill.name and bare in plugin_names:
                skill.warn("channel", f"the plugin source {plugin_names[bare]} carries `{bare}` — if it is this skill "
                           "under its old name, it arrives twice")

        if skill.header is None:
            continue
        must = require_contract or skill.rel in new_skills
        if staged and not skill.contract:
            old = head_text(root, f"{skill.rel}/{SKILL_FILE}")
            if old is not None:
                old_header, _, _ = split_header(old)
                old_meta = (old_header or {}).get("metadata")
                if isinstance(old_meta, dict) and old_meta.get("contract") is not None:
                    skill.error("contract", "the skill declared the contract in HEAD and no longer does — "
                                "a contract once declared is not dropped")
        if not skill.contract and must:
            reason = "a skill added by this commit" if skill.rel in new_skills else "this skill"
            skill.error("contract", f"{reason} must declare the skill contract (`metadata.contract: \"1\"` and what "
                        "follows from it) — build it with the sa-skill-creator skill")
        check_heavy(skill, tree, root, config)
        check_stray_bank(skill, tree)
        if skill.contract:
            check_contract(skill, tree, config, gate_ids)
            check_naming(skill)
            if staged:
                check_bank_history(skill, tree, root)
        check_foundation(skill, tree, department_sources, department_skills, examples, company_skills)
        check_hard_coded(skill, tree, needles, examples)

    inventory ={"sources": sources, "every": every, "exceptions": exceptions,
                 "tracked_in_editors": tracked_in_editors, "plugin_names": plugin_names}
    return judged, loose, notes, inventory


# ─────────────────────────────── output ───────────────────────────────

def print_findings(skills: list[Skill], loose: list[Finding], notes: list[str], *, quiet_when_empty: bool) -> int:
    findings = loose + [f for s in skills for f in s.findings]
    errors = [f for f in findings if f.level == "ERROR"]
    warnings = [f for f in findings if f.level == "WARN"]
    if quiet_when_empty and not findings:
        return 0        # the hook's form says nothing about a commit it has no complaint about
    for finding in sorted(findings, key=lambda f: (f.level != "ERROR", f.where, f.check)):
        print(f"{finding.level:<5}  {finding.where}  [{finding.check}] {finding.message}")
    for note in notes:
        print(f"NOTE   {note}")
    under = sum(1 for s in skills if s.contract)
    print(f"skills={len(skills)} under_contract={under} outside_contract={len(skills) - under} "
          f"errors={len(errors)} warnings={len(warnings)}")
    return 1 if errors else 0


def print_list(inventory: dict) -> None:
    """The channel inventory: every skill, where it lies, how it reaches an editor."""
    print("| Skill | Source | Kind | Contract | Area |")
    print("|---|---|---|---|---|")
    for skill in sorted(inventory["every"], key=lambda s: (s.source.path, s.name)):
        note = ""
        if skill.name in inventory["exceptions"]:
            note = f" (placement exception: {inventory['exceptions'][skill.name]})"
        print(f"| `{skill.name}`{note} | `{skill.source.path}` | {skill.source.kind} | "
              f"{skill.contract or '—'} | {skill.metadata.get('area') or '—'} |")
    for name, editor in sorted(inventory["tracked_in_editors"].items()):
        print(f"| `{name}` | `{editor}` | tracked in an editor directory — a channel no source owns | — | — |")
    for name, plugin in sorted(inventory["plugin_names"].items()):
        print(f"| `{name}` | `{plugin}` | plugin | — | — |")


def print_pending(root: Path, skills: list[Skill], config_path: str | None) -> int:
    """Every bank's proposals and open cases in the review format, then the counts — the weekly review's input."""
    labels = lesson_bank.load_labels(config_path, root)
    under = [s for s in skills if s.contract]
    cases = lessons = unreadable = 0
    shown = False
    for skill in under:
        text = WorkTree(root).read(bank_rel(skill))
        try:
            if text is not None:
                doc = lesson_bank.parse(text)
            elif skill.source.kind == "foundation":
                doc = lesson_bank.empty(skill.name)
            else:
                raise lesson_bank.BankError("missing")
        except lesson_bank.BankError:
            unreadable += 1
            continue
        waiting = lesson_bank.pending(doc)
        cases += len(waiting["cases"])
        lessons += len(waiting["lessons"])
        text = lesson_bank.render_pending(doc, labels)
        if text:
            print(f"<!-- {skill.rel} -->")
            print(text)
            shown = True
    if not shown:
        print(labels["nothing_pending"])
    print(f"skills_under_contract={len(under)} open_cases={cases} proposed_lessons={lessons} "
          f"unreadable_banks={unreadable}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("paths", nargs="*", help="skill folders to judge (default: every skill)")
    parser.add_argument("--root", help="the repository root (default: the git work tree of the current directory)")
    parser.add_argument("--config", help="this repository's configuration (default: tools/skills/config.yaml "
                                         "under the root, when it exists)")
    parser.add_argument("--schema", help="the task contract the departments are read from")
    parser.add_argument("--staged", action="store_true", help="judge the skills this commit stages, as staged")
    parser.add_argument("--require-contract", action="store_true", help="every judged skill must declare the contract")
    parser.add_argument("--list", action="store_true", help="print the channel inventory instead of findings")
    parser.add_argument("--pending", action="store_true",
                        help="print what the banks of the skills under the contract hold for a person")
    args = parser.parse_args(argv)
    if args.staged and args.paths:
        parser.error("--staged takes no paths: it judges what the commit stages")
    if args.staged and args.pending:
        parser.error("--pending reads the working tree, not the index")
    try:
        if args.root:
            root = Path(args.root).resolve()
        else:
            # The repository of the first skill named, else of the current directory — a skill is
            # judged in its own repository wherever the command is run from.
            start = Path.cwd()
            if args.paths:
                named = Path(args.paths[0]).resolve()
                start = named if named.is_dir() else named.parent
            code, out = git(start, "rev-parse", "--show-toplevel")
            if code != 0 or not out.strip():
                raise Unusable("not inside a git work tree — pass --root")
            root = Path(out.strip()).resolve()
        args.config = args.config or default_config(root)
        config = load_config(args.config)
        skills, loose, notes, inventory = run(root, config, staged=args.staged, paths=args.paths,
                                              require_contract=args.require_contract, schema_path=args.schema,
                                              read_all=args.list)
    except Unusable as exc:
        print(f"validate.py: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 — a fault of the validator is never reported as a fault of a skill
        print(f"validate.py: could not judge — {exc.__class__.__name__}: {exc}", file=sys.stderr)
        return 2
    if args.list:
        print_list(inventory)
        return 0
    if args.pending:
        try:
            return print_pending(root, skills, args.config)
        except lesson_bank.BankError as exc:
            print(f"validate.py: {exc}", file=sys.stderr)
            return 2
    return print_findings(skills, loose, notes, quiet_when_empty=args.staged)


if __name__ == "__main__":
    sys.exit(main())
