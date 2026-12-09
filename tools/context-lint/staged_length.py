#!/usr/bin/env python3
"""The length gate of a commit — block 25 of tools/hooks/pre-commit.

The length standard bounds four texts a commit can bring: the description of a file, the
title of a task, the title of a decision and a closed row of a board. The linter names an overrun
after the fact (checks #34 and #17) and halts nothing, so a long text reached the main branch and
stayed there; this script halts the commit that brings one. It reads every file the commit adds,
changes or moves as the index holds it and names each text over its limit that is new:

    a file new to the commit                       every text in it is new
    a file changed or moved (renames followed      a text is new unless the file's version in HEAD
      as `git diff --cached -M` pairs them)        holds the same text of the same kind; for a
                                                   board, unless HEAD's board holds the same row
    a merge (MERGE_HEAD is there)                  ... and unless the other side's version holds it:
                                                   a merge brings other people's work, and the
                                                   synchronisation must never halt on it
    a text the inventory of old overruns lists     old, whatever the versions say

Nothing else is decided here; it is read from where the linter reads it, so the gate and the
linter cannot disagree about a text. The limits, the variant, the inventory and which files carry
a title or a description: `text_length.py`, with the settings the `text_length:` key of the
linter's configuration names (check #34 — the catalog's files, live tasks, decisions folders).
Which boards and which of their rows count: the linter's own check #17 — the boards of the
entities its layout finds, the hand-written part outside `generated_regions`. The variant decides
what an overrun costs, as it does for the linter: a new text is an ERROR under `a` and `b`, so it
halts; under `report` it is a warning and nothing halts. The commit title is the commit-msg
hook's, not this script's.

The configuration, the settings and the inventory are read as the commit holds them (the index;
the disk only for a file the index does not hold yet), and so are the texts. Two things are read
from the disk, as the linter reads them: the catalog tool that says which files owe a description
(`text_length.catalog_scope`), asked only when a new description is over its limit, and the
layout of the entities, asked only when a new closed row is.

    tools/py tools/context-lint/staged_length.py --root <repository> --config tools/context-lint/config.yaml

`--config` is the linter's configuration, a path from the repository's root. Exit 0: nothing to
halt (a warning may be printed); 1: a text to shorten, each one named; 2: nothing could be judged
(the configuration or the settings do not load, git does not answer). Everything goes to stderr,
in Polish — it is what the person and the agent read from the hook.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import text_length as T  # noqa: E402 — the one home of the limits, the kinds and the inventory

PASSES, HALTS, UNJUDGED = 0, 1, 2
BEGINNING = 60          # characters of a text a finding shows
LINT_FILE = "lint.py"   # beside this script: check #17's definition of a board and of its rows

# What each kind is called in a message and what its short form is — what the author is told.
KIND_WORDS = {
    T.FILE_DESCRIPTION: ("opis pliku", "opis to jedno zdanie: czym plik jest i kiedy go otworzyć"),
    T.TASK_TITLE: ("tytuł zadania", "tytuł zadania to nagłówek, reszta idzie do treści zadania"),
    T.DECISION_TITLE: ("tytuł decyzji", "tytuł decyzji to nagłówek, uzasadnienie stoi pod „Decision”, "
                                        "a skrócenie go to zwykła edycja"),
    T.CLOSED_ROW: ("zamknięty wiersz tablicy", "zamknięty wiersz to nagłówek z odnośnikiem do pliku w data/"),
}
# What is left unchecked when the scope of a kind cannot be read.
UNREAD = {
    T.FILE_DESCRIPTION: "opisy plików niesprawdzone — nie da się ustalić, które pliki są w zakresie katalogu",
    T.CLOSED_ROW: "zamknięte wiersze tablic niesprawdzone — nie da się ustalić tablic sprawdzenia #17",
}


class Unjudged(Exception):
    """The gate cannot judge this commit at all — said, and the commit is not halted."""


# --- git ------------------------------------------------------------------------------------

def run_git(root: str, *args: str, data: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", root, *args], input=data, capture_output=True)


def git(root: str, *args: str, data: bytes | None = None) -> bytes:
    proc = run_git(root, *args, data=data)
    if proc.returncode != 0:
        raise OSError(proc.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} exited {proc.returncode}")
    return proc.stdout


class Objects:
    """Objects of the repository — blob ids or `:<path>` of the index — read in batches through
    `git cat-file --batch`, each once."""

    def __init__(self, root: str):
        self.root = root
        self._got: dict[str, bytes | None] = {}

    def fetch(self, names) -> None:
        wanted = [n for n in dict.fromkeys(names) if n and n not in self._got]
        if not wanted:
            return
        out = git(self.root, "cat-file", "--batch", data="".join(f"{n}\n" for n in wanted).encode("utf-8"))
        pos = 0
        for name in wanted:
            end = out.index(b"\n", pos)
            head = out[pos:end].split()
            pos = end + 1
            if len(head) < 3:                       # "<name> missing", and no content follows
                self._got[name] = None
                continue
            size = int(head[2])
            self._got[name] = out[pos:pos + size] if head[1] == b"blob" else None
            pos += size + 1

    def raw(self, name: str) -> bytes | None:
        self.fetch([name])
        return self._got.get(name)

    def text(self, name: str) -> str | None:
        raw = self.raw(name)
        if raw is None:
            return None
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None


@dataclass(frozen=True)
class Change:
    """A file the index holds that differs from a base commit: where it lies now, its blob, and the blob of its
    version in the base (where a rename found it) — None when the base has no such file."""
    path: str
    blob: str
    source_blob: str | None


def changes(root: str, base: str | None) -> dict[str, Change]:
    """The regular files the index adds, changes or moves against `base` (None: an unborn branch — every staged
    file is added), renames followed as `git diff --cached -M` pairs them. A deletion carries no text; a copy is
    a new file, so it gets no source even where the user's configuration detects copies."""
    args = ["diff", "--cached", "--raw", "-z", "-M", "--no-abbrev", "--no-color"]
    if base:
        args.append(base)
    parts = git(root, *args).decode("utf-8", "surrogateescape").split("\0")
    out: dict[str, Change] = {}
    i = 0
    while i < len(parts) and parts[i].startswith(":"):
        meta = parts[i][1:].split()
        src_mode, dst_mode, src_id, dst_id, status = meta[:5]
        if status[0] in "RC":
            dst = parts[i + 2]          # the source path is the base's; only its blob is needed
            i += 3
        else:
            dst = parts[i + 1]
            i += 2
        letter = status[0]
        if letter not in "AMRCT" or not dst_mode.startswith("100"):
            continue                    # deleted, unmerged, a link or a submodule: no text of the standard
        had = letter not in "AC" and src_mode.startswith("100")
        out[dst] = Change(dst, dst_id, src_id if had else None)
    return out


def bases(root: str) -> tuple[str | None, list[str]]:
    """HEAD (None on an unborn branch) and, in a merge, every commit MERGE_HEAD names."""
    proc = run_git(root, "rev-parse", "-q", "--verify", "HEAD^{commit}")
    head = proc.stdout.decode().strip() if proc.returncode == 0 else None
    where = git(root, "rev-parse", "--git-path", "MERGE_HEAD").decode("utf-8", "replace").strip()
    path = where if os.path.isabs(where) else os.path.join(root, where)
    try:
        with open(path, encoding="utf-8") as fh:
            names = fh.read().split()
    except OSError:
        names = []
    others = []
    for name in names:
        proc = run_git(root, "rev-parse", "-q", "--verify", f"{name}^{{commit}}")
        if proc.returncode != 0:
            raise Unjudged(f"MERGE_HEAD wskazuje {name[:12]}, którego nie ma w repozytorium")
        others.append(proc.stdout.decode().strip())
    return head, others


# --- what the commit holds of the configuration ------------------------------------------------

def committed(root: str, objects: Objects, rel: str) -> bytes | None:
    """A file as the commit holds it — the index — or as the disk has it when the index holds none."""
    raw = objects.raw(f":{rel}")
    if raw is not None:
        return raw
    try:
        with open(os.path.join(root, rel), "rb") as fh:
            return fh.read()
    except OSError:
        return None


def put(base: str, rel: str, raw: bytes) -> str:
    path = os.path.join(base, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(raw)
    return path


def load_standard(root: str, objects: Objects, config_rel: str, conf_dir: str) -> tuple[str, T.Settings | None]:
    """(the linter's configuration, put down in `conf_dir`; the length standard's settings, None where the
    configuration does not set it up) — both, and the inventory beside the settings, as the commit holds them."""
    raw = committed(root, objects, config_rel)
    if raw is None:
        raise Unjudged(f"konfiguracji lintera {config_rel} nie ma ani w commicie, ani na dysku")
    config_path = put(conf_dir, config_rel, raw)
    try:
        config = yaml.safe_load(raw.decode("utf-8")) or {}
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise Unjudged(f"konfiguracja lintera {config_rel} nie daje się odczytać: {exc}") from exc
    settings_rel = config.get("text_length") if isinstance(config, dict) else None
    if not settings_rel:
        return config_path, None
    settings_rel = str(settings_rel).replace("\\", "/").strip("/")
    raw = committed(root, objects, settings_rel)
    if raw is None:
        raise Unjudged(f"ustawień standardu długości {settings_rel} nie ma ani w commicie, ani na dysku")
    settings_path = put(conf_dir, settings_rel, raw)
    try:
        settings = T.load_settings(settings_path)
    except T.SettingsError as exc:
        raise Unjudged(f"ustawienia standardu długości {settings_rel} nie dają się wczytać: {exc}") from exc
    if not os.path.isabs(settings.old_texts):
        inventory_rel = "/".join(p for p in (settings_rel.rpartition("/")[0], settings.old_texts) if p)
        raw = committed(root, objects, inventory_rel)
        if raw is not None:
            put(conf_dir, inventory_rel, raw)
    return config_path, settings


# --- check #17's boards ------------------------------------------------------------------------

class Boards:
    """Which boards check #17 reads and which of their rows are closed — the linter beside this script
    answers: the boards of the entities its layout finds (not under a hidden folder of an entity), the
    hand-written part outside its configured generated regions, a closed row as the linter reads it
    (`is_closed_row`: the contract's `status_columns`, or a first cell equal to the closed icon)."""

    def __init__(self, root: str, config_path: str):
        spec = importlib.util.spec_from_file_location("staged_length_lint", os.path.join(HERE, LINT_FILE))
        if spec is None or spec.loader is None:
            raise OSError(f"{LINT_FILE} nie daje się wczytać")
        lint = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = lint            # a dataclass looks its module up here
        spec.loader.exec_module(lint)
        lint.REPO_ROOT = root
        with open(config_path, encoding="utf-8") as fh:
            declared = bool((yaml.safe_load(fh) or {}).get("task_registry"))
        config = lint.load_config(config_path)
        _, layout = lint.apply_layout(config)
        if layout is None and declared:
            # Without the layout no entity is found and every board would pass unread — said instead.
            raise OSError("układ encji z kontraktu zadań nie daje się wczytać")
        found = [e for scope in config.get("scan_roots") or [] for e in lint.discover_entities(scope)]
        found += [os.path.join(root, e["path"]) for e in config.get("single_entities") or []
                  if os.path.isdir(os.path.join(root, e["path"]))]
        self.entities = sorted({os.path.relpath(e, root).replace(os.sep, "/") for e in found})
        self._lint = lint
        self._regions = lint.generated_regions(config)
        self._columns = lint.status_columns(config)

    def covers(self, path: str) -> bool:
        for entity in self.entities:
            if path.startswith(entity + "/"):
                folders = path[len(entity) + 1:].split("/")[:-1]
                if not any(f.startswith(".") for f in folders):
                    return True
        return False

    def closed_rows(self, text: str) -> list[str]:
        rows = []
        for line in self._lint.manual_lines(text, self._regions):
            stripped = line.strip()
            if self._lint.is_closed_row(stripped, self._columns):
                rows.append(stripped)
        return rows


# --- the verdict -------------------------------------------------------------------------------

@dataclass
class Verdict:
    texts: list            # T.Text over its limit that the commit brings
    warnings: list         # parts that could not be judged, said in Polish
    halts: bool
    inventory_error: str | None = None


class Gate:
    """The commit's texts over their limits that are new. Which files owe a description (the catalog tool, as
    check #34 asks it) and which boards check #17 reads (the linter) are asked only when a new text of that kind
    is over its limit: the first costs a walk of the repository, the second loading the linter."""

    def __init__(self, root: str, settings: T.Settings, config_path: str, work_dir: str, objects: Objects):
        self.root, self.settings, self.config_path, self.work_dir = root, settings, config_path, work_dir
        self.objects = objects
        self.ctx = T.Context(root, settings)
        self._scope: set | None = None
        self._board: Boards | None = None
        self._failed: dict[str, str] = {}

    def lazy(self, kind: str):
        try:
            if kind == T.FILE_DESCRIPTION:
                if self._scope is None:
                    self._scope = set(T.catalog_scope(self.root))
                return self._scope
            if self._board is None:
                self._board = Boards(self.root, self.config_path)
            return self._board
        except Exception as exc:  # noqa: BLE001 — a scope that cannot be read judges nothing, never halts
            self._failed.setdefault(kind, f"{exc.__class__.__name__}: {exc}")
            return None

    def run(self) -> Verdict:
        head, others = bases(self.root)
        against_head = changes(self.root, head)
        if not against_head:
            return Verdict([], [], False)
        self.objects.fetch(c.blob for c in against_head.values())
        index_texts: dict[str, str] = {}
        tree = os.path.join(self.work_dir, "index")
        for change in against_head.values():
            text = self.objects.text(change.blob)
            if text is not None:
                index_texts[change.path] = text
                put(tree, change.path, text.encode("utf-8"))
        paths = sorted(index_texts)
        # Every staged file is offered as one that may owe a description: whether it does is asked of the
        # catalog only for a text that is new and over its limit — the scope costs a walk of the repository.
        over = [t for t in T.collect(tree, self.settings, catalog_paths=paths, files=paths, columns_root=self.root)
                if len(t.value) > t.limit]
        if not over:
            return Verdict([], [], False)
        others_changes = [changes(self.root, base) for base in others]
        self.objects.fetch(c.source_blob for t in over for chg in [against_head] + others_changes
                           if (c := chg.get(t.path)) is not None)
        inventory = self.ctx.old_texts
        found = []
        for t in over:
            if inventory.error is None and inventory.is_old(t.path, t.kind, t.value):
                continue
            if self.in_a_base(t, [against_head] + others_changes):
                continue
            if t.kind == T.FILE_DESCRIPTION:
                scope = self.lazy(t.kind)
                if scope is None or t.path not in scope:
                    continue
            elif t.kind == T.CLOSED_ROW:
                board = self.lazy(t.kind)
                if board is None or not board.covers(t.path) or t.value not in board.closed_rows(index_texts[t.path]):
                    continue
            found.append(t)
        warnings = [f"{UNREAD[kind]} ({reason})" for kind, reason in sorted(self._failed.items())]
        return Verdict(found, warnings, bool(found) and self.ctx.level(False) == "ERROR",
                       inventory.error if found else None)

    def in_a_base(self, t: T.Text, bases_changes: list[dict]) -> bool:
        """The text is in a version the commit stands on: the file did not change against that base, or that
        base's file (where the commit's file lay there) holds the same text of the same kind."""
        extract = T.extractor(t.kind, self.root)
        for against in bases_changes:
            change = against.get(t.path)
            if change is None:
                return True             # the file is as this base has it
            if change.source_blob is None:
                continue
            text = self.objects.text(change.source_blob)
            if text is not None and t.value in extract(text):
                return True
        return False


def characters(n: int) -> str:
    """`n znaków` with the Polish plural: 1 znak, 2–4 znaki (not 12–14), otherwise znaków."""
    if n == 1:
        return "1 znak"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} znaki"
    return f"{n} znaków"


def render(verdict: Verdict, settings: T.Settings) -> str:
    texts = sorted(verdict.texts, key=lambda t: (t.path, T.KINDS.index(t.kind), t.value))
    lines = []
    if texts:
        one = len(texts) == 1
        lines.append(("" if verdict.halts else "⚠ ") + ("Za długi tekst" if one else "Za długie teksty")
                     + " w tym commicie (standard długości):")
        for t in texts:
            word, _ = KIND_WORDS[t.kind]
            lines.append(f"  {t.path} — {word}: {characters(len(t.value))}, limit {t.limit} — „{T.fit(t.value, BEGINNING)}”")
        hints = "; ".join(dict.fromkeys(KIND_WORDS[t.kind][1] for t in texts))
        if verdict.halts:
            lines.append(f"Skróć {'go' if one else 'każdy'} do limitu ({hints}); szczegół przenieś do treści pliku "
                         "albo do pliku w data/ — nic nie ginie. Potem git add i commit jeszcze raz.")
        else:
            lines.append(f"Wariant `{settings.variant}` standardu nie zatrzymuje commita — skróć je mimo to ({hints}).")
        if verdict.inventory_error:
            lines.append("Spis zastanych przekroczeń nie daje się użyć (linter mówi dlaczego, sprawdzenie #34), "
                         "więc tekst zastany rozpoznaję tylko po wersji z HEAD.")
    for warning in verdict.warnings:
        lines.append(f"⚠ Długość tekstów: {warning} (commit przechodzi).")
    return "\n".join(lines)


def check(root: str, config_rel: str) -> tuple[Verdict | None, T.Settings | None]:
    """The verdict on what the index of `root` holds — (None, None) where the linter's configuration does not
    set the length standard up. Raises Unjudged when nothing can be judged."""
    root = os.path.realpath(root)
    objects = Objects(root)
    with tempfile.TemporaryDirectory(prefix="staged-length-") as work:
        try:
            config_path, settings = load_standard(root, objects, config_rel, os.path.join(work, "conf"))
            if settings is None:
                return None, None
            return Gate(root, settings, config_path, work, objects).run(), settings
        except OSError as exc:
            raise Unjudged(f"git albo plik nie odpowiada: {exc}") from exc


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="The length gate of a commit.")
    ap.add_argument("--root", required=True, help="the repository whose index is checked")
    ap.add_argument("--config", required=True, help="the linter's configuration, a path from the root")
    args = ap.parse_args(argv)
    try:
        verdict, settings = check(args.root, args.config.replace("\\", "/").strip("/"))
    except Unjudged as exc:
        print(f"staged_length: {exc}", file=sys.stderr)
        return UNJUDGED
    if verdict is None:
        return PASSES
    text = render(verdict, settings)
    if text:
        print(text, file=sys.stderr)
    return HALTS if verdict.halts else PASSES


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
