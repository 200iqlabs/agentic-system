#!/usr/bin/env python3
"""
The generated block of the harness settings file — written from sources, fenced by a marker,
checked for edits made by hand.

`.claude/settings.json` has two owners. The hooks and the status line that carry the system
into a session — what runs at session start, beside every prompt, at the end — belong to
whoever ships the tools they call, and have to change when those tools change. Everything
else in the file belongs to the repository: its permissions, its plugins, hooks of its own.
Without a boundary an update either overwrites the second or never delivers the first.

The boundary is a block:

    settings.py build    write the block from the sources named in config.yaml, leaving
                         everything else in the file as it is; refuses, and says what differs,
                         when the block in the file was edited by hand (`--force` overwrites)
    settings.py check    report, in the linter's format, a block edited by hand, a block older
                         than its sources, a block the sources declare that the file lacks —
                         and, anywhere in the settings file, its station-local sibling or a
                         source, a shape the harness was measured to reject; exit 1 when there
                         is anything to report

A source is a JSON file holding a part of the settings: `hooks` (event -> hook groups, in the
harness's own shape), `statusLine`, and an optional `description`. The block is what the sources
give, in order: for every event the groups come first in that event's list, and the keys are
set as given. The marker is one top-level key, `AUTO`, which says where the block came from,
how many groups of each event it holds, which keys it set, and the SHA-256 of all of that —
so an edit inside the block is detected without anything stored beside the file.

JSON has no comments, so the marker is a key. Claude Code ignores a top-level key it does
not know, and what it then does with a file is not only what its published types say
(measured on 2.1.285, README.md -> "What the harness accepts"): a value of the wrong type
switches the whole file off without a word, and so does an object — anywhere in the file,
under any name — that has the key `PreToolUse` with a value that is not a list. So the
marker names events as values, never as keys, and nothing is added inside the hook entries.

Hook groups of the repository's own go after the generated ones; its own keys anywhere.
The rest: README.md here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "config.yaml"
DEFAULT_SETTINGS = ".claude/settings.json"

MARKER = "AUTO"
ABOUT = ("Generated block — not edited by hand. The first hook groups of each event, as counted "
         "under `groups` here, and the keys named under `keys` are written by settings.py from "
         "the files under `sources`: change those and run its `build`. Hook groups of your own "
         "go after the generated ones; every other key of this file is yours.")
# What a source may set. `hooks` is merged event by event; a key in SINGLE is one value, so
# two sources setting it is a conflict the tool does not resolve by order.
SINGLE = ("statusLine",)
SOURCE_KEYS = ("description", "hooks") + SINGLE
CHECK_EDITED, CHECK_STALE, CHECK_MISSING = "edited", "stale", "missing"
CHECK_REJECTED = "rejected"
# The station's own settings, beside the shared file and outside git: checked for the same
# shapes, because a file the harness rejects takes its hooks and permissions with it.
LOCAL_SIBLING = "settings.local.json"


class CannotRun(Exception):
    """The tool could not do its job — a broken config, source or settings file. Exit 2."""


class Refused(Exception):
    """`build` would overwrite something it must not overwrite silently. Exit 1."""


# --- reading ---------------------------------------------------------------------------------

def repo_root(arg: str | None) -> Path:
    if arg:
        return Path(arg).resolve()
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, encoding="utf-8", errors="replace")
    except OSError:
        out = None
    if out is not None and out.returncode == 0 and out.stdout.strip():
        return Path(out.stdout.strip()).resolve()
    return Path.cwd().resolve()


def shown(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return str(path)


def load_config(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise CannotRun(f"cannot read the configuration {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CannotRun(f"{path}: the configuration is not a mapping")
    sources = data.get("sources")
    if sources is None:
        sources = []
    if not isinstance(sources, list) or not all(isinstance(s, str) and s for s in sources):
        raise CannotRun(f"{path}: `sources` must be a list of paths")
    settings = data.get("settings") or DEFAULT_SETTINGS
    if not isinstance(settings, str):
        raise CannotRun(f"{path}: `settings` must be a path")
    own_keys = data.get("own_keys")
    if own_keys is None:
        own_keys = []
    if not isinstance(own_keys, list) or not all(k in SINGLE for k in own_keys):
        raise CannotRun(f"{path}: `own_keys` must be a list holding only {', '.join(SINGLE)}")
    return {"settings": settings, "sources": sources, "own_keys": own_keys}


def read_json(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CannotRun(f"cannot read {what} {path}: {exc}") from exc
    except ValueError as exc:
        raise CannotRun(f"{what} {path} is not valid JSON: {exc}") from exc


def check_hooks_shape(hooks, where: str) -> None:
    if not isinstance(hooks, dict):
        raise CannotRun(f"{where}: `hooks` must be an object (event -> list of hook groups)")
    for event, groups in hooks.items():
        if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
            raise CannotRun(f"{where}: `hooks.{event}` must be a list of hook groups")


def load_source(root: Path, rel: str) -> dict:
    path = root / rel
    if not path.is_file():
        raise CannotRun(f"the source {rel} named in the configuration does not exist")
    data = read_json(path, "the source")
    if not isinstance(data, dict):
        raise CannotRun(f"the source {rel} is not a JSON object")
    unknown = sorted(k for k in data if k not in SOURCE_KEYS)
    if unknown:
        raise CannotRun(f"the source {rel} sets {', '.join(unknown)} — a source may set only "
                        f"{', '.join(k for k in SOURCE_KEYS if k != 'description')}")
    if "hooks" in data:
        check_hooks_shape(data["hooks"], f"the source {rel}")
    return data


def render(root: Path, sources: list[str], own_keys: tuple[str, ...] | list[str] = ()) -> dict:
    """The block the sources give: {"hooks": {event: [groups]}, "keys": {key: value}}.

    A key listed in `own_keys` stays the repository's even when a source sets it.
    """
    hooks: dict[str, list] = {}
    keys: dict[str, object] = {}
    set_by: dict[str, str] = {}
    for rel in sources:
        data = load_source(root, rel)
        for event, groups in (data.get("hooks") or {}).items():
            if groups:
                hooks.setdefault(event, []).extend(groups)
        for key in SINGLE:
            if key in data:
                if key in set_by:
                    raise CannotRun(f"`{key}` is set by two sources, {set_by[key]} and {rel} — "
                                    "it holds one value, and the tool does not pick one")
                set_by[key] = rel
                if key not in own_keys:
                    keys[key] = data[key]
    return {"hooks": hooks, "keys": keys}


def load_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    data = read_json(path, "the settings file")
    if not isinstance(data, dict):
        raise CannotRun(f"the settings file {path} is not a JSON object")
    if "hooks" in data:
        check_hooks_shape(data["hooks"], f"the settings file {path}")
    return data


# --- what the harness rejects ----------------------------------------------------------------

def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def rejected_shapes(data) -> list[str]:
    """Places in a settings file that hold a shape Claude Code was measured to reject.

    Two shapes, both from README.md -> "What the harness accepts" (2.1.285): an object with
    the key `PreToolUse` and a value that is not a list — anywhere, under any name, at any
    depth — and a hook whose `timeout` is not a number. On either, the harness switches the
    whole file off and says nothing. The list is what was measured, not what could be guessed:
    a shape is added here when a probe shows it, with its row in the README.
    """
    found: list[str] = []

    def walk(node, where: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                here = f"{where}.{key}" if where else str(key)
                if key == "PreToolUse" and not isinstance(value, list):
                    found.append(f"`{here}` is a {type(value).__name__}, not a list")
                walk(value, here)
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, f"{where}[{index}]")

    walk(data, "")
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if isinstance(hooks, dict):
        for event, groups in hooks.items():
            for g, group in enumerate(groups if isinstance(groups, list) else []):
                entries = group.get("hooks") if isinstance(group, dict) else None
                for h, hook in enumerate(entries if isinstance(entries, list) else []):
                    if isinstance(hook, dict) and "timeout" in hook and not is_number(hook["timeout"]):
                        found.append(f"`hooks.{event}[{g}].hooks[{h}].timeout` is not a number")
    return found


# --- the block -------------------------------------------------------------------------------

def is_empty(block: dict) -> bool:
    return not block["hooks"] and not block["keys"]


def digest(block: dict) -> str:
    canonical = json.dumps(block, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def marker_for(block: dict, sources: list[str]) -> dict:
    return {
        "about": ABOUT,
        "sources": list(sources),
        # Events as values, not keys: see the module docstring.
        "groups": [{"event": event, "count": len(groups)}
                   for event, groups in block["hooks"].items()],
        "keys": list(block["keys"]),
        "sha256": digest(block),
    }


def marker_shape_ok(marker) -> bool:
    return (isinstance(marker, dict)
            and isinstance(marker.get("groups"), list)
            and all(isinstance(g, dict) and isinstance(g.get("event"), str)
                    and isinstance(g.get("count"), int) and not isinstance(g["count"], bool)
                    and g["count"] >= 0 for g in marker["groups"])
            and len({g["event"] for g in marker["groups"]}) == len(marker["groups"])
            and isinstance(marker.get("keys"), list)
            and all(isinstance(k, str) for k in marker["keys"])
            and isinstance(marker.get("sha256"), str))


def counts(marker: dict) -> dict[str, int]:
    """How many generated groups the marker counts for each event."""
    return {g["event"]: g["count"] for g in marker["groups"]}


def region(settings: dict, marker: dict) -> tuple[dict, list[str]]:
    """The block as the file holds it, read where the marker says it is, and what is missing."""
    hooks = settings.get("hooks") or {}
    found: dict = {"hooks": {}, "keys": {}}
    short: list[str] = []
    for event, count in counts(marker).items():
        groups = hooks.get(event) or []
        if len(groups) < count:
            short.append(f"hooks.{event} (the marker counts {count} generated groups, "
                         f"the file holds {len(groups)})")
        found["hooks"][event] = groups[:count]
    for key in marker["keys"]:
        if key in settings:
            found["keys"][key] = settings[key]
        else:
            short.append(f"{key} (named by the marker, absent from the file)")
    return found, short


def differing(found: dict, rendered: dict) -> list[str]:
    """Where the block in the file differs from what the sources give, as names a person can find."""
    out = []
    for event in list(dict.fromkeys(list(found["hooks"]) + list(rendered["hooks"]))):
        if found["hooks"].get(event) != rendered["hooks"].get(event):
            out.append(f"hooks.{event}")
    for key in list(dict.fromkeys(list(found["keys"]) + list(rendered["keys"]))):
        if found["keys"].get(key) != rendered["keys"].get(key):
            out.append(key)
    return out


def state(settings: dict, rendered: dict, sources: list[str]) -> tuple[str, str]:
    """(`clean` | `edited` | `stale` | `missing`, detail) for the file against its sources."""
    marker = settings.get(MARKER)
    if marker is None:
        if is_empty(rendered):
            return "clean", ""
        return CHECK_MISSING, ""
    if not marker_shape_ok(marker):
        return CHECK_EDITED, f"the `{MARKER}` key itself is not in the shape the tool writes"
    found, short = region(settings, marker)
    if short:
        return CHECK_EDITED, "; ".join(short)
    if digest(found) != marker["sha256"]:
        where = differing(found, rendered)
        return CHECK_EDITED, ("differs from the sources in " + ", ".join(where)) if where else \
            "its content no longer matches the marker's checksum"
    if marker["sha256"] != digest(rendered):
        return CHECK_STALE, ", ".join(differing(found, rendered))
    if marker != marker_for(rendered, sources):
        return CHECK_STALE, "the marker no longer names the sources the configuration lists"
    return "clean", ""


# --- build -----------------------------------------------------------------------------------

def told(group: dict) -> str:
    """A hook group in a few words, for a message."""
    for hook in group.get("hooks") or []:
        command = str((hook or {}).get("command") or "")
        if command:
            return command if len(command) <= 80 else command[:77] + "..."
    return json.dumps(group, ensure_ascii=False)[:80]


def strip_block(settings: dict, rendered: dict, force: bool) -> tuple[dict, list[str]]:
    """The file without its generated block — what is the repository's own — and what to say."""
    own = {k: v for k, v in settings.items() if k != MARKER}
    hooks = {event: list(groups) for event, groups in (own.get("hooks") or {}).items()}
    marker = settings.get(MARKER)
    notes: list[str] = []
    counted = marker is not None and marker_shape_ok(marker)

    if counted:
        found, short = region(settings, marker)
        intact = not short and digest(found) == marker["sha256"]
        if not intact and not force:
            where = "; ".join(short) or ", ".join(differing(found, rendered)) or "its checksum"
            raise Refused("the generated block was edited by hand (" + where + "). Move the "
                          "change into a source, or — for a hook of your own — below the "
                          "generated groups, and run build again; `--force` overwrites the "
                          "block as the marker counts it, and says what it took out.")
        for event, count in counts(marker).items():
            if event not in hooks:
                continue
            taken, hooks[event] = hooks[event][:count], hooks[event][count:]
            if not intact:
                notes += [f"overwritten in hooks.{event}: {told(group)}" for group in taken
                          if group not in rendered["hooks"].get(event, [])]
        for key in marker["keys"]:
            if not intact and key in own and own[key] != rendered["keys"].get(key):
                notes.append(f"overwritten: {key}")
            own.pop(key, None)
    elif marker is not None and not force:
        raise Refused(f"the `{MARKER}` key is not in the shape this tool writes, so the block "
                      "cannot be told from your own entries. Remove the key, or run with "
                      "`--force` to treat every entry in the file as your own.")

    # Whatever was counted: an entry equal to one the block is about to hold is the block
    # already — adopted, never doubled. That covers the first build in a file that holds the
    # hooks by hand, and a hook of the repository's own that has since moved into a source.
    for event, groups in rendered["hooks"].items():
        mine = hooks.get(event)
        if not mine:
            continue
        for group in groups:
            while group in mine:
                mine.remove(group)
    # A key the block sets and the file sets too, differently, is never taken over silently —
    # also when the marker is there and did not name it (the source gained the key later).
    for key, value in rendered["keys"].items():
        if key in own and own[key] != value and not force:
            raise Refused(f"the file sets `{key}` itself and a source sets it too. Keep one: "
                          f"remove yours from the file; or list `{key}` under `own_keys` in "
                          "the configuration, and the block leaves it to you for good; or run "
                          "with `--force` to take the source's.")
        own.pop(key, None)

    if not counted:
        kept = sum(len(hooks.get(event) or []) for event in rendered["hooks"])
        if kept:
            notes.append(f"the file carried no marker, so {kept} hook group(s) already there, "
                         "under events the block uses, were kept as the repository's own — "
                         "if one is an older copy of a generated hook, remove it")

    hooks = {event: groups for event, groups in hooks.items() if groups}
    own.pop("hooks", None)
    if hooks:
        own["hooks"] = hooks
    return own, notes


def compose(own: dict, rendered: dict, sources: list[str]) -> dict:
    """The repository's own keys, then the marker, the hooks and the generated keys."""
    own_hooks = own.get("hooks") or {}
    out = {k: v for k, v in own.items() if k != "hooks"}
    hooks: dict[str, list] = {}
    for event, groups in rendered["hooks"].items():
        hooks[event] = list(groups) + list(own_hooks.get(event, []))
    for event, groups in own_hooks.items():
        hooks.setdefault(event, list(groups))
    if not is_empty(rendered):
        out[MARKER] = marker_for(rendered, sources)
    if hooks:
        out["hooks"] = hooks
    for key, value in rendered["keys"].items():
        out[key] = value
    return out


def dumped(settings: dict) -> str:
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def write_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # A settings file that is a link stays a link: what is replaced is the file it points to.
    path = Path(os.path.realpath(path))
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def own_group_count(settings: dict, rendered: dict) -> int:
    total = sum(len(g) for g in (settings.get("hooks") or {}).values())
    return total - sum(len(g) for g in rendered["hooks"].values())


def build(root: Path, config: dict, force: bool, dry_run: bool, to_stdout: bool) -> int:
    path = root / config["settings"]
    rendered = render(root, config["sources"], config["own_keys"])
    before = load_settings(path)
    rel = (path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path))
    if is_empty(rendered) and MARKER not in before and not to_stdout:
        print(f"{rel}: the sources give no block and the file carries none — nothing written")
        return 0
    own, notes = strip_block(before, rendered, force)
    after = compose(own, rendered, config["sources"])
    new_text = dumped(after)
    shapes = rejected_shapes(after)
    if shapes:
        notes.append("the file holds a shape the harness rejects, outside the generated block — "
                     + "; ".join(shapes) + " — and runs none of its hooks until it is gone")
    if to_stdout:
        sys.stdout.write(new_text)
        return 0
    old_text = path.read_text(encoding="utf-8") if path.exists() else None
    groups = sum(len(g) for g in rendered["hooks"].values())
    summary = (f"{groups} hook groups in {len(rendered['hooks'])} events"
               + (f", keys: {', '.join(rendered['keys'])}" if rendered["keys"] else "")
               + f"; {own_group_count(after, rendered)} hook groups of the repository's own kept")
    if old_text == new_text:
        print(f"{rel}: the generated block is up to date ({summary}) — nothing written")
        return 0
    if dry_run:
        print(f"{rel}: would be written ({summary}) — dry run, nothing written")
        for note in notes:
            print(f"  note: {note}")
        return 0
    write_atomically(path, new_text)
    print(f"{rel}: generated block written ({summary})")
    for note in notes:
        print(f"  note: {note}")
    return 0


# --- check -----------------------------------------------------------------------------------

def build_command(root: Path, config_path: Path) -> str:
    command = f"tools/py {shown(HERE / 'settings.py', root)} build"
    if config_path.resolve() != DEFAULT_CONFIG.resolve():
        command += f" --config {shown(config_path, root)}"
    return command


def report_rejected(root: Path, config: dict) -> int:
    """One ERROR line per file that holds a shape the harness rejects. Returns how many."""
    settings = root / config["settings"]
    files = [settings, settings.with_name(LOCAL_SIBLING)] + [root / rel for rel in config["sources"]]
    lines = 0
    for path in files:
        if not path.is_file():
            continue
        try:
            shapes = rejected_shapes(read_json(path, "the file"))
        except CannotRun:
            continue        # not JSON: said where the file is loaded, or not this check's to say
        if not shapes:
            continue
        rel = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)
        print(f"ERROR\t{CHECK_REJECTED}\t{rel}\tthe harness switches this whole file off, "
              f"without a word, on a shape it holds: {'; '.join(shapes)}. No hook of the file "
              "runs while it is there (README.md of the settings tool, \"What the harness "
              "accepts\"). Reshape or remove it, then confirm with the tool's probe.py")
        lines += 1
    return lines


def check(root: Path, config: dict, config_path: Path) -> int:
    path = root / config["settings"]
    rejected = report_rejected(root, config)
    rendered = render(root, config["sources"], config["own_keys"])
    verdict, detail = state(load_settings(path), rendered, config["sources"])
    if verdict == "clean":
        return 1 if rejected else 0
    rel = (path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path))
    command = build_command(root, config_path)
    sources = ", ".join(config["sources"])
    if verdict == CHECK_EDITED:
        message = (f"the generated block was edited by hand — {detail}. The block is written "
                   f"from {sources}, and the next build overwrites what was typed into it: move "
                   "the change into a source, or put a hook of your own below the generated "
                   f"groups, then run `{command}`")
    elif verdict == CHECK_STALE:
        message = (f"the sources of the generated block ({sources}) changed since it was "
                   f"written{' — ' + detail if detail else ''}; the sessions still run the old "
                   f"block. Run `{command}`")
    else:
        message = (f"the sources ({sources}) declare a generated block and the file carries no "
                   f"`{MARKER}` marker — nothing says which entries an update may replace. "
                   f"Run `{command}`")
    print(f"ERROR\t{verdict}\t{rel}\t{message}")
    return 1


# --- entry point -----------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="The generated block of the harness settings file: build it, check it.")
    ap.add_argument("command", choices=("build", "check"))
    ap.add_argument("--config", default=str(DEFAULT_CONFIG),
                    help="which sources make the block (default: config.yaml next to this script)")
    ap.add_argument("--root", default=None, help="repository root (default: the git root)")
    ap.add_argument("--force", action="store_true",
                    help="build: overwrite a block edited by hand, or a key the file sets itself")
    ap.add_argument("--dry-run", action="store_true", help="build: say what would be written")
    ap.add_argument("--stdout", action="store_true",
                    help="build: print the file as it would be written, and write nothing")
    args = ap.parse_args(argv)

    root = repo_root(args.root)
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = (Path.cwd() / config_path).resolve()
    try:
        config = load_config(config_path)
        if args.command == "check":
            return check(root, config, config_path)
        return build(root, config, args.force, args.dry_run, args.stdout)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        print("Nothing written.", file=sys.stderr)
        return 1
    except CannotRun as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 — the linter reads exit 1 without a finding as clean
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
