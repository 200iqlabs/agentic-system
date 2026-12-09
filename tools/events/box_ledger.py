#!/usr/bin/env python3
"""A department's configuration of the events ledger — who in it writes to the ledger, and the
failures of which tools count in its work.

    box_ledger.py check                         every department's `ledger` section against the ledger's
                                                contract; exit 1 on an ERROR
    box_ledger.py show [<department>] [--days N] the resolved configuration: the writers, the patterns a
                                                workaround is counted by (with where each comes from) and
                                                the department's entries by type over the last N days
    box_ledger.py count <department> [--days N | --since DAY]
                                                JSON (value, details, items): the
                                                workarounds that count in the department's work

The ledger is one for the whole system: a department has no ledger of its own,
only this section of its marker file `box.yaml`. The section:

    ledger:
      writers:                       # the department's own components that write to the ledger
        - {name: <skill | script>, kind: skill | script,
           types: [<entry types from tools/events/schema.yaml>]}
      counted_failures:              # tools from outside the department whose failures count in its work
        - mcp:<server> | cmd:<program> | py:<module> | skill:<name>[*] | <repository path>[/]

What counts without being listed — the department's own, each from its one home: its folder (any
repository path under it), its MCP servers (`servers.yaml` in its tools folder), and its skills (`skill:<prefix>-*`, the prefix from
`box.yaml`). Writers of the foundation — the close pass, the inbox, the exchange of changes, a consent an
agent writes in a conversation — are the foundation's and are not listed by a department.

A workaround counts in a department's work when one pattern matches it: `mcp:<server>` its target
`mcp:<server>` or a tool `mcp__<server>__…`; `cmd:<program>` its target `cmd:<program>` or the
program of a refused shell call (`Bash:<program>`); a path the target's repository path (also behind
a tool's name, `Edit:<path>`); `skill:` the skill last invoked in its session. The entries
themselves are never rewritten: a workaround stays an event of the whole system (`encja: .`), and
which department it counts in is read here, at reading time, from the configuration of today.

Read by: tools/events/validate.py (the check) and this script's `count` (the number a department's measures read).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ledger as L  # noqa: E402

SECTION = "ledger"
WRITERS = "writers"
COUNTED = "counted_failures"
KINDS = ("skill", "script")
WORKAROUND = "obejscie"
TASKS_CONTRACT = Path("tools") / "tasks" / "schema.yaml"
LAYOUT_PATH = L.ROOT / "tools" / "tasks" / "layout.py"
# Where a department keeps its tools and the declaration of its MCP servers.
DEFAULT_TOOLS_DIR, DEFAULT_SERVERS_FILE = "tools", "servers.yaml"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SCRIPT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")   # a script is named by its path from the department
PATTERN_RE = re.compile(r"^(mcp|cmd|py|skill):([A-Za-z0-9][A-Za-z0-9._/-]*\*?)$")
TOOL_PREFIX_RE = re.compile(r"^(?:drzewo:)?(?P<tool>[A-Za-z][A-Za-z0-9_]*):(?P<rest>.+)$")


# ─────────────────────────────── the configuration ───────────────────────────────

@dataclass(frozen=True)
class Pattern:
    text: str      # as written: `mcp:crm-tools`, `departments/EXAMPLE_SALES/`, `skill:sales-*`
    source: str    # where it comes from: `box.yaml`, `folder`, the servers file, `prefix`

    @property
    def form(self) -> str:
        hit = PATTERN_RE.match(self.text)
        return hit.group(1) if hit else "path"

    @property
    def value(self) -> str:
        hit = PATTERN_RE.match(self.text)
        return hit.group(2) if hit else self.text

    def matches(self, data: dict) -> bool:
        cel = str(data.get("cel") or "")
        tool = str(data.get("narzedzie") or "")
        bare = cel[len("drzewo:"):] if cel.startswith("drzewo:") else cel
        form, value = self.form, self.value
        if form == "skill":
            skill = str(data.get("skill") or "")
            return bool(skill) and (skill.startswith(value[:-1]) if value.endswith("*") else skill == value)
        if form == "mcp":
            return (cel == f"mcp:{value}" or bare.startswith(f"mcp__{value}__")
                    or tool.startswith(f"mcp__{value}__"))
        if form == "cmd":
            return cel == f"cmd:{value}" or bare == f"Bash:{value}"
        if form == "py":
            return cel == f"py:{value}"
        hit = TOOL_PREFIX_RE.match(bare)
        return under(hit.group("rest") if hit else bare, value)


@dataclass(frozen=True)
class Writer:
    name: str
    kind: str
    types: tuple[str, ...]


@dataclass
class BoxLedger:
    """One department's configuration of the ledger, resolved."""
    name: str                  # the folder's name — the commit scope
    path: str                  # relative to the root
    prefix: str | None
    configured: bool           # whether box.yaml carries the section at all
    writers: list[Writer] = field(default_factory=list)
    patterns: list[Pattern] = field(default_factory=list)

    def counts(self, data: dict) -> Pattern | None:
        """The first pattern a workaround entry matches, or None."""
        return next((p for p in self.patterns if p.matches(data)), None)

    def owns(self, encja: str) -> bool:
        return encja == self.path or encja.startswith(self.path + "/")


def under(path: str, base: str) -> bool:
    path, base = path.strip(), base.strip()
    if not path or not base:
        return False
    if base.endswith("/"):
        return path.startswith(base) or path == base.rstrip("/")
    return path == base or path.startswith(base + "/")


def rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _yaml(path: Path):
    import yaml  # noqa: PLC0415 — the one reader every tool here uses
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _layout_module():
    import importlib.util  # noqa: PLC0415
    name = "layout_for_box_ledger"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, LAYOUT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # its dataclasses look themselves up there
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def departments(root: Path) -> tuple[list, list[str]]:
    """The departments the task contract declares (layout.py — the one module that answers it),
    and problems as messages. A repository with no task contract has none."""
    contract = root / TASKS_CONTRACT
    if not contract.is_file():
        return [], []
    try:
        layout = _layout_module()
        found = layout.load(root, layout.load_schema(contract))
    except Exception as exc:  # noqa: BLE001 — an unreadable layout is a finding, not a crash
        return [], [f"departments unreadable ({exc.__class__.__name__}: {' '.join(str(exc).split())[:160]}) — "
                    "no department's ledger configuration was read"]
    return list(found.departments), []


def home_tools(root: Path) -> tuple[str, str]:
    """(tools folder of a department, its servers file)."""
    return DEFAULT_TOOLS_DIR, DEFAULT_SERVERS_FILE


def _servers(path: Path) -> list[str]:
    if not path.is_file():
        return []
    data = _yaml(path) or {}
    return [str(s["name"]) for s in (data.get("servers") or []) if isinstance(s, dict) and s.get("name")]



def load_box(root: Path, dept, contract: dict) -> tuple[BoxLedger, list[L.Finding]]:
    """One department's section, resolved, and what is wrong with it."""
    source = rel(root, dept.marker)
    findings: list[L.Finding] = []

    def finding(level: str, message: str) -> None:
        findings.append(L.Finding(level, None, None, message, source))

    box = BoxLedger(name=dept.name, path=rel(root, dept.path), prefix=dept.prefix, configured=False)
    tools_dir, servers_file = home_tools(root)
    try:
        marker = _yaml(dept.marker) or {}
    except Exception as exc:  # noqa: BLE001
        finding("ERROR", f"unreadable ({exc.__class__.__name__}) — the department's ledger configuration is not read")
        marker = {}
    section = marker.get(SECTION) if isinstance(marker, dict) else None

    # What is the department's by its home — counted whether or not the section is there.
    box.patterns.append(Pattern(box.path + "/", "folder"))
    servers_path = dept.path / tools_dir / servers_file
    try:
        box.patterns += [Pattern(f"mcp:{name}", rel(root, servers_path)) for name in _servers(servers_path)]
    except Exception as exc:  # noqa: BLE001
        finding("WARN", f"{rel(root, servers_path)} unreadable ({exc.__class__.__name__}) — "
                        "the department's MCP servers are not counted")
    if dept.prefix:
        box.patterns.append(Pattern(f"skill:{dept.prefix}-*", "prefix"))

    if section is None:
        return box, findings
    box.configured = True
    if not isinstance(section, dict):
        finding("ERROR", f"`{SECTION}` must be a mapping with `{WRITERS}` and `{COUNTED}`")
        return box, findings
    for key in section:
        if key not in (WRITERS, COUNTED):
            finding("ERROR", f"`{SECTION}.{key}` is not a key of the section — it holds `{WRITERS}` and `{COUNTED}`")

    types = set((contract.get("bodies") or {}).keys())
    skills_dir = dept.path / "skills"
    seen: set[str] = set()
    raw_writers = section.get(WRITERS) or []
    if not isinstance(raw_writers, list):
        finding("ERROR", f"`{SECTION}.{WRITERS}` must be a list of writers")
        raw_writers = []
    for item in raw_writers:
        if not isinstance(item, dict):
            finding("ERROR", f"`{SECTION}.{WRITERS}`: {item!r} is not a mapping of `name`, `kind` and `types`")
            continue
        name, kind, wtypes = str(item.get("name") or ""), str(item.get("kind") or ""), item.get("types")
        label = f"`{SECTION}.{WRITERS}` `{name or '?'}`"
        bad = False
        for key in item:
            if key not in ("name", "kind", "types"):
                finding("ERROR", f"{label}: `{key}` is not a field of a writer (name, kind, types)")
        if not name or not (SCRIPT_RE if kind == "script" else NAME_RE).match(name):
            finding("ERROR", f"{label}: `name` must be the writer's name — a script's path from the department")
            bad = True
        if kind not in KINDS:
            finding("ERROR", f"{label}: `kind: {kind or '—'}` — expected one of {', '.join(KINDS)}")
            bad = True
        if not isinstance(wtypes, list) or not wtypes:
            finding("ERROR", f"{label}: `types` must list the entry types it writes")
            wtypes, bad = [], True
        for t in wtypes:
            if str(t) not in types:
                finding("ERROR", f"{label}: `{t}` is not an entry type of the ledger's contract (tools/events/schema.yaml)")
                bad = True
        if name in seen:
            finding("ERROR", f"{label}: listed twice — one row per writer")
            bad = True
        seen.add(name)
        if not bad:
            exists = {
                "skill": (skills_dir / name / "SKILL.md").is_file(),
                "script": not Path(name).is_absolute() and ".." not in Path(name).parts
                          and (dept.path / name).is_file(),
            }[kind]
            if not exists:
                where = {"skill": f"{rel(root, skills_dir)}/{name}/SKILL.md", "script": f"{box.path}/{name}"}[kind]
                finding("ERROR", f"{label}: no such {kind} — looked in {where}")
                bad = True
        if not bad:
            box.writers.append(Writer(name, kind, tuple(str(t) for t in wtypes)))

    raw_counted = section.get(COUNTED) or []
    if not isinstance(raw_counted, list):
        finding("ERROR", f"`{SECTION}.{COUNTED}` must be a list of tools")
        raw_counted = []
    known = {p.text for p in box.patterns}
    for item in raw_counted:
        text = str(item or "").strip()
        label = f"`{SECTION}.{COUNTED}` `{text or '?'}`"
        if not text:
            finding("ERROR", f"{label}: empty")
            continue
        if not PATTERN_RE.match(text):
            parts = Path(text.rstrip("/")).parts
            if ":" in text or text.startswith(("/", "~")) or "\\" in text or ".." in parts:
                finding("ERROR", f"{label}: expected mcp:<server>, cmd:<program>, py:<module>, "
                                 "skill:<name>[*] or a path inside the repository")
                continue
            if not (root / text.rstrip("/")).exists():
                finding("WARN", f"{label}: no such path in the repository — it counts nothing until it exists")
        if text in known:
            finding("WARN", f"{label}: counted already as the department's own — the row adds nothing")
            continue
        known.add(text)
        box.patterns.append(Pattern(text, "box.yaml"))
    return box, findings


def load_all(root: Path, contract: dict | None = None) -> tuple[list[BoxLedger], list[L.Finding]]:
    """Every department's configuration, and every finding about it."""
    contract = contract or L.load_contract()
    found, problems = departments(root)
    findings = [L.Finding("ERROR", None, None, p, TASKS_CONTRACT.as_posix()) for p in problems]
    boxes: list[BoxLedger] = []
    for dept in sorted(found, key=lambda d: d.name):
        box, more = load_box(root, dept, contract)
        boxes.append(box)
        findings += more
    return boxes, findings


def counted_in(data: dict, boxes: list[BoxLedger]) -> list[tuple[str, Pattern]]:
    """(department, the pattern that matched) for every department a workaround counts in."""
    out = []
    for box in boxes:
        hit = box.counts(data)
        if hit is not None:
            out.append((box.name, hit))
    return out


def check(root: Path = L.ROOT, contract: dict | None = None) -> list[L.Finding]:
    return load_all(root, contract)[1]


# ─────────────────────────────── commands ───────────────────────────────

def _pick(boxes: list[BoxLedger], name: str) -> BoxLedger:
    for box in boxes:
        if box.name.lower() == name.lower():
            return box
    raise SystemExit(f"box_ledger: no department `{name}` — departments: {', '.join(b.name for b in boxes) or 'none'}")


def _window(args) -> datetime:
    if getattr(args, "since", None):
        day = datetime.fromisoformat(args.since)
        return (day if day.tzinfo else day.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    return datetime.now(timezone.utc) - timedelta(days=args.days)


def cmd_check(args) -> int:
    root = Path(args.root).resolve()
    boxes, findings = load_all(root)
    for f in findings:
        print(f.render())
    errors = sum(1 for f in findings if f.level == "ERROR")
    configured = sum(1 for b in boxes if b.configured)
    print(f"box ledger: {len(boxes)} departments, {configured} with a `{SECTION}` section — "
          f"{errors} errors, {len(findings) - errors} warnings")
    return 1 if errors else 0


def cmd_show(args) -> int:
    root = Path(args.root).resolve()
    contract = L.load_contract()
    boxes, findings = load_all(root, contract)
    chosen = [_pick(boxes, args.department)] if args.department else boxes
    since = _window(args)
    ledger = L.read_all(root, contract)
    for box in chosen:
        print(f"# {box.name} — {box.path}/box.yaml" + ("" if box.configured else f" (no `{SECTION}` section)"))
        print("\nwriters:")
        for w in box.writers:
            print(f"  {w.kind:<11} {w.name}: {', '.join(w.types)}")
        if not box.writers:
            print("  —")
        print("\nworkarounds counted by:")
        for p in box.patterns:
            print(f"  {p.text}  ({p.source})")
        declared: dict[str, list[str]] = {}
        for w in box.writers:
            for t in w.types:
                declared.setdefault(t, []).append(w.name)
        by_type: dict[str, int] = {}
        for e in ledger.entries:
            if L.ID_RE.match(e.id) and L.id_time(e.id) >= since and box.owns(str(e.data.get("encja") or "")):
                by_type[e.typ] = by_type.get(e.typ, 0) + 1
        print(f"\nentries in the department's entities since {since.date().isoformat()}:")
        for typ, n in sorted(by_type.items(), key=lambda kv: (-kv[1], kv[0])):
            who = ", ".join(declared.get(typ, [])) or "no writer of the department declares it — the foundation's, or one to declare"
            print(f"  {typ}: {n} — {who}")
        if not by_type:
            print("  —")
        print()
    for f in findings:
        if not args.department or f.source.startswith(chosen[0].path):
            print(f.render())
    return 0


def cmd_count(args) -> int:
    root = Path(args.root).resolve()
    contract = L.load_contract()
    boxes, _findings = load_all(root, contract)
    box = _pick(boxes, args.department)
    since = _window(args)
    ledger = L.read_all(root, contract)
    rows = []
    for e in ledger.entries:
        if e.typ != WORKAROUND or not L.ID_RE.match(e.id) or L.id_time(e.id) < since:
            continue
        hit = box.counts(e.data)
        if hit is not None:
            rows.append((e, hit))
    signatures: dict[tuple[str, str], int] = {}
    by_pattern: dict[str, int] = {}
    for e, hit in rows:
        key = (str(e.data.get("rodzaj") or ""), str(e.data.get("cel") or e.data.get("co") or ""))
        signatures[key] = signatures.get(key, 0) + 1
        by_pattern[hit.text] = by_pattern.get(hit.text, 0) + 1
    print(json.dumps({
        "value": len(rows),
        "details": {"department": box.name, "since": since.date().isoformat(), "signatures": len(signatures),
                    "sessions": len({e.data.get("sesja") for e, _ in rows if e.data.get("sesja")}),
                    "by_pattern": by_pattern},
        "items": [{"rodzaj": k[0], "cel": k[1], "entries": n}
                  for k, n in sorted(signatures.items(), key=lambda kv: (-kv[1], kv[0]))[:10]],
    }, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=str(L.ROOT), help="repository root")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("check", parents=[common], help="every department's section against the contract")
    p = sub.add_parser("show", parents=[common], help="the resolved configuration of one department or all")
    p.add_argument("department", nargs="?")
    p.add_argument("--days", type=int, default=30, help="the window of the entries by type (default 30)")
    p = sub.add_parser("count", parents=[common], help="JSON: the workarounds that count in a department's work")
    p.add_argument("department")
    p.add_argument("--days", type=int, default=7, help="the window (default 7)")
    p.add_argument("--since", help="the first day of the window, YYYY-MM-DD (instead of --days)")
    args = ap.parse_args(argv)
    return {"check": cmd_check, "show": cmd_show, "count": cmd_count}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
