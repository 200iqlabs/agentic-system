#!/usr/bin/env python3
"""
Rule store view — the light presentation of every rule store, in Markdown, on stdout.

On top of each record: its state, its content and its exception path. The rest of the
record (scope, anti-scope, source signal, counter) is folded away and appears with --full.
Above each store: the role that covers its home and the people who hold it, from the people
registry — what the agent names when it asks somebody to approve a change of those rules.
The view is generated and never saved by hand; the stores are the only source.

Order, within each store: first the rules raised by hand (`on_top: true`), in the order of the
file; then the rest by counter (`counter`), highest first, ties in the order of the file. So when
the session-start hook's limit cuts a store's view, it cuts the rules least often met — and a
rule whose breaking costs too much to be left to its counter is raised by hand (the company
layer).

Usage:
    tools/py tools/rules/view.py [--full | --compact [--max-chars N] [--index] [--stats | --session]]
                                [--home HOME] [--state STATE] [--id ID ...] [--root ROOT] [FILE ...]

    --full       the whole record under each rule
    --compact    one line per rule — content, id, and a 💡 before a proposal (an accepted rule has no
                 mark) — without the exception path, markup or footer; for the session-start hook, whose output Claude Code cuts to a 2 000-character preview
                 above 10 000 characters
    --max-chars  with --compact: stop before the output would exceed N characters and say how
                 many rules were left out and how to see them, instead of being cut blind
    --index      with --compact and --max-chars: the rules whose content does not fit are still
                 named — one closing line with their ids, a 💡 before a proposal — and the rules
                 shown with their content stop where that line still fits; a store whose ids alone
                 do not fit falls back to the plain cut
    --stats      with --compact: instead of the view, one JSON line saying what that view does —
                 `homes`, `rules` (selected), `shown` (with their content), `cut` (without it),
                 `indexed` (of those, named by id), `chars`, `limit` and `room` (about how
                 many more rules of average length fit before the limit starts cutting). What the
                 linter's check of the hook channel and the heartbeat signal of rules left out of
                 the hook read, so that they count exactly as the hook cuts. It reads no hook input
                 and keeps no state, also beside --session
    --session    with --compact: the session-start hook's form. Reads the hook's input (JSON on
                 stdin, `session_id`, `source`, `transcript_path`) and keeps, per session and
                 store, what this conversation was last shown (`--state-dir`, default `.state/`
                 beside this script, ignored by git). On `resume` it prints only what changed since
                 then — new and changed rules with their content, the ids of rules that no longer
                 bind — or nothing when nothing changed; on any other start, and whenever the state
                 is missing, broken, of another view, or the transcript no longer shows every
                 output it counts on after the last compaction, the whole compact view. A fault of
                 this mode prints the whole view and exits 0: a session start never waits on it
    --home   only the store of this home (repeatable)
    --state  only rules in this state: proposed | accepted | refused | withdrawn (repeatable)
    --id     only these rules (repeatable)
    FILE     render only these files instead of discovering the stores

A withdrawn rule (`state: withdrawn`) is shown in the light and full views as the
trace it is — crossed out, with the day it stopped binding and its successors, or the reason when nothing replaced
it — and never in a compact view unless `--state withdrawn` or `--id` asks for it: the compact view is what the
session-start hooks, the roles and the transcript review are handed. `--session` counts it among the rules that
stopped binding.

The archive beside a store (`rules.archive.yaml`, README.md next to this file, "The archive") — the records of a home
that stopped binding — is read by `--id` alone, outside `--compact`: a rule asked for by id that a store does not hold
is looked up in that store's archive and shown below the store's own, under a line that says it comes from the
archive and binds no more — withdrawn, with the day and its successors, or refused, a proposal the person did not
accept. No other view reads an archive: not a home's (`--home`), not the compact one, `--session` or `--stats` — what
the session-start hooks, the roles and the linter are handed is the same with an archive and without it.

Why `--session` (the task on stage 2 of the rules core budget): Claude
Code runs the session-start hooks again at every resume and adds an output to the conversation when
its text differs from the one it added last — and the view's text changes whenever a rule is added
or a counter moves, so a resume used to paste the whole view again next to the one already there
(the foundation view differed between a start and its resume in 39 of 44 measured pairs). The
conversation still holds what it was shown, so a resume needs only the difference. The state of
what was shown is trusted only when the transcript proves it: every output the state counts on must
stand on the conversation's active chain — walked back from its newest entry through
`parentUuid` — after the last `compact_boundary`. A rewound branch, a compaction the hook did not
see, an output the harness never added: each makes the proof fail, and the hook prints the whole
view, which is never wrong, only longer.

A view asking only for the homes that bind in every session — the foundation and the company,
what the session-start hooks ask for — reads their stores at their fixed paths instead of
walking the repository; the walk took most of the hook's time and ran past its limit when many
sessions started at once (measured 08.10, the task on the rules core budget). A fixed
path that is missing or holds another home sends the view back to discovery.

Exit code: 0. Validation is validate.py's job; a store with errors is still rendered,
marked with a warning, because the person reading it is usually the one who fixes it. The errors
it does not render around are the old shapes of a home's name — the root store's (`fundament`, now
`foundation`) and the store of good practices' (`tworzenie-nowych-elementow`, now
`element-building`): the view then prints nothing, says so on stderr with the migration
command, and exits 2 — an empty view would read as "no rules".
"""

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from store import (ALWAYS_BINDING, COMPANY_HOME, REFUSED, ROOT_HOME, STATES, WITHDRAWN, StoreShapeError, archive_path,
                   default_root, load_all, load_archive, refuse_old_home, refuse_old_home_name)

# The homes whose stores bind in every session sit at fixed paths, in the order they apply.
FIXED_HOMES = dict(zip((ROOT_HOME, COMPANY_HOME), ALWAYS_BINDING))

STATE_ICON = {"accepted": "✅", "proposed": "💡", "refused": "✖️", WITHDRAWN: "⏹️"}
SIGNAL_LABEL = {
    "rules-core": "rdzeń reguł",
    "decision": "decyzja",
    "operator-correction": "poprawka operatora",
    "incident": "incydent",
    "measurement": "pomiar",
    "element-catalogue": "katalog elementów",
    "audit-method": "metoda audytu",
}


def plural(n: int, one: str, few: str, many: str) -> str:
    if n == 1:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


def flat(value) -> str:
    if value is None:
        return "(brak)"
    return " ".join(str(value).split()) or "(brak)"


def ordered(rules: list[dict]) -> list[dict]:
    """Rules in the order every view shows them: raised by hand first, in the order of the file;
    then by counter, highest first; ties keep the order of the file (the sort is stable)."""
    def counter(rule: dict) -> int:
        value = rule.get("counter")
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    return sorted(rules, key=lambda r: (0, 0) if r.get("on_top") is True else (1, -counter(r)))


def ids_text(value) -> str:
    """A list of rule ids as the view writes them: `a`, `b`."""
    return ", ".join(f"`{v}`" for v in value) if isinstance(value, list) else flat(value)


def withdrawal(rule: dict) -> str:
    """What a withdrawn rule says about itself: since when, and its successors — or why nothing replaced it."""
    successors = rule.get("replaced_by")
    if isinstance(successors, list) and successors:
        after = f"zastąpiona przez: {ids_text(successors)}"
    else:
        after = f"bez następcy: {flat(rule.get('withdrawn_reason'))}"
    return f"wycofana {flat(rule.get('withdrawn_on'))}, {after}"


REFUSAL = "odrzucona: propozycja, której osoba nie przyjęła"


def render_rule(rule: dict, full: bool, archived: bool = False) -> list[str]:
    """A rule in the light (or, with `full`, the full) view; `archived` — read from the archive beside its store,
    where a refused rule also says in words what it is."""
    state = rule.get("state")
    icon = STATE_ICON.get(state, "⚠️")
    rid = rule.get("id", "?")
    content = flat(rule.get("content"))
    refusal = archived and state == REFUSED
    if state == "refused" and not full:
        return [f"- {icon} ~~{content}~~ `{rid}`" + (f" — {REFUSAL}" if refusal else "")]
    if state == WITHDRAWN and not full:
        return [f"- {icon} ~~{content}~~ `{rid}` — {withdrawal(rule)}"]
    lines = [f"- {icon} **{content}** `{rid}`",
             f"  - ↪️ {flat(rule.get('exception_path'))}"]
    if full:
        signal = rule.get("source_signal") if isinstance(rule.get("source_signal"), dict) else {}
        kind = SIGNAL_LABEL.get(signal.get("kind"), flat(signal.get("kind")))
        count = rule.get("counter")
        last = f" · ostatnio: {flat(signal.get('last'))}" if signal.get("last") else ""
        lines += [
            *([f"  - {icon} {REFUSAL.capitalize()}"] if refusal else []),
            *([f"  - ⏹️ {withdrawal(rule).capitalize()}"] if state == WITHDRAWN else []),
            *([f"  - 🔀 Zastępuje: {ids_text(rule.get('replaces'))}"] if rule.get("replaces") else []),
            *(["  - ⬆️ Na górze widoku — podniesiona ręcznie, ponad licznik"] if rule.get("on_top") is True else []),
            f"  - 🎯 Obowiązuje: {flat(rule.get('scope'))}",
            f"  - 🚫 Nie obowiązuje: {flat(rule.get('anti_scope'))}",
            f"  - 📡 Skąd ({kind}): {flat(signal.get('source'))}{last} · 🔁 {count}×",
        ]
    return lines


def covering(store) -> str:
    """The covering role of a store with the people holding it: `CTO / Product (alice)`."""
    role = flat(store.header.get("covering_role"))
    people = ", ".join(store.covering_people)
    return f"{role} ({people})" if people else role


@dataclass
class Compact:
    text: str
    homes: list[str]
    total: int              # rules the filters select
    shown: int              # rules that made it into the text with their content
    room: int | None        # with a limit and nothing cut: about how many more average rules fit
    indexed: int = 0        # rules named by id only, in the closing index line (--index)
    lines: dict = field(default_factory=dict)   # "home/id" -> the rule's compact line, every selected rule
    full: list = field(default_factory=list)    # keys shown with their content
    named: list = field(default_factory=list)   # keys named by id only


def fixed_paths(root: Path, homes: list[str]) -> list[Path] | None:
    """The stores of the asked homes when every one of them sits at a fixed path that exists,
    in the order discovery would give; None sends the view to discovery."""
    if not homes or any(home not in FIXED_HOMES for home in homes):
        return None
    paths = [root / rel for home, rel in FIXED_HOMES.items() if home in homes]
    return paths if all(path.is_file() for path in paths) else None


def load_homes(root: Path, files: list[Path], homes: list[str]):
    """The stores the view renders: the given files, the fixed paths of the asked homes, or
    every discovered store — filtered to the asked homes."""
    fixed = None if files else fixed_paths(root, homes)
    stores, _ = load_all(root, files or fixed)
    refuse_old_home(stores)          # a store still named by an old home (`fundament`, `tworzenie-nowych-elementow`) is not read as if it were new
    if homes:
        stores = [s for s in stores if s.home in homes]
        if fixed and len(stores) != len(set(homes)):  # a fixed path no longer holds its home
            loaded, _ = load_all(root)
            refuse_old_home(loaded)
            stores = [s for s in loaded if s.home in homes]
        refuse_old_home_name(homes, stores)   # `--home fundament` (or the other old name) on a migrated store: not an empty view
    return stores


def cut_line(left: int, home: str) -> str:
    return (f"- … i {plural(left, 'reguła', 'reguły', 'reguł')} więcej — nie zmieściły się w limicie "
            f"wyjścia hooka: `tools/py tools/rules/view.py --home {home}`")


def render_compact(stores, wanted, max_chars: int | None) -> str:
    """One line per rule, no exception path; never longer than max_chars when it is set."""
    return compact(stores, wanted, max_chars).text


def mark_of(rule: dict) -> str:
    """What stands before a rule in the compact view: nothing for an accepted one, the state's icon otherwise."""
    return "" if rule.get("state") == "accepted" else STATE_ICON.get(rule.get("state"), "⚠️") + " "


def rule_line(rule: dict) -> str:
    """A rule's line in the compact view: its content, then its id."""
    return f"- {mark_of(rule)}{flat(rule.get('content'))} `{rule.get('id', '?')}`"


def key_of(store, rule: dict) -> str:
    """A rule's key across stores — ids are unique within a home only."""
    return f"{store.home}/{rule.get('id', '?')}"


def index_lines(rest, multi: bool) -> list[str]:
    """The closing lines that name, by id, the rules whose content did not fit — one line per store."""
    out: list[str] = []
    by_home: dict[str, list[dict]] = {}
    for store, rule in rest:
        by_home.setdefault(store.home, []).append(rule)
    for home, rules in by_home.items():
        where = f", magazyn {home}" if multi else ""
        ids = ", ".join(f"{mark_of(r).strip()}`{r.get('id', '?')}`" for r in rules)
        out.append(f"- Bez treści, tylko nazwą{where} — {plural(len(rules), 'reguła', 'reguły', 'reguł')} "
                   f"(treść: `tools/py tools/rules/view.py --id <id>`): {ids}")
    return out


def compact(stores, wanted, max_chars: int | None, index: bool = False) -> Compact:
    """The compact view and what it did at the limit: how many rules it showed of how many.

    With `index` and a limit, the rules whose content does not fit are named by id in closing lines, and the
    rules shown with their content stop where those lines still fit; when even the ids alone exceed the limit,
    the view falls back to the plain cut, which ends with a line counting what it left out."""
    shown = [(s, r) for s in stores for r in ordered(s.rules) if wanted(r)]
    multi = len(stores) > 1
    homes = ", ".join(s.home for s in stores)
    roles = "; ".join(f"{s.home} — {covering(s)}" if multi else covering(s) for s in stores)
    head = [
        f"Reguły, magazyn {homes}: {plural(len(shown), 'reguła', 'reguły', 'reguł')}; wiążą przyjęte i 💡 propozycje. "
        "Ścieżka wyjątku i pełny rekord: `tools/py tools/rules/view.py --id <id>` (z `--full` — cały). "
        f"Zatwierdza każdy, odpowiedzieć powinna rola obejmująca: {roles}.",
        "",
    ]
    lines = {key_of(s, r): rule_line(r) for s, r in shown}
    if index and max_chars is not None:
        indexed = _indexed(head, shown, multi, max_chars, lines, [s.home for s in stores])
        if indexed is not None:
            return indexed
    tail: list[str] = []
    body: list[str] = []
    current_home = None
    count = 0
    rule_chars = 0
    for position, (store, rule) in enumerate(shown):
        entry = []
        if multi and store.home != current_home:
            entry = [f"## 🏠 {store.home} — `{store.rel}`"]
        entry.append(lines[key_of(store, rule)])
        cut_note = [cut_line(len(shown) - position, store.home)]
        candidate = "\n".join(head + body + entry + cut_note + tail)
        if max_chars is not None and len(candidate) + 1 > max_chars:  # + the closing newline
            body += cut_note
            break
        body += entry
        count += 1
        rule_chars += sum(len(line) + 1 for line in entry)
        current_home = store.home
    text = "\n".join(head + body + tail) + "\n"
    room = None
    if max_chars is not None and count == len(shown) and count:
        # one more rule fits while the view, that rule and the line naming a cut stay under the limit
        free = max_chars - len(text) - len(cut_line(1, current_home)) - 1
        room = max(0, free // -(-rule_chars // count))
    return Compact(text, [s.home for s in stores], len(shown), count, room,
                   lines=lines, full=[key_of(s, r) for s, r in shown[:count]])


def _indexed(head: list[str], shown, multi: bool, max_chars: int, lines: dict, homes: list[str]) -> Compact | None:
    """The compact view with closing index lines, or None when even the ids alone do not fit."""

    def build(count: int) -> str:
        body: list[str] = []
        current_home = None
        for store, rule in shown[:count]:
            if multi and store.home != current_home:
                body.append(f"## 🏠 {store.home} — `{store.rel}`")
                current_home = store.home
            body.append(lines[key_of(store, rule)])
        return "\n".join(head + body + index_lines(shown[count:], multi)) + "\n"

    if len(build(0)) > max_chars:
        return None
    count, text = 0, build(0)
    # A rule moved from the index into the content costs more than it saves, so the length only grows with
    # the count: the first count that does not fit ends the search.
    while count < len(shown):
        candidate = build(count + 1)
        if len(candidate) > max_chars:
            break
        count, text = count + 1, candidate
    room = None
    if count == len(shown) and count:
        # nothing left for an index: the same estimate as the plain view's
        rule_chars = sum(len(lines[key_of(s, r)]) + 1 for s, r in shown)
        free = max_chars - len(text) - len(cut_line(1, shown[-1][0].home)) - 1
        room = max(0, free // -(-rule_chars // count))
    rest = shown[count:]
    return Compact(text, homes, len(shown), count, room, indexed=len(rest), lines=lines,
                   full=[key_of(s, r) for s, r in shown[:count]], named=[key_of(s, r) for s, r in rest])


# --- the session-start hook's form: what this conversation was last shown -------------------------------------

STATE_VERSION = 1
DEFAULT_STATE_DIR = Path(__file__).resolve().parent / ".state"
STATE_KEEP_SECONDS = 7 * 24 * 3600
PLAIN_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")   # a session id names a file: only a plain one is used
INPUT_SECONDS = 2.0          # a hook's input is there at once; a stdin silent this long is not a hook's
INPUT_CAP = 1 << 20
TRANSCRIPT_CAP = 256 << 20   # a transcript larger than this is not read: the whole view instead
UUID_KEY = b'"uuid":"'
PARENT = re.compile(rb'^\{"parentUuid":(?:null|"([^"]+)")')
UUID = re.compile(rb'"uuid":"([^"]+)"')


def digest(text: str) -> str:
    """One spelling of an output, for comparing it with the transcript: the harness keeps a hook's stdout with
    the line ends it was written with (CRLF from a Windows text stream) and without the closing newline."""
    return hashlib.sha256(text.replace("\r\n", "\n").strip().encode("utf-8")).hexdigest()


def hook_input(timeout: float = INPUT_SECONDS) -> dict:
    """The hook's input, JSON on stdin — or {} when there is none to read: a terminal, a stdin that never ends
    (the linter's channel check and the heartbeat run the hook's command with one), or anything not JSON.
    Read on a thread with a deadline, from the raw descriptor, so a silent stdin never holds the view back."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return {}
    chunks: list[bytes] = []
    done = threading.Event()

    def pump() -> None:
        size = 0
        try:
            while size < INPUT_CAP:
                block = os.read(fd, 65536)
                if not block:
                    break
                chunks.append(block)
                size += len(block)
        except OSError:
            pass
        finally:
            done.set()

    threading.Thread(target=pump, daemon=True).start()
    if not done.wait(timeout):
        return {}
    try:
        event = json.loads(b"".join(chunks).decode("utf-8", errors="replace") or "{}")
    except ValueError:
        return {}
    return event if isinstance(event, dict) else {}


def outputs_in_context(transcript: Path) -> set[str] | None:
    """The digests of the session-start hook outputs the conversation holds now, or None when the transcript
    cannot say.

    The conversation is the chain of entries walked back from the newest one through `parentUuid`, up to the
    last `compact_boundary` — what a compaction left behind is a summary, not the outputs. Walking the chain,
    not the file, keeps out a branch the person rewound away from. Most lines are read for their two ids only:
    `parentUuid` opens every entry of the conversation, and a line with exactly one `"uuid":"` holds no other
    (an escaped one inside a string never matches); a line with more, an attachment and a boundary are parsed."""
    try:
        if transcript.stat().st_size > TRANSCRIPT_CAP:
            return None
        data = transcript.read_bytes()
    except OSError:
        return None
    entries: dict[str, tuple[str | None, bool, str | None]] = {}
    newest = None
    for raw in data.split(b"\n"):
        if UUID_KEY not in raw:
            continue
        parent_match = PARENT.match(raw)
        if (parent_match and raw.count(UUID_KEY) == 1 and b'"attachment"' not in raw
                and b'"compact_boundary"' not in raw):
            uuid = UUID.search(raw).group(1).decode("utf-8", errors="replace")
            parent = parent_match.group(1).decode("utf-8", errors="replace") if parent_match.group(1) else None
            entries[uuid] = (parent, False, None)
            if b'"isSidechain":true' not in raw:
                newest = uuid
            continue
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(line, dict) or not isinstance(line.get("uuid"), str):
            continue
        boundary = line.get("type") == "system" and line.get("subtype") == "compact_boundary"
        held = None
        attachment = line.get("attachment") if line.get("type") == "attachment" else None
        if (isinstance(attachment, dict) and attachment.get("type") == "hook_success"
                and str(attachment.get("hookEvent") or "") == "SessionStart" and isinstance(attachment.get("content"), str)):
            held = digest(attachment["content"])
        parent = line.get("parentUuid") if isinstance(line.get("parentUuid"), str) else None
        entries[line["uuid"]] = (parent, boundary, held)
        if line.get("isSidechain") is not True:
            newest = line["uuid"]
    found: set[str] = set()
    walked: set[str] = set()
    current = newest
    while current is not None and current in entries and current not in walked:
        walked.add(current)
        parent, boundary, held = entries[current]
        if boundary:
            break
        if held:
            found.add(held)
        current = parent
    return found


def state_path(folder: Path, session: str, homes: list[str]) -> Path:
    """One state file per session and per view of a store: the two hooks of the start keep theirs apart."""
    key = re.sub(r"[^A-Za-z0-9_-]", "_", "+".join(homes)) or "all"
    return folder / f"{session}--{key}.json"


def load_state(path: Path) -> dict | None:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) and state.get("version") == STATE_VERSION else None


def save_state(path: Path, state: dict) -> None:
    """Written whole or not at all — a temporary file of this process, then one rename — so a session reading
    it while another writes never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def prune(folder: Path, keep: Path) -> None:
    """Remove the state of conversations untouched for a week."""
    cutoff = time.time() - STATE_KEEP_SECONDS
    for path in folder.glob("*.json"):
        try:
            if path != keep and path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def fingerprint(args) -> str:
    """What makes two views the same view: a state kept for another filter or limit is not this view's."""
    shape = {"version": STATE_VERSION, "homes": sorted(args.home), "states": sorted(args.state),
             "ids": sorted(args.ids), "max_chars": args.max_chars, "index": bool(args.index),
             "files": sorted(str(p) for p in args.files)}
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def shown_state(view: Compact, session: str, transcript: str, params: str, text: str) -> dict:
    """The state after the whole view: every selected rule known by the digest of its line, the ones in the text
    seen with their content or by name."""
    seen = {key: "full" for key in view.full}
    seen.update({key: "name" for key in view.named})
    return {"version": STATE_VERSION, "params": params, "session": session, "transcript": transcript,
            "at": time.time(), "known": {key: digest(line) for key, line in view.lines.items()},
            "seen": seen, "outputs": [digest(text)]}


def changes_text(view: Compact, since: float, show: list[str], gone: list[str]) -> str:
    """What a resume prints: the rules new or changed since the last view, with their content, and the ids of
    the ones that no longer bind — under one line saying that the earlier view still holds for the rest."""
    stamp = datetime.fromtimestamp(since).strftime("%d.%m %H:%M:%S")
    homes = ", ".join(view.homes)
    parts = []
    if show:
        parts.append(f"nowe albo zmienione: {len(show)}")
    if gone:
        parts.append(f"przestały wiązać: {len(gone)}")
    head = [f"Reguły, magazyn {homes} — zmiany od widoku z {stamp}, który jest wcześniej w tej rozmowie i dalej "
            f"wiąże poza tym, co tu ({'; '.join(parts)}); teraz {plural(view.total, 'reguła', 'reguły', 'reguł')}. "
            "Ścieżka wyjątku i pełny rekord: `tools/py tools/rules/view.py --id <id>`.", ""]
    multi = len(view.homes) > 1
    body: list[str] = []
    current = None
    for key in show:
        home = key.split("/", 1)[0]
        if multi and home != current:
            body.append(f"## 🏠 {home}")
            current = home
        body.append(view.lines[key])
    if gone:
        ids = ", ".join(f"`{key.split('/', 1)[1]}`" if not multi else f"`{key}`" for key in gone)
        body.append(f"- Przestały wiązać — odrzucone, wycofane albo usunięte z magazynu: {ids}")
    return "\n".join(head + body) + "\n"


def session_output(view: Compact, event: dict, args, folder: Path) -> tuple[str, dict | None, Path | None]:
    """The text the session-start hook prints, and the state to keep after it (None: keep nothing new).

    The whole view on every start but a resume, and on a resume whose state cannot be trusted; the changes, or
    nothing, on a resume whose state the transcript proves."""
    session = str(event.get("session_id") or "")
    transcript = str(event.get("transcript_path") or "")
    if not PLAIN_ID.fullmatch(session):
        return view.text, None, None
    path = state_path(folder, session, view.homes)
    params = fingerprint(args)
    whole = (view.text, shown_state(view, session, transcript, params, view.text), path)
    if event.get("source") != "resume" or not transcript:
        return whole
    state = load_state(path)
    if state is None or state.get("params") != params or state.get("transcript") != transcript:
        return whole
    known, seen, outputs = state.get("known"), state.get("seen"), state.get("outputs")
    if (not isinstance(known, dict) or not isinstance(seen, dict) or not isinstance(outputs, list) or not outputs
            or not isinstance(state.get("at"), (int, float))):
        return whole
    held = outputs_in_context(Path(transcript))
    if held is None or any(output not in held for output in outputs):
        return whole
    show = [key for key, line in view.lines.items()
            if key not in known or (seen.get(key) == "full" and known[key] != digest(line))]
    gone = [key for key in known if key not in view.lines and key in seen]
    if not show and not gone:
        return "", None, None
    text = changes_text(view, state["at"], show, gone)
    if (args.max_chars is not None and len(text) > args.max_chars) or len(text) >= len(view.text):
        return whole
    after = {key: value for key, value in seen.items() if key in view.lines}
    after.update({key: "full" for key in show})
    state.update(at=time.time(), known={key: digest(line) for key, line in view.lines.items()}, seen=after,
                 outputs=[*outputs, digest(text)])
    return text, state, path


def emit_session(view: Compact, args) -> int:
    """Print the session-start hook's form and keep its state; a fault prints the whole view, and exit is 0."""
    try:
        text, state, path = session_output(view, hook_input(), args, args.state_dir or DEFAULT_STATE_DIR)
    except Exception:  # noqa: BLE001 — a session start never waits on the state of the view
        text, state, path = view.text, None, None
    if text:
        sys.stdout.buffer.write(text.encode("utf-8"))   # LF as written: the transcript keeps what the hook printed
        sys.stdout.buffer.flush()
    if state is not None and path is not None:
        try:
            fresh = not path.exists()
            save_state(path, state)
            if fresh:
                prune(path.parent, path)
        except Exception:  # noqa: BLE001 — a state not kept costs a longer view at the next resume, nothing more
            pass
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Render the light view of every rule store.")
    parser.add_argument("files", nargs="*", type=Path, help="render only these files")
    view_kind = parser.add_mutually_exclusive_group()
    view_kind.add_argument("--full", action="store_true", help="show the whole record")
    view_kind.add_argument("--compact", action="store_true", help="one line per rule, no exception path")
    parser.add_argument("--max-chars", type=int, default=None,
                        help="with --compact: never print more than this many characters")
    parser.add_argument("--index", action="store_true",
                        help="with --compact and --max-chars: name by id the rules whose content does not fit")
    parser.add_argument("--stats", action="store_true",
                        help="with --compact: print what the view does at its limit, as one JSON line")
    parser.add_argument("--session", action="store_true",
                        help="with --compact: the session-start hook's form — on a resume only what changed")
    parser.add_argument("--state-dir", type=Path, default=None,
                        help="with --session: where the state of each session's view is kept")
    parser.add_argument("--home", action="append", default=[], help="only this home (repeatable)")
    parser.add_argument("--state", action="append", default=[], choices=STATES,
                        help="only rules in this state (repeatable)")
    parser.add_argument("--id", action="append", default=[], dest="ids", help="only this rule (repeatable)")
    parser.add_argument("--root", type=Path, default=None, help="repository root")
    args = parser.parse_args()
    if args.stats and not args.compact:
        parser.error("--stats describes the compact view: add --compact")
    if (args.index or args.session) and not args.compact:
        parser.error("--index and --session shape the compact view: add --compact")
    root = (args.root or default_root()).resolve()

    try:
        stores = load_homes(root, [p.resolve() for p in args.files], args.home)
    except StoreShapeError as err:
        sys.stderr.write(f"view.py: {err}\n")
        return 2

    def wanted(rule: dict) -> bool:
        if args.compact and rule.get("state") == WITHDRAWN and WITHDRAWN not in args.state and not args.ids:
            return False   # a withdrawn rule never reaches a compact view unasked: it no longer binds
        return ((not args.state or rule.get("state") in args.state)
                and (not args.ids or rule.get("id") in args.ids))

    if args.compact:
        view = compact(stores, wanted, args.max_chars, index=args.index)
        if args.stats:
            sys.stdout.write(json.dumps({
                "homes": view.homes, "rules": view.total, "shown": view.shown, "cut": view.total - view.shown,
                "indexed": view.indexed, "chars": len(view.text), "limit": args.max_chars, "room": view.room,
            }, ensure_ascii=False) + "\n")
        elif args.session:
            return emit_session(view, args)
        else:
            sys.stdout.write(view.text)
        return 0

    def from_archive(store):
        """With `--id`, outside the compact view: the asked-for rules this store does not hold, read from the archive
        beside it — (the archive, its rules shown) or (None, []). No other view opens an archive."""
        held = {r.get("id") for r in store.rules}
        path = archive_path(store.path)
        if not args.ids or set(args.ids) <= held or not path.is_file():
            return None, []
        archive = load_archive(path, store.root)
        return archive, [r for r in ordered(archive.rules) if wanted(r) and r.get("id") not in held]

    found = [from_archive(s) for s in stores]
    archived = [r for _, rules in found for r in rules]
    total = sum(len(s.rules) for s in stores)
    counts = {state: sum(s.count(state) for s in stores) for state in STATES}
    # The withdrawn state is named only where a store (or a rule read from an archive) holds one, so a view of stores
    # without it reads as before.
    withdrawn = counts[WITHDRAWN] > 0 or any(r.get("state") == WITHDRAWN for r in archived)
    out = [
        "# Reguły — widok lekki",
        "",
        f"{plural(len(stores), 'magazyn', 'magazyny', 'magazynów')} · "
        f"{plural(total, 'reguła', 'reguły', 'reguł')} · "
        f"✅ {plural(counts['accepted'], 'przyjęta', 'przyjęte', 'przyjętych')} · "
        f"💡 {plural(counts['proposed'], 'propozycja', 'propozycje', 'propozycji')} · "
        f"✖️ {plural(counts['refused'], 'odrzucona', 'odrzucone', 'odrzuconych')}"
        + (f" · ⏹️ {plural(counts[WITHDRAWN], 'wycofana', 'wycofane', 'wycofanych')}" if withdrawn else "")
        + (f" · 📁 z archiwum: {plural(len(archived), 'reguła', 'reguły', 'reguł')}" if archived else ""),
        "",
        "✅ przyjęta · 💡 propozycja · ✖️ odrzucona" + (" · ⏹️ wycofana" if withdrawn else "")
        + " · ↪️ co zrobić, gdy przypadek nie pasuje do reguły"
        + (" · ⬆️ podniesiona ręcznie na górę · 🎯 gdzie obowiązuje · 🚫 gdzie nie · 📡 skąd reguła · 🔁 ile razy sygnał się powtórzył"
           + (" · 🔀 którą wycofaną zastępuje" if withdrawn else "")
           if args.full else ""),
    ]
    if not args.full:
        out += ["", "Pełny rekord pod każdą regułą: `tools/py tools/rules/view.py --full`"]
    filters = [f"dom {', '.join(args.home)}" if args.home else "",
               f"stan {', '.join(args.state)}" if args.state else "",
               f"id {', '.join(args.ids)}" if args.ids else ""]
    if any(filters):
        out += ["", f"Filtr: {' · '.join(f for f in filters if f)}"]

    for s, (archive, from_it) in zip(stores, found):
        shown = [r for r in ordered(s.rules) if wanted(r)]
        if not shown and not from_it and (args.state or args.ids):
            continue
        out += ["", f"## 🏠 {s.home} — `{s.rel}`", ""]
        out.append(f"{plural(len(s.rules), 'reguła', 'reguły', 'reguł')}: "
                   f"✅ {s.count('accepted')} · 💡 {s.count('proposed')} · ✖️ {s.count('refused')}"
                   + (f" · ⏹️ {s.count(WITHDRAWN)}" if s.count(WITHDRAWN) else "")
                   + f" · zmianę może zatwierdzić każdy, odpowiedzieć powinna rola: *{covering(s)}*")
        if s.header.get("target_home"):
            out += ["", f"📦 Poza domem docelowym: {flat(s.header['target_home'])}"]
        if args.full and s.header.get("description"):
            out += ["", f"*{flat(s.header['description'])}*"]
        if s.errors:
            out += ["", f"⚠️ Magazyn ma {plural(len(s.errors), 'błąd', 'błędy', 'błędów')} — "
                    "`tools/py tools/rules/validate.py`"]
        out.append("")
        if not shown and not from_it:
            out.append("*(pusty)*")
        for rule in shown:
            out += render_rule(rule, args.full)
        if from_it:
            out += [*([""] if shown else []),
                    f"📁 Z archiwum `{archive.rel}` — te reguły już nie wiążą: wycofane albo odrzucone", ""]
            if archive.errors:
                out += [f"⚠️ Archiwum ma {plural(len(archive.errors), 'błąd', 'błędy', 'błędów')} — "
                        "`tools/py tools/rules/validate.py`", ""]
            for rule in from_it:
                out += render_rule(rule, args.full, archived=True)

    out += ["", "*Widok generowany przez `tools/rules/view.py` z magazynów reguł — nie edytuj ręcznie.*"]
    sys.stdout.write("\n".join(out) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
