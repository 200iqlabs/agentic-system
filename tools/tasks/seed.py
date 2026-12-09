#!/usr/bin/env python3
"""
Seed tasks — tasks a release brings, created in the registry of the repository it lands in.

A seed task is a TEMPLATE: a Markdown file with a task's header minus everything only the
registry can know (`id`, `created`, `status`, `start`, `due`, `source`) and the task's text.
The foundation ships the templates of the company's first tasks in
`tools/tasks/seed/company/`; a department keeps its own in `seed-tasks/` in its folder; any
other caller (a department's box script) points the tool at a folder of its own with
`--templates` and the entity that receives the tasks with `--home`. This tool turns a
template into a task: an `id` the repository hands out at the moment of creation,
`created` today, `status: todo`, the dates counted from today, and a `source: "seed:<template
path>"` mark by which it recognises, next time, that the template has been used.

Usage:
    tools/py <path-to>/seed.py plan  [--root ROOT] [--schema SCHEMA] [--home HOME]
                                     [--templates FOLDER] [--today YYYY-MM-DD] [--no-fetch]
    tools/py <path-to>/seed.py apply [same options]
    tools/py <path-to>/seed.py check [--root ROOT] [--schema SCHEMA] [--home HOME] [--templates FOLDER]

    plan      what would be created — number, path, dates, owner, title — writing nothing
              (it only refreshes the remote-tracking branch, see "Numbers" below).
    apply     creates those tasks, then recomputes the registry index and the boards the way the
              registry does (regen.py). Runs no git beyond the fetch: committing and pushing is
              the caller's.
    check     writes nothing, fetches nothing. Exit 0 — no template waits; 1 — templates wait
              (the probe of an onboarding block); 2 — an error (an invalid template, an unknown
              --home, a contract that cannot be read).

    --root       Repository root. Default: as regen.py (git toplevel, else the working directory).
    --schema     Task contract. Default: as regen.py (the schema.yaml beside this script).
    --home       Where the tasks go (and, without --templates, where the templates are):
                   all (default)  the company (tools/tasks/seed/company/) and every department
                                  that has a `seed-tasks/` folder;
                   company        the company entity, templates from tools/tasks/seed/company/;
                   <entity>       a folder path (from the root or absolute) or the unique folder
                                  name of an entity. Without --templates it must be a department,
                                  with templates from its `seed-tasks/`.
    --templates  A folder of templates inside the repository, used INSTEAD of the default
                 folders. Needs a single entity in --home (the entity may be any department,
                 project, collection entity or `company`). The `source` mark carries the path of
                 this folder, so the same folder is the same template set run after run.
    --today      The day the tasks are created on (default: today). For tests and repeatable runs.
    --no-fetch   Do not contact the remote; numbers use the last fetch, if any.
    --force-vendor  Run in the vendor's repository too (tests only) — see "The vendor's repository".

The vendor's repository. The repository the foundation is built in carries the marker
`tools/template-update/source-repository.md` (`SOURCE_MARKER` of tools/template-update/update.py;
the build of a client's repository leaves it out). There `plan`, `apply` and `check` create nothing
and say so in one line, exit 0: the templates are for clients' repositories, and the company's and
a box's templates would otherwise become client tasks in the vendor's registry at the onboarding of
its next person.

The template (a file `<slug>.md`; the slug is the task's file name):

    ---
    title: "Set up the nightly run"        # required
    owner: person                          # required: `person` (the station's person) or a value of the contract's `owners`
    priority: high                         # optional, a value of the contract's `priorities`; default normal
    start_in_days: 0                       # optional, whole days from creation; no start_in_days and no due_in_days = the pool
    due_in_days: 14                        # optional, whole days from creation; not before start_in_days
    group: onboarding                      # optional, written under the contract's `group_field`
    ---

    ## Why
    ...                                    # the task's text, copied as it stands

A field outside this list (and any field the tool sets itself) is an error naming the file.
Files in a template folder that start with `_` and `README.md` are not templates.

Numbers. The `id` comes from `regen.py`'s allocation, in the contract's `id_scheme`, over every
identifier the repository holds — archives included — and, when the repository has an origin,
after a fresh fetch of its main branch, those on that branch's tip as well (the reading `reserve.py
next` does; the remote and the branch are its settings). `sequential`: the highest number plus
one, so several tasks of one run get consecutive numbers. `entity-random`: `<prefix>-NNNN` drawn
under the prefix of the entity that receives the task (the company's from its `company.yaml`, a
department's from its `box.yaml`, a project's or a collection entity's from its department's);
an entity with no prefix refuses its templates with what to fill in; the draw is seeded by the
template's mark and the day, so `plan` names the number `apply` then gives. Tasks are made in the order
of `start_in_days`, then `due_in_days` (a missing one last), then the template's file name — so
the pool comes last. Nothing is pushed: until the caller pushes, another station may hand out the
same numbers; the caller commits and pushes the created files at once, or gives them to
`reserve.py claim`, which renumbers on a collision (a drawn number is drawn again).

Idempotency. A template whose mark `source: "seed:<its path>"` is already on a task in the
entity's `tasks/` or `tasks/_archive/` is skipped, so a second `apply` creates nothing and a
closed or archived task is not made again. A task that was deleted or moved to another entity
is made again — close a task to dismiss it. A file already standing under the task's name with
another source refuses that one template (the rest go on).

Output: one block per task — `WOULD-CREATE <path> <id>` (plan) or `CREATED <path> <id>` (apply)
— `SKIP <template>: …` for a template already used, `ERROR <template>: …` on stderr for
a template or a task that is refused, and a closing summary line. Exit 0, or 2 when anything was
refused or invalid (the rest is still done).
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import regen  # noqa: E402 — the task contract, the entity layout and id allocation
import id_alloc  # noqa: E402 — the refusal when an entity has no prefix (entity-random)
import station_identity  # noqa: E402 — the station's person, for `owner: person`
import task_header  # noqa: E402 — reading a header and judging it, as the generator does

# Where the templates are, by default. The company's lie in the foundation, so they travel with
# a release; a department's lie in its own folder.
COMPANY_TEMPLATES = "tools/tasks/seed/company"      # relative to the repository root
# The marker of the vendor's repository — the one tools/template-update/update.py reads (SOURCE_MARKER).
VENDOR_MARKER = Path("tools") / "template-update" / "source-repository.md"
DEPARTMENT_TEMPLATES = "seed-tasks"                 # relative to a department's folder
COMPANY = "company"
PERSON = "person"
SOURCE_PREFIX = "seed:"

# The template's header: what a template may say, and what only the registry knows.
ALLOWED_FIELDS = ("title", "owner", "priority", "start_in_days", "due_in_days", "group")
TOOL_SET_FIELDS = ("id", "created", "status", "start", "due", "source")

# The line's end is `\r?$`: under MULTILINE `$` stops only before `\n`, so a header kept with Windows
# endings (a checkout under `core.autocrlf=true`; `split_header` keeps endings as written) left the
# `\r` between the value and the end of the line, the mark was never found, and a task already made
# was refused as a clash (or made a second time under another file name).
SOURCE_LINE_RE = re.compile(r"^source:[ \t]*[\"']?(seed:[^\"'\r\n]*?)[\"']?[ \t]*\r?$", re.MULTILINE)


class SeedError(Exception):
    """The run cannot go on — a bad --home or --templates; exit 2 with this message."""


class TemplateError(Exception):
    """One template is unusable; the message names its file."""


@dataclass
class Source:
    """One pair: a folder of templates and the entity whose `tasks/` receives them."""

    label: str
    templates: Path
    entity: Path


@dataclass
class Template:
    path: Path
    source: Source
    title: str
    owner: str
    priority: str | None
    start_in_days: int | None
    due_in_days: int | None
    group: str | None
    body: str

    @property
    def marker(self) -> str:
        return SOURCE_PREFIX + display(self.path)

    @property
    def slug(self) -> str:
        return self.path.stem

    @property
    def tasks_dir(self) -> Path:
        return self.source.entity / regen.SCHEMA["entity_dir_name"]

    @property
    def target(self) -> Path:
        return self.tasks_dir / f"{self.slug}.md"

    def order_key(self) -> tuple:
        """The order tasks are made — and numbered — in: by `start_in_days`, then by `due_in_days`,
        then by the template's file name. A missing value sorts after every given one, so a template
        with no start comes after all that have one and a template with no dates (the pool) comes
        last; ties are settled by the name, never by what the file system happens to list first."""
        start, due = self.start_in_days, self.due_in_days
        return (start is None, start or 0, due is None, due or 0, self.path.name)


@dataclass
class Item:
    """A task that will be (or was) created."""

    template: Template
    task_id: str
    owner: str
    start: date | None
    due: date | None
    text: str

    @property
    def path(self) -> Path:
        return self.template.target


@dataclass
class Discovery:
    pending: list[Template] = field(default_factory=list)
    made: list[tuple[Template, Path]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def display(path: Path) -> str:
    try:
        return path.resolve().relative_to(regen.REPO_ROOT).as_posix()
    except ValueError:
        return path.resolve().as_posix()


# --- where the templates and the tasks are -----------------------------------------------------


def resolve_entity(value: str) -> Path:
    """The entity a --home value names: `company`, a folder path, or a unique folder name."""
    layout = regen.LAYOUT
    if value == COMPANY:
        company = layout.company_entity()
        if company is None:
            raise SeedError("`--home company`: the task contract names no company entity "
                            "(`company:`), or its folder does not exist")
        return company
    entities = {e.resolve(): e for e in layout.folder_entities()}
    given = Path(value)
    for candidate in ([given] if given.is_absolute() else [regen.REPO_ROOT / given, Path.cwd() / given]):
        if candidate.resolve() in entities:
            return entities[candidate.resolve()]
    named = layout.entity_names().get(value.casefold(), [])
    if len(named) == 1:
        return named[0]
    raise SeedError(f"`--home {value}` is not an entity of this repository — expected `company`, "
                    "the path or the folder name of a department, project or collection entity")


def resolve_sources(home: str, templates: str | None) -> tuple[list[Source], list[str]]:
    """The (templates folder, entity) pairs a run works on, and the problems met on the way."""
    layout = regen.LAYOUT
    problems: list[str] = []
    if templates is not None:
        if home == "all":
            raise SeedError("`--templates` needs `--home <entity>` — the entity that receives "
                            "the tasks (`company` for the company)")
        folder = Path(templates)
        folder = folder if folder.is_absolute() else regen.REPO_ROOT / folder
        if not folder.is_dir():
            raise SeedError(f"`--templates {templates}`: no such folder")
        try:
            folder.resolve().relative_to(regen.REPO_ROOT)
        except ValueError:
            raise SeedError(f"`--templates {templates}` lies outside the repository — the `source` "
                            "mark of a task is the template's path from the root") from None
        entity = resolve_entity(home)
        return [Source(entity.name, folder.resolve(), entity)], problems

    company_folder = regen.REPO_ROOT / COMPANY_TEMPLATES
    if home == "all":
        sources: list[Source] = []
        if company_folder.is_dir():
            company = layout.company_entity()
            if company is None:
                problems.append(f"{COMPANY_TEMPLATES}: the task contract names no company entity "
                                "(`company:`), or its folder does not exist — the company's seed "
                                "tasks have nowhere to go")
            else:
                sources.append(Source(COMPANY, company_folder, company))
        for dept in layout.departments:
            folder = dept.path / DEPARTMENT_TEMPLATES
            if folder.is_dir():
                sources.append(Source(dept.name, folder, dept.path))
        return sources, problems
    entity = resolve_entity(home)
    if home == COMPANY:
        return [Source(COMPANY, company_folder, entity)], problems
    if entity.resolve() not in {d.path.resolve() for d in layout.departments}:
        raise SeedError(f"`--home {home}` is not a department — only the company and the departments "
                        f"have default templates; give the folder with `--templates`")
    return [Source(entity.name, entity / DEPARTMENT_TEMPLATES, entity)], problems


# --- reading a template ------------------------------------------------------------------------


def whole_days(value) -> bool:
    return type(value) is int and value >= 0


def load_template(path: Path, source: Source) -> Template:
    where = display(path)
    text, why = task_header.read_text(path)
    if text is None:
        raise TemplateError(f"{where}: {why}")
    data = task_header.read(text)
    if isinstance(data, str):
        raise TemplateError(f"{where}: {data}")
    for key in data:
        if key in TOOL_SET_FIELDS:
            raise TemplateError(f"{where}: field `{key}` is set by the tool when the task is made — "
                                "dates are written as `start_in_days` / `due_in_days`")
        if key not in ALLOWED_FIELDS:
            raise TemplateError(f"{where}: field `{key}` is not allowed in a seed task template — "
                                f"allowed: {', '.join(ALLOWED_FIELDS)}")
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        raise TemplateError(f"{where}: required field `title` is missing")
    owner = data.get("owner")
    if not isinstance(owner, str) or not owner.strip():
        raise TemplateError(f"{where}: required field `owner` is missing")
    if owner != PERSON and owner not in regen.OWNERS:
        raise TemplateError(f"{where}: `owner: {owner}` is neither `{PERSON}` nor one of the "
                            f"contract's owners {list(regen.OWNERS)}")
    priority = data.get("priority")
    if priority is not None and priority not in regen.PRIORITIES:
        raise TemplateError(f"{where}: `priority: {priority}` is not one of {list(regen.PRIORITIES)}")
    for key in ("start_in_days", "due_in_days"):
        if key in data and not whole_days(data[key]):
            raise TemplateError(f"{where}: `{key}: {data[key]}` is not a whole number of days (0 or more)")
    start_in, due_in = data.get("start_in_days"), data.get("due_in_days")
    if start_in is not None and due_in is not None and start_in > due_in:
        raise TemplateError(f"{where}: `due_in_days: {due_in}` is before `start_in_days: {start_in}` — "
                            "the window would close before it opens")
    group = data.get("group")
    if group is not None and (not isinstance(group, str) or not group.strip()):
        raise TemplateError(f"{where}: `group` must be a non-empty text")
    parts = task_header.split_header(text)
    body = (parts[1] if parts else "").replace("\r\n", "\n").lstrip("\n")
    return Template(path, source, title.strip(), owner.strip(), priority, start_in, due_in,
                    group.strip() if group else None, body)


def template_files(folder: Path) -> list[Path]:
    return sorted(f for f in folder.glob("*.md")
                  if f.is_file() and task_header.is_task_file(f.name))


# --- what is already made ----------------------------------------------------------------------


def task_with_source(tasks_dir: Path, marker: str) -> Path | None:
    """A task in `tasks_dir` or its archive carrying `source: "<marker>"` — read off the header's
    line, so a header that does not parse still counts."""
    for folder in (tasks_dir, tasks_dir / regen.ARCHIVE_DIR):
        for f in sorted(folder.glob("*.md")):
            if not task_header.is_task_file(f.name):
                continue
            text, _ = task_header.read_text(f)
            parts = task_header.split_header(text) if text is not None else None
            found = SOURCE_LINE_RE.search(parts[0]) if parts else None
            if found and found.group(1) == marker:
                return f
    return None


def discover(sources: list[Source]) -> Discovery:
    result = Discovery()
    for source in sources:
        if not source.templates.is_dir():
            continue
        for path in template_files(source.templates):
            try:
                template = load_template(path, source)
            except TemplateError as exc:
                result.problems.append(str(exc))
                continue
            existing = task_with_source(template.tasks_dir, template.marker)
            if existing is not None:
                result.made.append((template, existing))
                continue
            clash = next((p for p in (template.target,
                                      template.tasks_dir / regen.ARCHIVE_DIR / template.target.name)
                          if p.exists()), None)
            if clash is not None:
                result.problems.append(f"{display(path)}: refused — {display(clash)} already exists "
                                       "and was not made from this template")
                continue
            result.pending.append(template)
    return result


# --- numbers, owner, the text of a task --------------------------------------------------------


def taken_ids(do_fetch: bool) -> tuple[dict, str]:
    """Every identifier spoken for — the working tree's, archives included, plus those on the tip of
    the origin's main branch after a fetch — and one line saying where they came from (regen.py)."""
    return regen.taken_ids(do_fetch, SCHEMA_PATH)


def station_person() -> tuple[str | None, str]:
    """(the station's person, "") or (None, why there is none)."""
    try:
        owner, origin = station_identity.resolve_owner(None, regen.SCHEMA, regen.REPO_ROOT)
    except station_identity.StationError as exc:
        return None, str(exc)
    if owner is None or origin != station_identity.SOURCE_STATION:
        return None, ("this station names no person — put `person: <id>` in CLAUDE.local.md "
                      f"(or set {station_identity.PERSON_ENV}) and run again")
    return owner, ""


def quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render(template: Template, task_id: str, owner: str, today: date,
           start: date | None, due: date | None) -> str:
    lines = ["---", f"id: {task_id}", f"title: {quote(template.title)}", f"owner: {owner}",
             "status: todo", f"priority: {template.priority or 'normal'}", f"created: {today.isoformat()}"]
    if start is not None:
        lines.append(f"start: {start.isoformat()}")
    if due is not None:
        lines.append(f"due: {due.isoformat()}")
    if template.group:
        lines.append(f"{regen.GROUP_FIELD}: {quote(template.group)}")
    lines.append(f"source: {quote(template.marker)}")
    lines += ["---", ""]
    body = template.body.rstrip("\n")
    return "\n".join(lines) + ("\n" + body + "\n" if body else "")


def build_items(found: Discovery, today: date, do_fetch: bool) -> tuple[list[Item], list[str], str]:
    """The tasks to create, the problems that keep some templates out, the line about numbers."""
    problems = list(found.problems)
    ids, numbers_note = taken_ids(do_fetch)
    person: tuple[str | None, str] | None = None
    items: list[Item] = []
    for template in sorted(found.pending, key=Template.order_key):
        owner = template.owner
        if owner == PERSON:
            person = person or station_person()
            if person[0] is None:
                problems.append(f"{display(template.path)}: refused — owner `{PERSON}`: {person[1]}")
                continue
            owner = person[0]
        start = None if template.start_in_days is None else today + timedelta(days=template.start_in_days)
        due = None if template.due_in_days is None else today + timedelta(days=template.due_in_days)
        try:
            # Under entity-random the draw is seeded by the template and the day, so `plan` names the
            # number `apply` then gives (and two stations seeding one day write the same file).
            task_id = regen.next_id(ids, template.source.entity,
                                    random.Random(f"{template.marker}|{today.isoformat()}"))
        except id_alloc.IdError as exc:
            problems.append(f"{display(template.path)}: refused — no identifier: {exc}")
            continue
        text = render(template, task_id, owner, today, start, due)
        header = task_header.read(text)
        faults = ([header] if isinstance(header, str)
                  else [m for _, m in task_header.problems(header, regen.SCHEMA, display(template.target))])
        if faults:
            problems.append(f"{display(template.path)}: refused — the task would not be valid: "
                            + "; ".join(faults))
            continue
        ids[task_id] = [template.target]
        items.append(Item(template, task_id, owner, start, due, text))
    return items, problems, numbers_note


# --- commands ----------------------------------------------------------------------------------


def describe(item: Item) -> str:
    dates = []
    if item.start:
        dates.append(f"start {item.start.isoformat()}")
    if item.due:
        dates.append(f"due {item.due.isoformat()}")
    when = ", ".join(dates) if dates else "no dates (the pool)"
    return (f"    {quote(item.template.title)} · owner {item.owner} · "
            f"priority {item.template.priority or 'normal'} · {when}")


def report_problems(problems: list[str]) -> None:
    for message in problems:
        print(f"ERROR {message}", file=sys.stderr)


def report_made(found: Discovery) -> None:
    for template, existing in found.made:
        print(f"SKIP {display(template.path)}: task already made — {display(existing)}")


def command_check(sources: list[Source], extra_problems: list[str]) -> int:
    found = discover(sources)
    problems = extra_problems + found.problems
    report_problems(problems)
    waiting: dict[str, int] = {}
    for template in found.pending:
        waiting[template.source.label] = waiting.get(template.source.label, 0) + 1
    total = sum(waiting.values())
    if total:
        print(f"WAITING {total} seed task(s): "
              + ", ".join(f"{label} {count}" for label, count in waiting.items()))
    else:
        print("NONE no seed task waits")
    if problems:
        return 2
    return 1 if total else 0


def command_plan(sources: list[Source], extra_problems: list[str], today: date, do_fetch: bool,
                 apply: bool) -> int:
    found = discover(sources)
    items, problems, numbers_note = build_items(found, today, do_fetch)
    problems = extra_problems + problems
    report_made(found)
    if not apply:
        for item in items:
            print(f"WOULD-CREATE {display(item.path)} {item.task_id}")
            print(describe(item))
        if items:
            print(numbers_note)
        report_problems(problems)
        print(f"plan: {len(items)} to create, {len(found.made)} already made, {len(problems)} refused")
        return 2 if problems else 0

    created: list[Item] = []
    for item in items:
        try:
            item.path.parent.mkdir(parents=True, exist_ok=True)
            with open(item.path, "x", encoding="utf-8", newline="") as handle:
                handle.write(item.text)
        except FileExistsError:
            problems.append(f"{display(item.template.path)}: refused — {display(item.path)} appeared "
                            "while the run was under way")
            continue
        except OSError as exc:
            problems.append(f"{display(item.template.path)}: refused — cannot write "
                            f"{display(item.path)} ({exc.strerror or exc})")
            continue
        created.append(item)
        print(f"CREATED {display(item.path)} {item.task_id}")
        print(describe(item))
    if created:
        print(numbers_note)
        regenerate_registry()
    report_problems(problems)
    print(f"apply: {len(created)} created, {len(found.made)} already made, {len(problems)} refused")
    return 2 if problems else 0


def regenerate_registry() -> None:
    """The index and the boards, recomputed as the registry does. The contract is bound again
    first: a `tasks/` directory that did not exist when the run began is not in its cache."""
    regen.errors.clear()
    regen.configure(regen.REPO_ROOT, SCHEMA_PATH)
    regen.check_id_uniqueness(regen.scan_ids())
    changed = regen.regenerate(regen.collect_tasks())
    for path in changed:
        print(f"REGENERATED {path}")


SCHEMA_PATH: Path


def main(argv: list[str] | None = None) -> int:
    global SCHEMA_PATH
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=None, help="repository root (default: git toplevel, else cwd)")
    common.add_argument("--schema", default=None, help="the task contract (default: next to regen.py)")
    common.add_argument("--home", default="all",
                        help="all (default), company, or an entity: where the tasks go")
    common.add_argument("--templates", default=None,
                        help="a folder of templates inside the repository, instead of the default ones")
    runs = argparse.ArgumentParser(add_help=False)
    runs.add_argument("--today", type=date.fromisoformat, default=None,
                      help="the day the tasks are created on, YYYY-MM-DD (default: today)")
    runs.add_argument("--no-fetch", action="store_true",
                      help="do not contact the remote for the numbers")
    common.add_argument("--force-vendor", action="store_true",
                        help="run in the vendor's repository as well (tests only)")
    parser = argparse.ArgumentParser(description="Create the seed tasks of a release in the registry.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", parents=[common, runs], help="what would be created, writing nothing")
    sub.add_parser("apply", parents=[common, runs], help="create the tasks, recompute the registry")
    sub.add_parser("check", parents=[common], help="exit 0 nothing waits, 1 templates wait, 2 error")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else regen.default_root()
    if (root / VENDOR_MARKER).is_file() and not args.force_vendor:
        print(f"NONE this is the vendor's repository ({VENDOR_MARKER.as_posix()}) — seed tasks are "
              "for clients' repositories; nothing is created here")
        return 0

    regen.errors.clear()
    try:
        regen.configure(args.root, args.schema)
    except (SystemExit, OSError, KeyError, TypeError, yaml.YAMLError) as exc:
        print(f"ERROR cannot load the task contract — {exc}", file=sys.stderr)
        return 2
    SCHEMA_PATH = Path(args.schema or regen.DEFAULT_SCHEMA).resolve()

    try:
        sources, problems = resolve_sources(args.home, args.templates)
    except SeedError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2
    if args.command == "check":
        return command_check(sources, problems)
    try:
        return command_plan(sources, problems, args.today or date.today(), not args.no_fetch,
                            apply=args.command == "apply")
    except (task_header.ContractError, regen.ContractExit) as exc:
        # A field validator that will not load or failed. build_items judges every task before
        # any is written, so a broken validator stops the run there; one that fails only while
        # the registry is regenerated after the write leaves the created tasks unindexed.
        print(f"ERROR the task contract cannot be used — {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
