#!/usr/bin/env python3
"""Append a human confirmation entry to a file's `verified` field.

    tools/py tools/verified/confirm.py <path> \
        --config tools/context-lint/config.yaml \
        --schema tools/tasks/schema.yaml \
        [--chat "<the person's words>"]

This script is the ONLY way a `human:` entry is ever written, and it writes one for a
confirmation the person gave — by invoking the command behind it, or by confirming the
named file directly and unambiguously in a chat message. The second way passes `--chat`
with the person's words, and the entry records them under `chat`: the evidence of a
confirmation in chat is a message the person wrote, so the entry carries the words it
rests on, and an audit can hold it against the transcript from that moment. Words that
are empty are refused — an entry from chat with nothing behind it is the entry an agent
awards itself. When the words confirm the file is the agent's call under the core
AGENTS.md, "Trust"; this script records the call, it cannot make it.

Scope is read from the linter's config and applied the way check #23 applies it — the
same scanned roots (the config's own, plus the departments, projects and collections the
linter adds from the entity layout), the same `verified_scope` directories, single-file
patterns and exclusions, the same `.md`-only rule — so the two cannot disagree about which
files carry settled facts. A
header this command could write somewhere the check never looks would be a confirmation
nothing ever validates. What counts as a malformed entry is read from the check itself
for the same reason: an entry this command extends while the linter reports it as an
ERROR is a file that says a confirmation was recorded into a field that cannot be read.
Identity comes from the station — the `person:` line of its identity file, read by
`tools/tasks/station_identity.py` — and only where the station names nobody from the task
schema's `default_owner`. Either way the id is one the task registry uses, and nobody
retypes it per invocation; a station that names an id the schema does not know is refused
with the file named, because a confirmation recorded under the default would put
somebody else's name on it.

The file is rewritten by editing the frontmatter block alone: every other byte, including
comments and key order, survives untouched. Only the `verified` block is re-emitted, and
only in one canonical shape.
"""
import argparse
import contextlib
import datetime as _dt
import importlib.util
import io
import os
import subprocess
import sys

try:
    import yaml
except ImportError:
    sys.stderr.write(
        "confirm: missing dependency PyYAML — the script was started without tools/py,\n"
        "  which falls back to the copy bundled in tools/_vendor/. Run it as:\n"
        "    tools/py tools/verified/confirm.py [args]\n"
        "  or install PyYAML into this interpreter:  pip install pyyaml\n"
    )
    sys.exit(2)


# The scope the foundation ships to a client repository (tools/_client/tools/context-lint/config.yaml)
# — the directories every entity carries. The refusal for a config without a scope names it, so a
# repository whose config declares none learns which line turns confirmations on. A test holds this
# value to the shipped config, so the two cannot drift apart.
SHIPPED_SCOPE_DIRS = ("data", "deliverables")

_LINT = None
_STATION = None


def station_module():
    """Import the station identity reader — the one home of the station file's format."""
    global _STATION
    if _STATION is not None:
        return _STATION
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        os.pardir, "tasks", "station_identity.py")
    spec = importlib.util.spec_from_file_location("station_identity_for_confirm", path)
    if spec is None or spec.loader is None:  # pragma: no cover - a broken checkout
        fail(f"cannot load the station identity reader from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _STATION = module
    return module


def lint_module():
    """Import the linter, for the rules the two tools must not disagree about.

    Three of them, and all for the same reason. Which trees check #23 walks (see
    `scanned_bases`) decides where a confirmation can be validated at all; which
    directories hold material that is put DOWN rather than settled
    (`VERIFIED_PUT_DOWN_DIRS`) decides which files may carry a confirmation; what counts
    as a malformed entry (`verified_entry_problems`) decides which of them this command
    will extend. The last two are doctrine, the same in every repository — only the
    directory names that hold settled facts are repository data, and those come from the
    config.

    Copying either here would work until one side changed, and both failures are silent.
    A scope the two read differently writes a confirmation into a tree check #23 never
    walks — validated, therefore, by nothing. A definition of malformed the two read
    differently appends to a file the check calls broken, and reports a confirmation
    recorded into a field the linter says cannot be read.
    """
    global _LINT
    if _LINT is not None:
        return _LINT
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        os.pardir, "context-lint", "lint.py")
    spec = importlib.util.spec_from_file_location("context_lint_for_confirm", path)
    if spec is None or spec.loader is None:  # pragma: no cover - a broken checkout
        fail(f"cannot load the linter from {path}, which holds the rules this command "
             "shares with check #23")
    module = importlib.util.module_from_spec(spec)
    # Registered before it is executed: the linter defines a dataclass at import time,
    # and `@dataclass` resolves its own module through `sys.modules`. Left out, the
    # import dies on an AttributeError from inside `dataclasses` that says nothing about
    # what actually went wrong.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _LINT = module
    return module


def scanned_bases(config_path: str, config: dict, root: str) -> tuple[list[str], str]:
    """The trees check #23 walks, relative to the repository root, and why any are missing.

    Taken from the linter rather than from the config's own `scan_roots` and
    `file_scopes`: before any check runs, the linter adds every department, its
    `projects/`, each collection a department's marker declares and the company the task
    contract names (`apply_layout`, which asks the entity layout module), and the list of
    trees is the linter's own (`verified_bases`). Read from the config alone, every
    department was missing here while check #23 walked it — a file the check validates,
    refused by the one tool that writes what the check validates.

    When the layout cannot be read, the linter walks the config's own roots only, and so
    does this — for any reason at all, so nothing confirmable from the config alone is
    ever refused because of the layout. The second value is then the reason in words,
    for a refusal to carry; otherwise it is empty.
    """
    lint = lint_module()
    saved = lint.REPO_ROOT
    lint.REPO_ROOT = root
    note = io.StringIO()
    try:
        # The linter says on stderr when the task contract cannot be read; that sentence
        # belongs in this tool's refusal, not loose above its output.
        with contextlib.redirect_stderr(note):
            walked = lint.load_config(config_path)
        findings, layout = lint.apply_layout(walked)
    except Exception as exc:  # noqa: BLE001 — see the docstring
        walked, findings, layout = config, [], None
        note.write(f"the entity layout could not be read ({exc.__class__.__name__}: {exc})")
    finally:
        lint.REPO_ROOT = saved
    reasons = [note.getvalue().strip()]
    if layout is None:
        reasons += [f.message for f in findings]
    bases = [str(b or "").replace("\\", "/").strip("/") for b in lint.verified_bases(walked)]
    return sorted({b for b in bases if b}), "; ".join(r for r in reasons if r)


def repo_root() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, encoding="utf-8", check=True)
        return os.path.abspath(out.stdout.strip())
    except (OSError, subprocess.CalledProcessError):
        return os.path.abspath(os.getcwd())


def load_yaml(path: str, flag: str) -> dict:
    """Read one of the two configuration files into a mapping, or refuse with a sentence.

    Both paths arrive on the command line, so a typo in one is the ORDINARY failure here,
    not an exotic one — and every other refusal in this script goes through `fail()`. Left
    bare, this one place would answer a mistyped `--config` with a traceback, which says
    what raised rather than what to do about it, and reads like a crash rather than a
    refusal. The message names the flag, because "no such file" is useless when two paths
    were passed.

    A file that parses to something other than a mapping is refused for the same reason
    rather than left to fail later: the callers ask it for keys, and an AttributeError
    three frames down would name `.get` rather than the file that has the wrong shape.
    """
    try:
        with io.open(path, "r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh)
    except OSError as exc:
        fail(f"cannot read {flag} {path}: {exc}")
    except yaml.YAMLError as exc:
        fail(f"{flag} {path} is not valid YAML and nothing was written: {exc}")
    if loaded is None:  # an empty file: no keys, and the callers handle their absence
        return {}
    if not isinstance(loaded, dict):
        fail(f"{flag} {path} does not read back as a mapping ({loaded!r}) — this command "
             "reads named keys out of it, and there are none to read")
    return loaded


def fail(message: str) -> None:
    sys.stderr.write(f"confirm: {message}\n")
    sys.exit(1)


def inside(path: str, base: str) -> bool:
    """True when `path` is `base` itself or sits beneath it, by path component.

    Compared on the real paths, so neither `..` in the argument nor a symlink pointing
    out of the checkout can reach a file the scope rules were never applied to.
    """
    p, b = os.path.normcase(path), os.path.normcase(base)
    return p == b or p.startswith(b.rstrip(os.sep) + os.sep)


def split_frontmatter(text: str) -> tuple[str, list[str], list[str], str]:
    """Return (shape, frontmatter lines, body lines, eol).

    `shape` is "none" when the file opens with no fence, "block" when a frontmatter
    block opens and closes, and "unterminated" when a fence opens and never closes.
    The third case gets its own answer rather than being folded into the first: a file
    that opens `---` and never closes it is either a broken header or a document opening
    on a thematic break, and writing a fresh header above it would leave two openings
    with nothing to say which was meant.

    Lines keep their endings, so a file written with CRLF stays CRLF and the diff shows
    the entry that was added rather than the whole file.
    """
    lines = text.splitlines(keepends=True)
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    if not lines or lines[0].rstrip("\r\n") != "---":
        return "none", [], lines, eol
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n") == "---":
            return "block", lines[1:i], lines[i + 1:], eol
    return "unterminated", [], lines, eol


def flow_depth_delta(line: str) -> int:
    """Net change in flow-collection depth across one line, ignoring quoted text.

    Only brackets that are structure count. One inside a quoted scalar (`note: "a ]"`)
    opens and closes nothing, and neither does anything after a `#` comment.
    """
    depth = 0
    quote = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote is not None:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        i += 1
    return depth


def block_end(fm_lines: list[str], start: int) -> int:
    """Index one past the last line of the `verified` block.

    An unindented line normally starts the next top-level key and ends the block — but
    only at flow depth zero. A flow collection carries unindented lines of its own:

        verified: [
        {by: human:alice, at: 2026-03-04T11:20:00+01:00}
        ]

    and cutting at the `]` would hand `yaml.safe_load` a block that cannot parse, so a
    field that is entirely valid would come back as "not valid YAML" and be refused.
    """
    depth = flow_depth_delta(fm_lines[start])
    end = start + 1
    while end < len(fm_lines):
        line = fm_lines[end]
        if depth <= 0 and line.strip() and not line.startswith((" ", "\t")):
            break
        depth += flow_depth_delta(line)
        end += 1
    return end


def flow_mapping_header(text: str) -> bool:
    """True when the whole header is ONE flow mapping — `{title: t}`, not a line per key.

    Asked of the parser, like every other question here. The composer marks the root node
    with the style it was written in, which is the only reliable answer: a header whose
    VALUES are flow collections (`tags: [a, b]`) is a block mapping and takes an appended
    key perfectly well, so counting braces in the text would refuse the wrong files.
    Composing cannot fail where the `safe_load` below succeeded — it is the same parse,
    stopped one step short of building the objects.
    """
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    return isinstance(node, yaml.MappingNode) and bool(node.flow_style)


def refuse_unappendable_header(fm_lines: list[str]) -> None:
    """Refuse rather than append when a new `verified:` line cannot safely be added.

    The scan above reads the key off the start of a line, which is how every header in
    this base is written — but not the only shape YAML calls a top-level key. A quoted
    key (`'verified': [...]`) and a flow mapping (`{verified: [...], title: t}`) parse to
    the same key and check #23 reads both; the line scan sees neither. Appending there
    would write a SECOND `verified` key into the same mapping, and a parser keeps one of
    them — so the entries already recorded would disappear with nothing said, which is
    the one outcome an append-only field must never produce.

    So the question is asked of the parser, not of the text, and a key that is present
    but cannot be located in the bytes ends in a refusal. Locating it structurally and
    rewriting around it would mean re-emitting a header this command did not write, and
    the contract is to touch the `verified` block and nothing else. A refusal costs the
    person one manual edit and can lose nothing.

    A header written as a flow mapping is refused even when it carries no `verified` at
    all, and that is the same rule reaching one step further. The block is emitted as
    lines placed beneath what is already there, and beneath `{title: t}` is OUTSIDE the
    braces: the mapping ended at `}`, so the appended key is a second node and a header
    that parsed a moment ago stops parsing at all. An append-only command would have
    destroyed what the file already said — the exact damage the paragraph above exists to
    prevent, arrived at from the other side. Reshaping the header into block style would
    fix it and is deliberately not done here: it is a rewrite of somebody else's lines,
    and this command writes the `verified` block and nothing else.

    A header that does not parse at all gets the same answer, because it is the same
    question unanswered: whether the field is already there cannot be told, and check #23
    reports such a header as unreadable anyway.
    """
    text = "".join(fm_lines)
    try:
        header = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        fail("the header does not parse as YAML, so whether it already carries "
             f"`verified` cannot be told and appending could write the key twice: {exc} "
             "— the file was left untouched; check #23 reports an unreadable header for "
             "the same reason")
    if header is None:  # an empty header: nothing to collide with
        return
    if not isinstance(header, dict):
        fail(f"the header does not read back as a mapping ({header!r}), so a `verified` "
             "key cannot be added to it without rewriting what is there — the file was "
             "left untouched")
    if "verified" in header:
        fail("the header carries a `verified` key that does not open a line of its own — "
             "quoted, or inside a flow mapping. Appending here would write the key a "
             "second time and a parser keeps only one, so the confirmations already "
             "recorded would be lost without a word; the file was left untouched. Put "
             "the field on its own line and run this again")
    if flow_mapping_header(text):
        fail("the header is written as one flow mapping (`{title: t}`), so there is no "
             "line to add a key to: a `verified:` block placed beneath it would fall "
             "outside the closing brace and the header would stop parsing altogether — "
             "the file was left untouched. Rewriting the header into block style, one "
             "key per line, is the repair, and it is yours to make: this command writes "
             "the `verified` block and touches nothing else. Then run this again")


def existing_entries(fm_lines: list[str]) -> tuple[list[dict], int, int]:
    """Parse the `verified` block. Returns (entries, first line index, line count).

    A single entry may be written as a bare mapping with no list dash — the spec allows
    it and reading it as a one-item list is the whole point, because the alternative is
    silently dropping somebody's confirmation when the second one is added.

    Every shape check #23 calls malformed is refused here instead of being quietly
    rewritten. The command appends; it does not repair. Repairing would mean deciding
    what somebody's broken entry was meant to say, and would hide an ERROR the linter is
    reporting behind a file that now looks fine.
    """
    start = None
    for i, line in enumerate(fm_lines):
        # Top-level key only: an indented `verified:` belongs to some other mapping, and
        # rewriting that one would hang a confirmation on the wrong thing.
        if line.rstrip("\r\n").startswith("verified:"):
            start = i
            break
    if start is None:
        refuse_unappendable_header(fm_lines)
        return [], -1, 0
    end = block_end(fm_lines, start)
    block = "".join(fm_lines[start:end])
    try:
        loaded = yaml.safe_load(block)
    except yaml.YAMLError as exc:
        fail(f"the existing `verified` block is not valid YAML and was left alone: {exc}")
    # `verified:foo` — no space after the colon — is one plain scalar, not a key, so the
    # block reads back as a string and asking it for `verified` would die on an
    # AttributeError. Check #23 reports that header too; this refuses it the same way.
    if not isinstance(loaded, dict) or "verified" not in loaded:
        fail(f"the header's `verified` line does not read back as a `verified` key "
             f"({block.strip()!r}) — check #23 reports this shape and the file was left "
             "untouched; repairing it is the person's call, not this script's")
    parsed = loaded["verified"]
    if parsed is None:
        # `verified:` with nothing after it. Appending here would replace an ERROR the
        # linter is reporting with a file that looks confirmed, which is the one outcome
        # worse than the error.
        fail("`verified` is present but holds nothing — check #23 reports an empty key "
             "as malformed, and quietly replacing it here would hide that rather than "
             "fix it; remove the key or write the entries out, then run this again")
    if isinstance(parsed, dict):
        entries = [parsed]
    elif isinstance(parsed, list):
        entries = list(parsed)
    else:
        fail(f"`verified` holds {parsed!r}, which is neither an entry nor a list of them")
    # Every element has to be a well-formed entry before anything is appended. A
    # malformed one (`verified: [null]`, a bare string, a mapping with no `by`) is
    # exactly what check #23 reports — and an entry missing both keys renders as no
    # lines at all, so appending would delete it without saying so.
    for entry in entries:
        # Judged by the linter's own definition, not by a second one written here. A
        # missing key is not the only way an entry is malformed — an actor written
        # `alice` instead of `human:alice`, or an `at` that is a bare date, is an ERROR
        # check #23 reports, and appending beneath it would leave the file broken while
        # this command printed that a confirmation had been recorded.
        problems = lint_module().verified_entry_problems(entry)
        if problems:
            fail(f"an existing `verified` entry ({entry!r}) is malformed: "
                 + "; ".join(problems)
                 + " — check #23 reports exactly this, and the command appends rather "
                   "than repairs, so the file was left untouched; repairing it is the "
                   "person's call, not this script's")
    return entries, start, end - start


def emit_node(value, role: str = "value") -> str:
    """Serialise one key or value the way YAML will read it back, on a single line.

    Formatting an existing entry back with an f-string looked harmless while every value
    was an id and a timestamp, but the contract allows extra keys, and `note: checked #1`
    written unquoted is truncated at the `#` the next time the file is read. Re-emitting
    an entry must not change what it says, so the emitter decides the quoting.

    Keys go through the same door as values, and for the same reason turned one step
    further: a key written `note #1` comes back as `note` followed by a comment, so the
    key vanishes and the value with it — the entry says less than it did before an
    append-only command touched it. There is no shape of text that is safe as a key but
    not as a value, so one emitter serves both, and `role` only names which of them the
    refusal is about.

    A datetime is written as its own ISO form rather than through the emitter: it is
    always plain-safe, it reads back as the same instant, and it keeps the canonical
    `at: 2026-03-04T11:20:00+01:00` that the doctrine shows.
    """
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.isoformat()
    for style in (None, '"'):
        try:
            dumped = yaml.safe_dump(value, default_flow_style=True, default_style=style,
                                    allow_unicode=True, sort_keys=False,
                                    width=10 ** 6).strip()
        except yaml.YAMLError as exc:
            fail(f"an existing `verified` entry holds a {role} this script cannot write "
                 f"back unchanged ({value!r}): {exc}")
        if dumped.endswith("\n..."):  # the document-end marker PyYAML adds to bare scalars
            dumped = dumped[: -len("\n...")].strip()
        if "\n" not in dumped:
            return dumped
    fail(f"an existing `verified` entry holds a {role} with no single-line YAML form "
         f"({value!r}) — the file was left untouched")


def render(entries: list[dict], eol: str) -> list[str]:
    out = [f"verified:{eol}"]
    for entry in entries:
        keys = ["by", "at"] + [k for k in entry if k not in ("by", "at")]
        first = True
        for key in keys:
            if key not in entry:
                continue
            prefix = "  - " if first else "    "
            out.append(f"{prefix}{emit_node(key, 'key')}: "
                       f"{emit_node(entry[key])}{eol}")
            first = False
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description="Record that a person confirmed the contents of a file.")
    ap.add_argument("path", help="file to confirm, relative to the repository root")
    ap.add_argument("--config", required=True,
                    help="linter config.yaml — the source of verified_scope")
    ap.add_argument("--schema", required=True,
                    help="task schema.yaml — the source of the operator's id")
    ap.add_argument("--owner", default=None,
                    help="owner id from the schema; defaults to the station's person, "
                         "else the schema's default_owner")
    ap.add_argument("--chat", default=None,
                    help="the person's own words confirming this file in chat, quoted as "
                         "written; recorded in the entry under `chat`. Left out when the "
                         "person invoked the command")
    args = ap.parse_args(argv)

    # Checked before anything is read: an empty quotation is not a smaller confirmation,
    # it is none, and the one entry this route must never produce is a `human:` entry
    # with nothing the person said behind it.
    chat = None
    if args.chat is not None:
        chat = args.chat.strip()
        if not chat:
            fail("--chat was given with no words — a confirmation in chat is recorded with "
                 "the person's message it rests on, and an entry without it would be the "
                 "agent's own; nothing was written")

    root = os.path.realpath(repo_root())
    config = load_yaml(args.config, "--config")
    schema = load_yaml(args.schema, "--schema")

    vcfg = config.get("verified_scope") or {}
    dirs = list(vcfg.get("dirs") or [])
    # Single files in scope wherever they lie — read through the linter, the one home of
    # what the patterns mean, so the command never takes a file check #23 does not walk.
    patterns = lint_module().verified_file_patterns(config)
    if not dirs and not patterns:
        fail(f"{args.config} declares no verified_scope.dirs, so this repository records "
             "no confirmations; nothing was written.\n"
             "  To record them, set the key in that file to the scope the foundation ships "
             "— the directories every entity carries:\n"
             "    verified_scope:\n"
             f"      dirs: [{', '.join(SHIPPED_SCOPE_DIRS)}]\n"
             "      exclude: {}\n"
             "  A repository whose config shipped `verified_scope: {}` keeps that value after "
             "/update-tools, which never rewrites this file. Which directories hold settled "
             "facts is the repository's call, so this script does not write the key.")

    station = station_module()
    try:
        owner, _source = station.resolve_owner(args.owner, schema, root)
    except station.StationError as exc:
        fail(f"{exc}; nothing was written")
    owners = schema.get("owners") or []
    shared = schema.get("shared_owner")
    if not owner:
        fail(f"this station names nobody in its {station.IDENTITY_FILE}, {args.schema} has "
             "no default_owner and --owner was not given")
    if owners and owner not in owners:
        fail(f"`{owner}` is not one of the schema's owners {owners} — an id nobody else "
             "uses is an id that means nothing to the next reader")
    # The task registry's owner list is a list of IDENTITIES, not of people: it carries
    # the everyone-task owner too, and `human:<id>` is defined as a person. Written as
    # `human:<shared>` the entry would read as a review by somebody, and derive the
    # "reviewed by a person" level, while naming nobody who could be asked about it.
    if shared and owner == shared:
        fail(f"`{owner}` is the task schema's shared_owner — the id tasks belonging to "
             "everybody carry, not a person. A confirmation records who looked, so it "
             f"needs a name: pass --owner with one of {[o for o in owners if o != shared]}")

    # `join` keeps an absolute argument as given, and `realpath` resolves `..` and any
    # symlink before the scope rules are applied to the result — the rules read path
    # segments, so a path that escapes the checkout could otherwise satisfy them while
    # naming a file in another repository entirely.
    target = os.path.realpath(os.path.join(root, args.path))
    if not inside(target, root):
        fail(f"{args.path} resolves to {target}, outside this repository — the path is "
             "read relative to the repository root and a confirmation is a fact about a "
             "file in this checkout")
    if not os.path.isfile(target):
        fail(f"{args.path} does not exist")
    relpath = os.path.relpath(target, root).replace(os.sep, "/")

    # The same bases check #23 walks. Without this the command would happily write a
    # header into a tree the check never visits, and the confirmation would be validated
    # by nothing.
    bases, layout_note = scanned_bases(args.config, config, root)
    excludes = [str(p).replace("\\", "/").strip("/")
                for p, reason in (vcfg.get("exclude") or {}).items()
                if str(reason or "").strip()]
    put_down = tuple(lint_module().VERIFIED_PUT_DOWN_DIRS)
    named = lint_module().verified_file_match(relpath, config)
    scope_help = (f"in scope: an `.md` file in any {' or '.join(sorted(dirs))} directory "
                  f"under {', '.join(bases) if bases else '(no scanned root configured)'}"
                  + (f", or a file named by {', '.join(patterns)}" if patterns else "")
                  + f", and in none of {', '.join(put_down)}"
                  + (f"; excluded: {', '.join(sorted(excludes))}" if excludes else ""))
    if not named and not any(relpath == b or relpath.startswith(b + "/") for b in bases):
        fail(f"{relpath} is outside the confirmable scope — {scope_help}. Check #23 walks "
             "the scanned roots and the files the patterns name only, so a header written "
             "outside them would never be validated by anything"
             + (f". Departments, their projects and collections are missing from the "
                f"roots in this run: {layout_note}" if layout_note else ""))
    if any(part.startswith(".") for part in relpath.split("/")):
        fail(f"{relpath} sits on a hidden path, which the linter's walk skips — "
             f"{scope_help}")
    if not relpath.endswith(".md"):
        fail(f"{relpath} is not a Markdown file — {scope_help}. Check #23 reads `.md` "
             "only, and a YAML header bolted onto anything else is both unchecked and "
             "quite possibly corrupting")
    if any(relpath == e or relpath.startswith(e + "/") for e in excludes):
        fail(f"{relpath} is outside the confirmable scope — {scope_help}")
    segments = relpath.split("/")[:-1]
    if not named and not any(seg in dirs for seg in segments):
        fail(f"{relpath} is outside the confirmable scope — {scope_help}. Material that "
             "is put down (archive/, communication/, output/, inbox/) records what "
             "happened and is not confirmed; tasks/ carries its own header contract")
    # The same rule check #23 applies, read from the check itself: a `data/` nested under
    # put-down material is still put-down material, and the directory-name test alone
    # would let `<ENTITY>/archive/2026/data/x.md` through as confirmable.
    if any(seg in put_down for seg in segments):
        inner = next(seg for seg in segments if seg in put_down)
        fail(f"{relpath} sits under {inner}/, so it is material that was put down rather "
             f"than settled — {scope_help}. Check #23 skips it for the same reason, and a "
             "header written here would be validated by nothing")

    with io.open(target, "r", encoding="utf-8", newline="") as fh:
        text = fh.read()
    shape, fm_lines, body_lines, eol = split_frontmatter(text)
    if shape == "unterminated":
        fail(f"{relpath} opens a `---` fence it never closes, so it carries no header "
             "this command can extend — the file was left untouched")
    entries, start, span = existing_entries(fm_lines)

    actor = f"human:{owner}"
    stamp = _dt.datetime.now().astimezone().replace(microsecond=0)
    entry = {"by": actor, "at": stamp}
    if chat is not None:
        entry["chat"] = chat
    entries.append(entry)
    block = render(entries, eol)

    if start == -1:
        fm_lines = fm_lines + block
    else:
        fm_lines = fm_lines[:start] + block + fm_lines[start + span:]

    if shape == "none":
        # No frontmatter at all: open one, and keep the body exactly where it was.
        new = [f"---{eol}"] + fm_lines + [f"---{eol}", eol] + body_lines
    else:
        new = [f"---{eol}"] + fm_lines + [f"---{eol}"] + body_lines

    # Compare-and-swap: the field is append-only, and a second session confirming the
    # same file between the read above and the write below would otherwise have its entry
    # dropped by this write, silently and with no way to notice afterwards. Re-reading
    # turns that lost update into a refusal the person can act on.
    with io.open(target, "r", encoding="utf-8", newline="") as fh:
        if fh.read() != text:
            fail(f"{relpath} changed on disk while this confirmation was being prepared, "
                 "so nothing was written — read the file and run the command again")
    with io.open(target, "w", encoding="utf-8", newline="") as fh:
        fh.writelines(new)

    print(f"confirmed {relpath}")
    print(f"  by: {actor}")
    print(f"  at: {stamp.isoformat()}")
    if chat is not None:
        print(f"  chat: {emit_node(chat)}")
    print(f"  entries on this file: {len(entries)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
