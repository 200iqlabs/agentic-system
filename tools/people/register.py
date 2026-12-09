#!/usr/bin/env python3
"""Write to the people registry: add a person, or set a person's departments and meeting tools, or add a
git identity or a channel to a person.

    tools/py tools/people/register.py add --id ID --role "ROLE" [--name NAME] [--git EMAIL ...]
        [--channel CHANNEL=ADDRESS ...] [--departments A,B] [--meeting-tools x,y] [--write]
    tools/py tools/people/register.py set ID [--departments A,B | --departments ""]
        [--meeting-tools x,y | --meeting-tools ""] [--add-git EMAIL ...] [--add-channel CHANNEL=ADDRESS ...]
        [--write]

Without `--write` nothing is written: the command prints the unified diff it would apply — the
plan — and stops. The registry holds a person's own data, so the person sees the plan before
anything lands; onboarding (the step of the person) runs the command twice.

**The edit is textual and stays inside one entry.** The file is not re-dumped from YAML:
comments, blank lines, quoting and the order of everything else stay byte for byte. `add`
appends one entry after the last one, in the entries' style — fields in the order the registry
writes them, git identities and channels as block lists, departments and meeting tools as flow
lists (`[SALES, SUPPORT]`) — and writes `unsettled` for every required field the command
was not given (git identities, channels, preferences), never a guess. `set` rewrites the value
of `departments` or `meeting_tools` in place, or inserts the field where the registry keeps it:
under the role, the departments before the meeting tools. `""` writes `[]`, "in none". `--add-git`
and `--add-channel` append one item to the end of `git_identities` or `channels` in the list's own
indentation — or turn `unsettled` into a block list of it; what the person already has is no change,
an address of another person and a channel already there with another address are refused.

**The header's `Last updated` line follows every write.** When the edit changes the registry, the
date on that line — `# Last updated: YYYY-MM-DD` in the leading comment block — becomes today's, in
the plan and in the write; the line keeps its form, and nothing else in any comment changes. A
registry without such a line gets none.

**Nothing is written before the reader accepts the result.** The whole new text is built in
memory, parsed and loaded through `people_registry.py` — the one place the registry's rules
live, so none is repeated here — and every other entry has to read back unchanged. Only then is
the file written: to a temporary file beside it, then renamed over it, and only when the file
on disk is still the one the plan was made from. Department names go through the entity layout
module of the template with the task contract, the same way `check.py` reads them; a name no
department carries is refused. Meeting tool ids are checked for shape only — which tools exist
is a table in the skill that fetches transcripts, not data a script can read.

Exit codes: 0 — the plan was printed, or the change was written, or there was nothing to change;
1 — refused, with the reason; 2 — the registry or the task contract cannot be read.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check  # noqa: E402  — department names are read the way check.py reads them
import people_registry as reg  # noqa: E402

# The order fields take in an entry, as the registry writes them: the lists the person gives at
# onboarding sit under the role, the departure comes last. `set` inserts a missing field after the
# last field present that comes before it here.
FIELD_ORDER = (reg.KEY_ID, reg.KEY_NAME, reg.KEY_ROLE, reg.KEY_DEPARTMENTS, reg.KEY_MEETING_TOOLS,
               reg.KEY_GIT, reg.KEY_CHANNELS, reg.KEY_PREFERENCES, reg.KEY_LEFT)
SETTABLE = {reg.KEY_DEPARTMENTS: "departments", reg.KEY_MEETING_TOOLS: "meeting_tools"}

CHECK_COMMAND = "tools/py tools/people/check.py"
TEAM_COMMAND = "tools/py tools/people/regen_team.py"

# The date of the header's freshness line (core rules, rule 2 of the context files: an older file carries
# `Last updated`); only the date is replaced, so the line keeps whatever form the registry gives it.
LAST_UPDATED = re.compile(r"^(#[ \t]*Last updated:[ \t]*)(\d{4}-\d{2}-\d{2})", re.MULTILINE)


def today() -> date:
    """The day a write is dated with — a function, so a test can name the day."""
    return date.today()


class Refusal(RuntimeError):
    """The command will not do what was asked; the message says why. Exit 1."""


class Unreadable(RuntimeError):
    """The registry or the task contract cannot be read. Exit 2."""


# --- reading the inputs -----------------------------------------------------------------------


def _names(raw: str | None, option: str) -> tuple[str, ...] | None:
    """A comma-separated option as a tuple; None when not given, () for `""`."""
    if raw is None:
        return None
    if not raw.strip():
        return ()
    items = tuple(part.strip() for part in raw.split(","))
    if any(not item for item in items):
        raise Refusal(f"{option} {raw!r}: an empty name — separate the names with single commas")
    return items


def _channel(raw: str) -> tuple[str, str | None]:
    name, sep, address = raw.partition("=")
    name, address = name.strip(), address.strip()
    if not name:
        raise Refusal(f"--channel {raw!r}: a channel needs a name, as CHANNEL=ADDRESS or CHANNEL")
    if sep and not address:
        raise Refusal(f"--channel {raw!r}: the address is empty — write `{name}` alone for a channel "
                      "without an address")
    return name, (address if sep else None)


def _check_departments(names: tuple[str, ...] | None, schema: Path, repo: Path) -> None:
    if not names:
        return
    known = check.known_departments(schema, repo)
    unknown = [n for n in names if n not in known]
    if unknown:
        listed = ", ".join(known) or "none — no task contract, or no department in its layout"
        raise Refusal(f"no department `{'`, `'.join(unknown)}` — the departments are {listed}; "
                      "a department is named by its folder name")


def _check_tools(tools: tuple[str, ...] | None) -> None:
    for tool in tools or ():
        if not reg.ID_PATTERN.match(tool):
            raise Refusal(f"--meeting-tools: `{tool}` is not a tool id — lowercase kebab-case, "
                          "like `wispr-flow`")


# --- rendering values the way the registry writes them -----------------------------------------


def _scalar(value: str, flow: bool = False) -> str:
    """A plain scalar when YAML reads it back as the same text, a double-quoted one otherwise.

    `"4815162342"` stays quoted, as in the registry: plain, it would read as a number.
    """
    if value and value == value.strip() and "\n" not in value and "\r" not in value:
        probe = f"k: [{value}]" if flow else f"k: {value}"
        try:
            loaded = yaml.safe_load(probe)
        except yaml.YAMLError:
            loaded = None
        if loaded == ({"k": [value]} if flow else {"k": value}):
            return value
    return json.dumps(value, ensure_ascii=False)


def _flow(items: tuple[str, ...]) -> str:
    return "[" + ", ".join(_scalar(item, flow=True) for item in items) + "]"


# --- finding the place in the text --------------------------------------------------------------


def _people_node(text: str, where: str) -> tuple[yaml.Node, yaml.Node]:
    """The `people` key node and its value node, with their positions in the text."""
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as exc:
        raise Unreadable(f"{where}: not valid YAML — {exc}") from exc
    if isinstance(root, yaml.MappingNode):
        for key, value in root.value:
            if isinstance(key, yaml.ScalarNode) and key.value == reg.KEY_PEOPLE:
                return key, value
    raise Unreadable(f"{where}: expected a top-level `{reg.KEY_PEOPLE}:` list")


def _entries(value: yaml.Node) -> list[yaml.MappingNode]:
    if isinstance(value, yaml.ScalarNode):  # `people:` with no entries yet
        return []
    return list(value.value)


def _field(entry: yaml.MappingNode, name: str) -> tuple[yaml.Node, yaml.Node] | None:
    for key, value in entry.value:
        if key.value == name:
            return key, value
    return None


def _end(text: str, node: yaml.Node) -> int:
    """Where the node's own text ends — trailing line breaks and blank lines not included."""
    if isinstance(node, yaml.SequenceNode) and not node.flow_style and node.value:
        return _end(text, node.value[-1])
    if isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
        return _end(text, node.value[-1][1])
    index = node.end_mark.index
    while index > node.start_mark.index and text[index - 1] in " \t\r\n":
        index -= 1
    return index


def _line_end(text: str, index: int) -> int:
    """The position of the line break that ends the line holding `index`."""
    end = text.find("\n", index)
    if end == -1:
        return len(text)
    return end - 1 if end > 0 and text[end - 1] == "\r" else end


def _insert_line(text: str, at: int, block: str, newline: str) -> str:
    """`block` as new lines after the line ending at `at`; the file keeps a final line break."""
    tail = text[at:]
    return text[:at] + newline + block + (tail if tail else newline)


# --- add ------------------------------------------------------------------------------------------


def _entry_block(lines: list[str], dash_col: int, key_col: int, newline: str) -> str:
    first = " " * dash_col + "-" + " " * max(key_col - dash_col - 1, 1) + lines[0]
    return newline.join([first] + [" " * key_col + line for line in lines[1:]])


def plan_add(text: str, registry: reg.Registry, args: argparse.Namespace) -> tuple[str, str, object]:
    """The new text with one entry appended, what was done in words, and what the result must hold."""
    person_id = args.id.strip()
    if not reg.ID_PATTERN.match(person_id) or person_id == reg.UNSET:
        raise Refusal(f"`{person_id}` is not an id — lowercase letters, digits, `_` and `-`, as in "
                      "the owners of the task contract")
    if registry.get(person_id) is not None:
        raise Refusal(f"`{person_id}` already has an entry in {reg.shown(registry.path)} — "
                      "change its departments or meeting tools with `set`, anything else by hand")
    contract = check.load_contract(args.schema)
    if contract is not None and contract[1] == person_id:
        raise Refusal(f"`{person_id}` is the shared owner of the task contract — not a person, so "
                      "it has no entry")
    role = args.role.strip()
    if not role:
        raise Refusal("--role: the function the person performs is needed (the role names a function, "
                      f"never a name; `{reg.UNSET}` when there is none)")
    name = None if args.name is None else args.name.strip()
    if name == "":
        raise Refusal("--name: empty — leave the option out when the name is not known")
    emails = [reg.normalise_email(e) for e in (args.git or [])]
    for email in emails:
        owner = registry.person_for_email(email)
        if owner is not None:
            raise Refusal(f"{email} already belongs to `{owner.id}` — one address belongs to one person")
    channels = [_channel(raw) for raw in (args.channel or [])]
    departments = _names(args.departments, "--departments")
    tools = _names(args.meeting_tools, "--meeting-tools")
    _check_tools(tools)
    _check_departments(departments, args.schema, args.repo)

    newline = "\r\n" if "\r\n" in text else "\n"
    lines = [f"{reg.KEY_ID}: {_scalar(person_id)}"]
    if name is not None:
        lines.append(f"{reg.KEY_NAME}: {_scalar(name)}")
    lines.append(f"{reg.KEY_ROLE}: {_scalar(role)}")
    if departments is not None:
        lines.append(f"{reg.KEY_DEPARTMENTS}: {_flow(departments)}")
    if tools is not None:
        lines.append(f"{reg.KEY_MEETING_TOOLS}: {_flow(tools)}")
    if emails:
        lines.append(f"{reg.KEY_GIT}:")
        lines += [f"  - {_scalar(email)}" for email in emails]
    else:
        lines.append(f"{reg.KEY_GIT}: {reg.UNSET}")
    if channels:
        lines.append(f"{reg.KEY_CHANNELS}:")
        for channel, address in channels:
            lines.append(f"  - {reg.KEY_CHANNEL}: {_scalar(channel)}")
            if address is not None:
                lines.append(f"    {reg.KEY_ADDRESS}: {_scalar(address)}")
    else:
        lines.append(f"{reg.KEY_CHANNELS}: {reg.UNSET}")
    lines.append(f"{reg.KEY_PREFERENCES}: {reg.UNSET}")

    def holds(candidate: reg.Registry) -> bool:
        return candidate.ids() == registry.ids() + (person_id,)

    key, value = _people_node(text, reg.shown(registry.path))
    entries = _entries(value)
    if not entries:
        if isinstance(value, yaml.SequenceNode):  # `people: []` — the brackets go, the comment stays
            text = text[:value.start_mark.index].rstrip(" \t") + text[value.end_mark.index:]
        block = _entry_block(lines, 2, 4, newline)
        return _insert_line(text, _line_end(text, key.end_mark.index), block, newline), \
            f"added `{person_id}`", holds
    if value.flow_style or entries[-1].flow_style:
        raise Refusal(f"the `{reg.KEY_PEOPLE}` list is written in flow style — add the entry by hand")
    last = entries[-1]
    key_col = last.start_mark.column
    line_start = text.rfind("\n", 0, last.start_mark.index) + 1
    lead = text[line_start:last.start_mark.index]
    dash_col = lead.index("-") if lead.strip() == "-" else max(key_col - 2, 0)
    # A blank line between entries when the registry keeps one (or has too few entries to tell).
    gaps = [text[_end(text, a):b.start_mark.index].split("\n")[1:-1] for a, b in zip(entries, entries[1:])]
    blank = not gaps or any(not line.strip() for gap in gaps for line in gap)
    block = (newline if blank else "") + _entry_block(lines, dash_col, key_col, newline)
    return _insert_line(text, _line_end(text, _end(text, last)), block, newline), f"added `{person_id}`", holds


# --- set ------------------------------------------------------------------------------------------


def _set_field(text: str, where: str, person_id: str, field: str, items: tuple[str, ...]) -> str:
    _, value = _people_node(text, where)
    entry = next((e for e in _entries(value) if (f := _field(e, reg.KEY_ID)) and f[1].value == person_id),
                 None)
    if entry is None:
        raise Unreadable(f"{where}: the entry of `{person_id}` was not found in the text")
    if entry.flow_style:
        raise Refusal(f"the entry of `{person_id}` is written in flow style — change it by hand")
    line = f"{field}: {_flow(items)}"
    present = _field(entry, field)
    if present is not None:
        key, old = present
        return text[:key.start_mark.index] + line + text[_end(text, old):]
    before = FIELD_ORDER[:FIELD_ORDER.index(field)]
    anchor = max((pair for pair in entry.value if pair[0].value in before),
                 key=lambda pair: pair[0].start_mark.index)
    newline = "\r\n" if "\r\n" in text else "\n"
    indent = " " * entry.start_mark.column
    return _insert_line(text, _line_end(text, _end(text, anchor[1])), indent + line, newline)


def _append_items(text: str, where: str, person_id: str, field: str, items: list[list[str]]) -> str:
    """`items` appended to the end of the block list `field` of the person's entry — each item its lines, the
    first one after the dash — in the list's own indentation; `unsettled` becomes a block list of them,
    in the entries' indentation. A list written in flow style is refused: rewriting it would touch what
    the person did not ask to change."""
    _, value = _people_node(text, where)
    entry = next((e for e in _entries(value) if (f := _field(e, reg.KEY_ID)) and f[1].value == person_id),
                 None)
    if entry is None:
        raise Unreadable(f"{where}: the entry of `{person_id}` was not found in the text")
    if entry.flow_style:
        raise Refusal(f"the entry of `{person_id}` is written in flow style — change it by hand")
    present = _field(entry, field)
    if present is None:
        raise Unreadable(f"{where}: the entry of `{person_id}` has no `{field}`")
    key, old = present
    newline = "\r\n" if "\r\n" in text else "\n"
    if isinstance(old, yaml.SequenceNode) and old.value and not old.flow_style:
        last = old.value[-1]
        key_col = last.start_mark.column
        line_start = text.rfind("\n", 0, last.start_mark.index) + 1
        lead = text[line_start:last.start_mark.index]
        dash_col = lead.index("-") if lead.strip() == "-" else max(key_col - 2, 0)
        block = newline.join(_entry_block(lines, dash_col, key_col, newline) for lines in items)
        return _insert_line(text, _line_end(text, _end(text, last)), block, newline)
    if isinstance(old, yaml.ScalarNode) and old.value.strip() == reg.UNSET:
        dash_col = entry.start_mark.column + 2
        block = newline.join(_entry_block(lines, dash_col, dash_col + 2, newline) for lines in items)
        return text[:key.start_mark.index] + f"{field}:" + newline + block + text[_end(text, old):]
    raise Refusal(f"`{field}` of `{person_id}` is written in flow style — add to it by hand")


def _additions(person: reg.Person, registry: reg.Registry, args: argparse.Namespace) -> tuple[list[str], list]:
    """(the git addresses, the channels) to append — what the person already has left out, which is no
    change; refused: an address that is not one, another person's address, a channel already there with
    another address."""
    emails: list[str] = []
    for raw in args.add_git or []:
        email = reg.normalise_email(raw)
        if "@" not in email:
            raise Refusal(f"--add-git {raw!r}: not an e-mail address")
        owner = registry.person_for_email(email)
        if owner is not None and owner.id != person.id:
            raise Refusal(f"{email} already belongs to `{owner.id}` — one address belongs to one person")
        if email not in person.emails and email not in emails:
            emails.append(email)
    channels: list[reg.Channel] = []
    for raw in args.add_channel or []:
        name, address = _channel(raw)
        have = person.channel(name) or next((c for c in channels if c.name == name), None)
        if have is None:
            channels.append(reg.Channel(name=name, address=address))
        elif have.address != address:
            raise Refusal(f"`{name}` is already a channel of `{person.id}`, with another address — a person "
                          "has one entry per channel; change its address by hand")
    return emails, channels


def plan_set(text: str, registry: reg.Registry, args: argparse.Namespace) -> tuple[str, str, object]:
    """The new text with the person's fields changed, what was done in words, and what the result must hold."""
    person = registry.get(args.id)
    if person is None:
        raise Refusal(f"`{args.id}` has no entry in {reg.shown(registry.path)} "
                      f"(known: {', '.join(registry.ids()) or 'none'}) — add the person first")
    wanted = {reg.KEY_DEPARTMENTS: _names(args.departments, "--departments"),
              reg.KEY_MEETING_TOOLS: _names(args.meeting_tools, "--meeting-tools")}
    wanted = {field: items for field, items in wanted.items() if items is not None}
    if not wanted and not args.add_git and not args.add_channel:
        raise Refusal("nothing to set — pass --departments, --meeting-tools, --add-git or --add-channel")
    _check_tools(wanted.get(reg.KEY_MEETING_TOOLS))
    _check_departments(wanted.get(reg.KEY_DEPARTMENTS), args.schema, args.repo)
    emails, channels = _additions(person, registry, args)

    where = reg.shown(registry.path)
    _, value = _people_node(text, where)
    entry = next(e for e in _entries(value) if (f := _field(e, reg.KEY_ID)) and f[1].value == args.id)
    changed = []
    for field, items in wanted.items():
        # The same list already written stays as written — its formatting included.
        if _field(entry, field) is not None and getattr(person, SETTABLE[field]) == items:
            continue
        text = _set_field(text, where, args.id, field, items)
        changed.append(f"{field}: {_flow(items)}")
    if emails:
        text = _append_items(text, where, args.id, reg.KEY_GIT, [[_scalar(e)] for e in emails])
        changed.append(f"{reg.KEY_GIT} + {', '.join(emails)}")
    if channels:
        text = _append_items(text, where, args.id, reg.KEY_CHANNELS, [
            [f"{reg.KEY_CHANNEL}: {_scalar(c.name)}"] + ([f"{reg.KEY_ADDRESS}: {_scalar(c.address)}"]
                                                          if c.address is not None else [])
            for c in channels])
        changed.append(f"{reg.KEY_CHANNELS} + {', '.join(c.name for c in channels)}")

    def holds(candidate: reg.Registry) -> bool:
        after = candidate.get(args.id)
        return (after is not None
                and all(getattr(after, SETTABLE[f]) == items for f, items in wanted.items())
                and after.emails == person.emails + tuple(emails)
                and after.channels == person.channels + tuple(channels))

    return text, (f"set {', '.join(changed)} for `{args.id}`" if changed else ""), holds


def bump_last_updated(text: str, day: date) -> str:
    """The date of the `Last updated` line of the header — the comment lines before the first line that is
    neither a comment nor blank — set to `day`: that date only, the line's form kept, nothing else in any
    comment. No such line: the text as it is."""
    header_end = 0
    for line in text.splitlines(keepends=True):
        if line.strip() and not line.lstrip().startswith("#"):
            break
        header_end += len(line)
    match = LAST_UPDATED.search(text, 0, header_end)
    if not match:
        return text
    return text[:match.start(2)] + day.isoformat() + text[match.end(2):]


# --- validating and writing -----------------------------------------------------------------------


def _read(path: Path) -> str:
    try:
        with open(path, encoding="utf-8", newline="") as handle:  # line breaks as they are on disk
            return handle.read()
    except OSError as exc:
        raise Unreadable(f"{reg.shown(path)} cannot be read: {exc}") from exc


def validate(text: str, registry: reg.Registry, person_id: str, holds) -> reg.Registry:
    """Load the new text through the reader: the entry says what was asked, every other one is unchanged."""
    with tempfile.TemporaryDirectory(prefix="people-register-") as raw:
        probe = Path(raw) / registry.path.name
        with open(probe, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        try:
            candidate = reg.load(probe)
        except reg.RegistryError as exc:
            raise Refusal(f"the result would not be a valid registry, so nothing is written — "
                          f"{str(exc).replace(str(probe), reg.shown(registry.path))}") from exc
    others = [p for p in registry.people if p.id != person_id]
    if [p for p in candidate.people if p.id != person_id] != others or not holds(candidate):
        raise Refusal("the edit would not read back as asked, or would change another entry — nothing "
                      "is written; report this as a fault of register.py")
    return candidate


def write_atomically(path: Path, text: str, read_before: str) -> None:
    """Write beside the registry, then rename over it — never a half-written registry."""
    if _read(path) != read_before:
        raise Refusal(f"{reg.shown(path)} changed while the plan was made — run the command again")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# --- command line ---------------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # a mistaken call is a refusal with a reason (1), not an unreadable registry (2)
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--write", action="store_true",
                        help="write the change; without it the command prints the plan and writes nothing")
    common.add_argument("--registry", type=Path, default=reg.DEFAULT_REGISTRY)
    common.add_argument("--schema", type=Path, default=check.DEFAULT_TASK_SCHEMA,
                        help="the task contract whose layout says which folders are departments")
    common.add_argument("--repo", type=Path, default=reg.REPO_ROOT,
                        help="the repository the department layout is read in")
    lists = argparse.ArgumentParser(add_help=False)
    lists.add_argument("--departments", metavar="A,B",
                       help='department folder names, comma-separated; "" for none')
    lists.add_argument("--meeting-tools", metavar="x,y",
                       help='meeting tool ids, comma-separated, the first tried first; "" for none')

    parser = _Parser(description="Add a person to the people registry, or set a person's departments "
                                 "and meeting tools, or add a git identity or a channel to a person. Prints the "
                                 "plan; --write applies it.")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", parents=[common, lists], help="append a new entry")
    add.add_argument("--id", required=True, help="the id, as in the owners of the task contract")
    add.add_argument("--role", required=True, help="the function the person performs")
    add.add_argument("--name", help="the name a message shows for the person (first_name)")
    add.add_argument("--git", action="append", metavar="EMAIL",
                     help="a git author e-mail; repeat for more (left out: unsettled)")
    add.add_argument("--channel", action="append", metavar="CHANNEL=ADDRESS",
                     help="a channel, first one first; CHANNEL alone for no address (left out: unsettled)")
    set_ = sub.add_parser("set", parents=[common, lists],
                          help="change departments or meeting tools, add a git identity or a channel")
    set_.add_argument("id", help="the id of the person")
    set_.add_argument("--add-git", action="append", metavar="EMAIL",
                      help="one more git author e-mail of the person; repeat for more (one they have: no change)")
    set_.add_argument("--add-channel", action="append", metavar="CHANNEL=ADDRESS",
                      help="one more channel, after the person's others; CHANNEL alone for no address "
                           "(the same channel with the same address: no change)")
    return parser


def main(argv: list[str]) -> int:
    reg.readable_output()
    args = build_parser().parse_args(argv)
    path = args.registry
    try:
        registry = reg.load(path)
        original = _read(path)
        plan = plan_add if args.command == "add" else plan_set
        new_text, done, holds = plan(original, registry, args)
        if new_text != original:
            new_text = bump_last_updated(new_text, today())     # only a change dates the registry
            validate(new_text, registry, args.id.strip(), holds)
    except (reg.RegistryError, check.CheckError, Unreadable) as exc:
        print(f"register: {exc}", file=sys.stderr)
        return 2
    except Refusal as exc:
        print(f"register: {exc}", file=sys.stderr)
        return 1

    shown = reg.shown(path)
    if new_text == original:
        print(f"register: no change — {shown} already says this for `{args.id}`; nothing to write")
        return 0
    if not args.write:
        for line in difflib.unified_diff(original.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                         fromfile=f"a/{shown}", tofile=f"b/{shown}"):
            sys.stdout.write(line if line.endswith("\n") else line + "\n")
        print("register: plan only, nothing written — once the person agrees, run again with --write")
        return 0
    try:
        write_atomically(path, new_text, original)
    except Refusal as exc:
        print(f"register: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"register: {shown} could not be written, nothing changed — {exc}", file=sys.stderr)
        return 1
    after = (f"{TEAM_COMMAND}, then check it: {CHECK_COMMAND}" if args.command == "add"
             else f"check it: {CHECK_COMMAND}")
    print(f"register: {done} in {shown} — {after}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
