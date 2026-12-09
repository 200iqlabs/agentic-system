"""The guard against hand-written decision registers outside `decisions/`.

A decision has one home: its file in `<entity>/decisions/`; an entity's list of decisions is the generated view
`<entity>/data/rejestr-decyzji.md` (README.md beside this file). Since 15.10 a new decision exists only as a file
, so a list of decisions kept by hand anywhere else is the thing this module finds — and the registers that
were there on 15.10 stay as history, listed in the baseline `known-registers.yaml`, and move to files one decision
at a time, when work rests on one (the company's rule `decyzja-ze-starego-spisu-do-pliku-przy-okazji`).

    tools/py tools/decisions/registers.py lint        # the linter's external check `decision-registers`
    tools/py tools/decisions/registers.py staged      # the pre-commit hook's warning: what the commit adds
    tools/py tools/decisions/registers.py scan [--zones all] [--json FILE]
    tools/py tools/decisions/registers.py baseline [--write] [--accept PATH …]

`lint` — a register the baseline does not list is an ERROR, and so is a listed one that holds more entries than the
baseline records; a listed path where no register stands any more is a WARN to drop it (`baseline --write`). `staged`
compares each Markdown file the commit holds with its version in HEAD (renames followed) and names every register the
commit adds or grows; exit 1 when it found one — the hook shows it as a warning and never halts. `baseline --write`
rewrites the baseline from the tree: it lowers counts and drops what is gone, but takes a new path or a higher count
only for the paths named with `--accept` — accepting a register is a decision a person makes, never a side effect.

Detection (one file's text → findings, read without judgement):
  - strong (`strong`) — a register: a table whose header has a decision column next to a date or author column (or an
    id and a reason), a section whose heading names a register ("Key Decisions", "Decyzje podjęte na spotkaniu",
    "Decyzje operatora", a bare "Decyzje") with at least two entries, or a weaker one in a file named for decisions
    under `data/`, `deliverables/` or `meetings/`. The guard acts on these.
  - weak (`weak`) — a table of resolutions without a date or author, a heading naming one decision; report only.
Never counted: fenced code, front matter, generated regions (`<!-- NAME:START -->`) and generated files, entries that
only link a decision file, a view or a number of the series (an index of links is not a register), sections of
questions and proposals, tables of options, verdict columns of one or two words.

Scope of the first phase: `tasks/` and `outputs/` stay out; so do the places where a list of
decisions describes the mechanism (`tools/`, `skills/`, `extensions/`, `template/`), generated and laid-aside
material and the decision folders themselves — `excluded()` says why for each path.
"""
from __future__ import annotations

import argparse
import fnmatch
import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASELINE = HERE / "known-registers.yaml"
CHECK = "decision-registers"
TASK = "LABS-855"

# --- scope ----------------------------------------------------------------------------------------

# Out of scope by place — the reason is the finding's absence, so each one says why.
EXCLUDED_PREFIXES = {
    "sessions/": "rejestr sesji — generowany",
    "events/": "dziennik zdarzeń — generowany",
    "graft/": "graf kodu",
    ".claude/": "dowiązania i komendy harnessu — opis mechanizmu",
    ".github/": "dowiązania",
    ".cursor/": "dowiązania",
    ".agents/": "dowiązania",
    "openspec/": "projekty zmian — sekcja Decisions to wybór techniczny w zmianie",
    "template/": "szablon — opis mechanizmu",
    "inbox/": "surowiec poza gitem",
    "scratch/": "brudnopis poza gitem",
    "lessons/": "banki lekcji",
    "registry/decisions/": "indeks serii — generowany",
}
# Out of scope by a folder anywhere in the path.
EXCLUDED_SEGMENTS = {
    "decisions": "dom decyzji",
    "archive": "materiał odłożony — nie czyta się",
    "_archive": "materiał odłożony — nie czyta się",
    "communication": "korespondencja — nie czyta się",
    "output": "artefakty zapieczętowane",
    "node_modules": "zależności",
    "tools": "dokumentacja narzędzia — opis mechanizmu",
    "skills": "dokumentacja skilla — opis mechanizmu",
    "agents": "pliki ról",
    "extensions": "rozszerzenia skilli — opis mechanizmu",
}
# Zones the first phase leaves out; `scan --zones all` reports them too.
OPTIONAL_ZONES = {
    "tasks": re.compile(r"(^|/)tasks/"),
    "outputs": re.compile(r"^outputs/"),
}
DEFAULT_ZONES: tuple[str, ...] = ()
# A file of questions, a template or a request for approval holds decisions to take, not taken ones.
QUESTION_FILE = re.compile(r"(?i)template|szablon|do-rozstrzygni|do-decyzji|pytania|prosba-o|problemy-do")


def excluded(path: str, zones=DEFAULT_ZONES, root: Path = ROOT) -> str | None:
    """Why a path is out of scope, or None when the detector reads it."""
    p = path.replace("\\", "/")
    if not p.endswith(".md"):
        return "nie Markdown"
    for prefix, why in EXCLUDED_PREFIXES.items():
        if p.startswith(prefix):
            return why
    for seg in p.split("/")[:-1]:
        if seg in EXCLUDED_SEGMENTS:
            return EXCLUDED_SEGMENTS[seg]
    for zone, rx in OPTIONAL_ZONES.items():
        if rx.search(p) and zone not in zones:
            return f"strefa `{zone}` poza zakresem fazy 1"
    if any(fnmatch.fnmatch(p, pat) for pat in _generated_patterns(str(root))):
        return "plik generowany (linguist-generated)"
    base = p.rsplit("/", 1)[-1]
    if base in ("_index.md", "catalog.md"):
        return "mapa plików, nie spis"
    if QUESTION_FILE.search(base):
        return "plik pytań, wzór albo prośba o zatwierdzenie"
    return None


@functools.lru_cache(maxsize=4)
def _generated_patterns(root: str) -> tuple[str, ...]:
    try:
        lines = (Path(root) / ".gitattributes").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    out = []
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and not line.lstrip().startswith("#") and "linguist-generated=true" in parts[1:]:
            out.append(parts[0].lstrip("/"))
    return tuple(out)


# A decision id of either shape: `D<n>` of the series, or `<entity prefix>-D<NNNN>` drawn — a copy of
# DRAWN_DECISION_SHAPE (decisions.py beside this file); tests/test_decisions.py holds the copies to it. The drawn one
# comes first, so a drawn id is read whole and never as its bare `D<NNNN>` tail.
DECISION_ID = r"(?:[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\d{4}|D\d+)"


@functools.lru_cache(maxsize=4)
def series_ids(root: str) -> frozenset[str]:
    """Ids of decisions that have a file — numbers of the D series and drawn ids — from the generated series register."""
    try:
        text = (Path(root) / "registry/decisions/_index.md").read_text(encoding="utf-8")
    except OSError:
        return frozenset()
    return frozenset(re.findall(rf"^\|\s*\[?({DECISION_ID})\b", text, re.M))


# --- reading Markdown -----------------------------------------------------------------------------

HEAD_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
PSEUDO_HEAD_RE = re.compile(r"^\*\*([^*]{3,80}?)\*\*\s*:?\s*$")  # a line that is one bold phrase
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
REGION_START = re.compile(r"<!--\s*([A-Z][A-Z0-9_-]*):START\b")
GENERATED_MARK = re.compile(r"(?i)(generated by|generowan\w+ (przez|skryptem|z ))[^\n]{0,120}(do not edit|nie edytuj|never edited)")
LIST_ITEM = re.compile(r"^( {0,3})([-*+]|\d+[.)])\s+\S")
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _skipped_lines(lines: list[str]) -> list[bool]:
    """True for lines inside front matter, a fenced code block or a generated region."""
    skip = [False] * len(lines)
    i = 0
    if lines and lines[0].strip() == "---":
        for j in range(1, min(len(lines), 200)):
            if lines[j].strip() == "---":
                for k in range(0, j + 1):
                    skip[k] = True
                i = j + 1
                break
    fence = None
    region = None
    for n in range(i, len(lines)):
        line = lines[n]
        if region is not None:
            skip[n] = True
            if f"{region}:END" in line:
                region = None
            continue
        if fence is not None:
            skip[n] = True
            m = FENCE_RE.match(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):].strip():
                fence = None
            continue
        m = FENCE_RE.match(line)
        if m:
            fence = m.group(1)
            skip[n] = True
            continue
        r = REGION_START.search(line)
        if r and f"{r.group(1)}:END" not in line:
            region = r.group(1)
            skip[n] = True
    return skip


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def _plain(cell: str) -> str:
    return re.sub(r"[*_`]", "", cell).strip().lower()


# --- what counts --------------------------------------------------------------------------------

# A heading that names a register of decisions — the strong signal of a section.
REG_HEAD = re.compile(r"""(?ix)
    \b(key\s+decisions|decision\s+log|decisions?\s+(made|taken|record|register|log)|
       log\s+decyzji|dziennik\s+decyzji|rejestr\s+decyzji|spis\s+decyzji|
       (pod|przy)jęte\s+decyzje|ustalenia\s+i\s+decyzje|decyzje\s+i\s+ustalenia|
       decyzje\s+(podjęte|przyjęte|zapadłe|ze?\s+spotkania|z\s+rozmowy|z\s+daily|retroaktywne|strategiczne|
                  procesowe|eksperyment\w*|źródłowe|operatora|cofounder\w*|wspólnik\w*|
                  zarządu|klienta|właściciel\w*|założyciel\w*|zespołu)|
       rozstrzygnięcia\s+(operatora|wspólnik\w*|klienta|podjęte)|
       (decyzje|rozstrzygnięcia)\s+(z\s+)?\d{1,2}\.\d{1,2}\b|(decyzje|rozstrzygnięcia)\s+(z\s+)?20\d\d-\d\d)""")
BARE_HEAD = re.compile(r"(?i)^\s*(\d+[.)]\s*)?(decyzje|decisions)\s*[:.]?\s*$")
# A heading of one decision — weak.
ONE_HEAD = re.compile(r"(?i)\bdecyzj[aię]\b|\bdecision\b|\brozstrzygnięci[ea]\b")
# A heading of questions, proposals or a description of the mechanism — never a register.
QUESTION_HEAD = re.compile(r"""(?ix)
    do\s+(podjęcia|decyzji|rozstrzygnięcia|zapisania)|otwart|pytani|nierozstrzygn|bez\s+decyzji|propozycj|
    rekomendacj|wariant|\bopcj|jak\s+(zapisać|zapisywać|podejmować|działa)|kto\s+decyduje|wymaga\w*\s+decyzji|
    czeka\w*\s+na|wymaga\w*\s+rozstrzygnięcia|do\s+potwierdzenia|do\s+przejrzenia|do\s+akceptacji|do\s+walidacji|\bopen\b|pending|question|to\s+decide|proposed|plan\s+zapisu|\bdla\s+operatora""")

DEC_COL = re.compile(r"(?i)^(decyzj[aei]|decyzje|decision|decisions|co\s+postanowiono|co\s+ustalono|rozstrzygnięcie|"
                     r"rozstrzygnięcia|resolution|ustalenie)\b")
DATE_COL = re.compile(r"(?i)^(data|date|kiedy|dzień|dzien|when)\b")
AUTHOR_COL = re.compile(r"(?i)^(kto|autor|author|decydent|who|by|decided\s+by|rozstrzygał|zdecydował)\b")
AUTHOR_IN_COL = re.compile(r"(?i)(operator|klient|wspólnik|cofounder)")
ID_COL = re.compile(r"(?i)^(id|nr|lp\.?|#)$")
REASON_COL = re.compile(r"(?i)^(powód|powod|uzasadnienie|dlaczego|why|reason|rationale)\b")
QUESTION_COL = re.compile(r"(?i)(rekomendacj|\bopcj|propozycj|wariant|alternatyw|recommend|option|do\s+decyzji)")

# A link to a decision file (`decisions/<file>.md` at any depth, relative or from the root) or to a view.
REF_RE = re.compile(r"\]\((?:[^)]*/)?(decisions/[^)]+\.md|rejestr-decyzji\.md)[^)]*\)")
NAME_RE = re.compile(r"(?i)(^|[-_ ])(decyzj[aei]|decyzje|decisions?|decision-log|rozstrzygni[eę]ci[ae])([-_ .]|$)")
NAME_ZONES = ("/data/", "/deliverables/", "/meetings/")

N_SECTION = 2   # entries a register section needs, beyond references
N_TABLE = 2     # data rows a register table needs, beyond references
N_WEAK = 3


def _is_ref(text: str, root: Path) -> bool:
    if REF_RE.search(text):
        return True
    ids = series_ids(str(root))
    return bool(ids) and any(d in ids for d in re.findall(r"\b([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\d{4}|D\d{2,4})\b", text))


def _headings(lines, skip):
    out = []
    for n, line in enumerate(lines):
        if skip[n]:
            continue
        m = HEAD_RE.match(line)
        if m:
            out.append((n, len(m.group(1)), m.group(2)))
            continue
        m = PSEUDO_HEAD_RE.match(line.strip())
        if m and (n == 0 or not lines[n - 1].strip()):
            out.append((n, 7, m.group(1)))
    return out


def _section_end(lines, heads, idx) -> int:
    n, level, _ = heads[idx]
    if level == 7:  # a bold line: up to the next heading, or the first paragraph after its entries
        starts = {h[0] for h in heads}
        seen = False
        for k in range(n + 1, len(lines)):
            s = lines[k]
            if k in starts:
                return k
            if not s.strip():
                continue
            if LIST_ITEM.match(s) or s.lstrip().startswith("|") or (seen and s.startswith((" ", "\t"))):
                seen = True
                continue
            if seen:
                return k
        return len(lines)
    for j, lvl, _ in heads[idx + 1:]:
        if lvl <= level:
            return j
    return len(lines)


def _entries(lines, skip, start, end, root: Path):
    """(entry lines, reference lines) of a span: top-level list items and table data rows."""
    entries, refs = [], []
    k = start
    while k < end:
        if skip[k]:
            k += 1
            continue
        line = lines[k]
        if LIST_ITEM.match(line):
            # the item with its continuation lines decides whether it is a reference
            body = [line]
            j = k + 1
            while j < end and lines[j].strip() and not LIST_ITEM.match(lines[j]) and lines[j].startswith((" ", "\t")):
                body.append(lines[j])
                j += 1
            (refs if _is_ref(" ".join(body), root) else entries).append(k + 1)
            k = j
            continue
        if line.lstrip().startswith("|") and k + 1 < end and TABLE_SEP.match(lines[k + 1]):
            j = k + 2
            while j < end and lines[j].lstrip().startswith("|") and not skip[j]:
                (refs if _is_ref(lines[j], root) else entries).append(j + 1)
                j += 1
            k = j
            continue
        k += 1
    return entries, refs


def _tables(lines, skip):
    k = 0
    while k < len(lines) - 1:
        if not skip[k] and lines[k].lstrip().startswith("|") and TABLE_SEP.match(lines[k + 1]) and not skip[k + 1]:
            header = _cells(lines[k])
            rows = []
            j = k + 2
            while j < len(lines) and lines[j].lstrip().startswith("|") and not skip[j]:
                rows.append(j)
                j += 1
            yield k, header, rows
            k = j
        else:
            k += 1


def _table_kind(header: list[str], rows: list[int], lines: list[str]):
    """('strong'|'weak'|None, reason) for a table."""
    cols = [_plain(c) for c in header]
    dec = [i for i, c in enumerate(cols) if DEC_COL.match(c)]
    if not dec:
        return None, ""
    resolution = any(c.startswith("rozstrzygnięcie") or AUTHOR_IN_COL.search(c) for c in cols)
    if any(QUESTION_COL.search(c) for c in cols) and not resolution:
        return None, "tabela pytań lub opcji"
    # A verdict column (keep/drop, tak/nie) is not a decision: its cells are one or two words.
    words = []
    for r in rows:
        cells = _cells(lines[r])
        for i in dec:
            if i < len(cells):
                words.append(len(re.sub(r"[*_`]", "", cells[i]).split()))
    if words and sorted(words)[len(words) // 2] < 3:
        return None, "kolumna werdyktów (krótkie wartości)"
    date = any(DATE_COL.match(c) or "data" in c.split() for c in cols)
    author = any(AUTHOR_COL.match(c) or AUTHOR_IN_COL.search(c) for c in cols)  # "Rozstrzygnięcie operatora" names its author
    ident = any(ID_COL.match(c) for c in cols)
    reason = any(REASON_COL.match(c) for c in cols)
    named = " | ".join(h.strip() for h in header)[:120]
    if date or author or (ident and reason):
        why = []
        if date:
            why.append("data")
        if author:
            why.append("autor")
        if ident and reason:
            why.append("numer i powód")
        return "strong", f"tabela z kolumną decyzji obok kolumny: {', '.join(why)} — nagłówek `{named}`"
    return "weak", f"tabela rozstrzygnięć bez daty i autora — nagłówek `{named}`"


def detect(path: str, text: str, zones=DEFAULT_ZONES, check_scope: bool = True, root: Path = ROOT) -> list[dict]:
    """Findings of one file. Each: line, end (1-based, inclusive), kind, strength, entries, refs, entry_lines, reason."""
    p = path.replace("\\", "/")
    if check_scope and excluded(p, zones, root):
        return []
    lines = text.split("\n")
    if GENERATED_MARK.search("\n".join(lines[:12])):
        return []
    if os.path.basename(p) == "rejestr-decyzji.md" and "<!-- AUTO:START -->" in text:
        return []  # the generated view: rows written by hand there are `decisions.py check`'s finding
    skip = _skipped_lines(lines)
    heads = _headings(lines, skip)
    found: list[dict] = []

    for idx, (n, level, title) in enumerate(heads):
        t = re.sub(r"[*_`]", "", title).strip()
        # a phrase in quotes is a title being talked about ("N29 · „Decyzja ma jeden dom …”"), not this section's kind
        tq = re.sub(r"„[^”\"]*[”\"]|“[^”]*”|\"[^\"]*\"", " ", t)
        strong = bool(REG_HEAD.search(tq) or BARE_HEAD.match(tq))
        weak = bool(ONE_HEAD.search(tq))
        if not (strong or weak) or QUESTION_HEAD.search(tq):
            continue
        end = _section_end(lines, heads, idx)
        entries, refs = _entries(lines, skip, n + 1, end, root)
        if strong and len(entries) >= N_SECTION:
            found.append({"line": n + 1, "end": end, "kind": "section-register", "strength": "strong",
                          "entries": len(entries), "refs": len(refs), "entry_lines": entries,
                          "reason": f"sekcja „{t[:90]}” z {len(entries)} wpisami bez pliku decyzji"
                                   + (f" (i {len(refs)} odsyłaczami)" if refs else "")})
        elif not strong and weak and level > 1 and len(entries) >= N_WEAK:
            found.append({"line": n + 1, "end": end, "kind": "section-decision", "strength": "weak",
                          "entries": len(entries), "refs": len(refs), "entry_lines": entries,
                          "reason": f"sekcja o decyzji „{t[:90]}” z {len(entries)} wpisami"})

    # The innermost register wins: a document titled "luki, decyzje operatora i rozjazdy" holding a section
    # "Decyzje operatora" is reported at that section, not over the whole document.
    strong_found = [f for f in found if f["strength"] == "strong"]
    outer = {id(a) for a in strong_found for b in strong_found
             if a is not b and a["line"] <= b["line"] and b["end"] <= a["end"] and (a["line"], a["end"]) != (b["line"], b["end"])}
    found = [f for f in found if id(f) not in outer]
    spans = [(f["line"], f["end"]) for f in found if f["strength"] == "strong"]
    # a weak section inside a strong one adds nothing
    found = [f for f in found if f["strength"] == "strong" or not any(a <= f["line"] <= b for a, b in spans)]
    # tables (outside a strong section — that one already counts them)
    for k, header, rows in _tables(lines, skip):
        if any(a <= k + 1 <= b for a, b in spans):
            continue
        strength, why = _table_kind(header, rows, lines)
        if not strength:
            continue
        entries = [r + 1 for r in rows if not _is_ref(lines[r], root)]
        need = N_TABLE if strength == "strong" else N_WEAK
        if len(entries) < need:
            continue
        found.append({"line": k + 1, "end": (rows[-1] + 1) if rows else k + 2,
                      "kind": "table-register" if strength == "strong" else "table-rulings",
                      "strength": strength, "entries": len(entries), "refs": len(rows) - len(entries), "entry_lines": entries,
                      "reason": f"{why}; {len(entries)} wierszy bez pliku decyzji"})

    # the file's own name: a weak finding inside a file named for decisions becomes strong
    base = os.path.basename(p)
    if NAME_RE.search(os.path.splitext(base)[0]) and any(z in "/" + p for z in NAME_ZONES):
        upgraded = False
        for f in found:
            if f["strength"] == "weak":
                f["strength"] = "strong"
                f["reason"] += " — w pliku nazwanym od decyzji"
                upgraded = True
        if not upgraded and not any(f["strength"] == "strong" for f in found):
            entries, refs = _entries(lines, skip, 0, len(lines), root)
            if len(entries) >= N_WEAK:
                found.append({"line": 1, "end": len(lines), "kind": "file-name", "strength": "weak",
                              "entries": len(entries), "refs": len(refs), "entry_lines": entries,
                              "reason": f"plik nazwany od decyzji ({base}) z {len(entries)} wpisami listy albo tabeli"})
    # after the upgrade, a table inside a section that became strong is that section's content, not a second finding
    secs = [(f["line"], f["end"]) for f in found if f["strength"] == "strong" and f["kind"].startswith("section")]
    found = [f for f in found if not (f["kind"].startswith("table") and any(a < f["line"] <= b for a, b in secs))]
    found.sort(key=lambda f: f["line"])
    return found


def strong_entries(path: str, text: str | None, zones=DEFAULT_ZONES, root: Path = ROOT) -> int:
    """How many entries the file's registers hold — the number the guard compares, per file."""
    if not text:
        return 0
    return sum(f["entries"] for f in detect(path, text, zones, root=root) if f["strength"] == "strong")


def compare(path: str, old: str | None, new: str, zones=DEFAULT_ZONES, root: Path = ROOT) -> dict | None:
    """The hook's question: did this change add entries to a register of the file? Count-based, per file:
    rewording or fixing a typo in an old entry keeps the count and passes, turning an entry into a link to its
    decision file lowers it and passes, a new register or a new entry raises it. None when nothing was added."""
    before = strong_entries(path, old, zones, root)
    found = [f for f in detect(path, new, zones, root=root) if f["strength"] == "strong"]
    after = sum(f["entries"] for f in found)
    if after <= before:
        return None
    return {"path": path, "before": before, "after": after, "registers": found}


# --- the tree, the baseline -----------------------------------------------------------------------

def tracked_md(root: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(root), "-c", "core.quotePath=false", "ls-files", "*.md"],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return out.splitlines()


def scan(root: Path, zones=DEFAULT_ZONES) -> dict[str, list[dict]]:
    """Strong and weak findings of every tracked Markdown file in scope, by path."""
    out: dict[str, list[dict]] = {}
    for p in tracked_md(root):
        if excluded(p, zones, root):
            continue
        try:
            text = (root / p).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue  # a file of the index missing from the working tree: nothing to read
        found = detect(p, text, zones, check_scope=False, root=root)
        if found:
            out[p] = found
    return out


def totals(findings: dict[str, list[dict]]) -> dict[str, int]:
    """Entries of strong findings per path — what the baseline records."""
    out = {}
    for p, found in findings.items():
        n = sum(f["entries"] for f in found if f["strength"] == "strong")
        if n:
            out[p] = n
    return out


BASELINE_HEAD = """\
# Hand-written decision registers known on 15.10.2026 — the baseline of the guard (tools/decisions/registers.py).
# Generated by `tools/py tools/decisions/registers.py baseline --write`; never edited by hand.
# Each path holds registers with this many entries without a decision file. Since 15.10 a decision exists only as a
# file, so the linter reports a register no path here lists, and one that grew past its count, as an
# ERROR; these stay as history and move to files one decision at a time (the company's rule
# `decyzja-ze-starego-spisu-do-pliku-przy-okazji`). A path where no register stands any more is a WARN until the next
# `baseline --write` drops it. A new path or a higher count enters only with `--accept <path>`, a person's decision.
"""


def load_baseline(path: Path = BASELINE) -> dict[str, int]:
    if not path.is_file():
        raise FileNotFoundError(f"no baseline at {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    known = data.get("known") or {}
    if not isinstance(known, dict) or not all(isinstance(v, int) for v in known.values()):
        raise ValueError(f"{path}: `known` is not a map of path → number of entries")
    return {str(k): int(v) for k, v in known.items()}


def render_baseline(known: dict[str, int]) -> str:
    body = yaml.safe_dump({"task": TASK, "known": dict(sorted(known.items()))}, allow_unicode=True,
                          sort_keys=False, width=1000)
    return BASELINE_HEAD + body


# --- commands -------------------------------------------------------------------------------------

FIX = ("od 15.10 decyzja istnieje tylko jako plik: zapisz każdą decyzję poleceniem "
       "`tools/py tools/decisions/decisions.py new`, a wpis zamień na odsyłacz [D<n>](…/decisions/<plik>.md)")


def _where(found: list[dict]) -> str:
    strong = [f for f in found if f["strength"] == "strong"]
    return "; ".join(f"l. {f['line']}: {f['reason']}" for f in strong[:3]) + (" …" if len(strong) > 3 else "")


def cmd_lint(args, root: Path) -> int:
    try:
        known = load_baseline(Path(args.baseline))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"ERROR\t{CHECK}\t{os.path.relpath(args.baseline, root)}\tthe baseline cannot be read: {exc}")
        return 1
    findings = scan(root)
    now = totals(findings)
    worst = 0
    for p, n in sorted(now.items()):
        had = known.get(p)
        if had is None:
            print(f"ERROR\tnew-register\t{p}\tręczny spis decyzji poza decisions/ — {n} wpisów bez pliku decyzji "
                  f"({_where(findings[p])}); {FIX}")
            worst = 1
        elif n > had:
            print(f"ERROR\tgrown-register\t{p}\tspis decyzji z bazy urósł z {had} do {n} wpisów bez pliku decyzji "
                  f"({_where(findings[p])}); {FIX}")
            worst = 1
    for p in sorted(set(known) - set(now)):
        print(f"WARN\tstale-known\t{p}\tbaza znanych spisów wymienia ścieżkę, w której spisu już nie ma — "
              f"`tools/py tools/decisions/registers.py baseline --write` ją usunie")
    return worst


def _git(root: Path, *argv: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), "-c", "core.quotePath=false", *argv],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", check=check)


def staged_changes(root: Path) -> list[tuple[str, str | None]]:
    """(path in the index, its source in HEAD or None) for every Markdown file the commit adds, changes or renames."""
    out = _git(root, "diff", "--cached", "--name-status", "-M", "--diff-filter=AMR", "-z").stdout
    parts = [x for x in out.split("\0") if x]
    res, i = [], 0
    while i < len(parts):
        status = parts[i]
        if status.startswith("R"):
            src, dst = parts[i + 1], parts[i + 2]
            res.append((dst, src))
            i += 3
        else:
            res.append((parts[i + 1], parts[i + 1] if status == "M" else None))
            i += 2
    return [(p, s) for p, s in res if p.endswith(".md")]


def cmd_staged(args, root: Path) -> int:
    added = []
    for path, src in staged_changes(root):
        if excluded(path, DEFAULT_ZONES, root):
            continue
        new = _git(root, "show", f":{path}").stdout
        old = _git(root, "show", f"HEAD:{src}", check=False).stdout if src else None
        hit = compare(path, old, new, root=root)
        if hit:
            added.append(hit)
    for h in added:
        print(f"{h['path']}: spis decyzji poza decisions/ — wpisów bez pliku decyzji {h['before']} → {h['after']} "
              f"({_where(h['registers'])})")
    if added:
        print(FIX[0].upper() + FIX[1:] + ".")
    return 1 if added else 0


def cmd_scan(args, root: Path) -> int:
    zones = tuple(OPTIONAL_ZONES) if args.zones == "all" else DEFAULT_ZONES
    findings = scan(root, zones)
    rows = [{"path": p, **{k: v for k, v in f.items() if k != "entry_lines"}}
            for p, found in sorted(findings.items()) for f in found]
    if args.json:
        Path(args.json).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    strong = totals(findings)
    print(f"{len(rows)} findings in {len(findings)} files; strong: {sum(strong.values())} entries in {len(strong)} files")
    return 0


def cmd_baseline(args, root: Path) -> int:
    path = Path(args.baseline)
    try:
        known = load_baseline(path)
    except FileNotFoundError:
        known = {}
    now = totals(scan(root))
    accept = {a.replace("\\", "/") for a in (args.accept or [])}
    unknown = sorted(accept - set(now))
    if unknown:
        print(f"refused: no register stands in {', '.join(unknown)} — nothing to accept", file=sys.stderr)
        return 1
    first = not path.is_file()
    new: dict[str, int] = {}
    refused = []
    for p, n in now.items():
        if first or p in accept:
            new[p] = n
        elif p in known:
            new[p] = min(n, known[p])
            if n > known[p]:
                refused.append(f"{p}: {known[p]} → {n}")
        else:
            refused.append(f"{p}: new, {n}")
    for line in refused:
        print(f"not taken in (accept it with --accept <path>): {line}")
    dropped = sorted(set(known) - set(now))
    text = render_baseline(new)
    if not args.write:
        print(f"{len(new)} paths, {sum(new.values())} entries; dropped: {len(dropped)}; not taken in: {len(refused)}")
        return 0
    path.write_text(text, encoding="utf-8")
    print(f"{os.path.relpath(path, root)}: {len(new)} paths, {sum(new.values())} entries"
          + (f"; dropped {len(dropped)}" if dropped else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=str(ROOT), help="the repository root (default: this repository)")
    ap.add_argument("--baseline", default=str(BASELINE))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("lint", help="the linter's external check")
    sub.add_parser("staged", help="what the staged commit adds to decision registers (the hook's warning)")
    p = sub.add_parser("scan", help="every finding, strong and weak")
    p.add_argument("--zones", choices=["phase1", "all"], default="phase1")
    p.add_argument("--json", metavar="FILE")
    p = sub.add_parser("baseline", help="the baseline from the tree")
    p.add_argument("--write", action="store_true")
    p.add_argument("--accept", action="append", metavar="PATH")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        return {"lint": cmd_lint, "staged": cmd_staged, "scan": cmd_scan, "baseline": cmd_baseline}[args.cmd](args, root)
    except subprocess.CalledProcessError as exc:
        print(f"cannot run: git failed: {(exc.stderr or '').strip()[:200]}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
