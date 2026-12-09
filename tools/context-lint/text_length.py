#!/usr/bin/env python3
"""The length standard of the texts the system writes.

A title of a commit, a decision or a task, the description of a file and a closed row of a
board each have a limit, because every one of them is carried into an index, a list or a
catalog that returns to the context window of the next session. This module is the one
place that knows the limits and what an overrun costs; `text_length.yaml` beside it holds
the numbers and the variant:

    report  every overrun is a WARN
    a       a text new or changed since `baseline_commit` is an ERROR, an old one a WARN
    b       every overrun is an ERROR

The commit-msg hook has a switch of its own, `enforce_commit_title`, and two limits:
a title over `limits.commit_title` is a warning that lets the commit through, one over
`limits.commit_title_max` is an error the hook refuses. Old commits are never shortened.

Who goes through it: the linter (check #34 for the titles and descriptions, check #17 for
the closed rows, both through `context()`), the commit-msg hook (`commit-title`), and the
scripts that compose a title or a row (`fit`, `read_settings`). Commands:

    tools/py tools/context-lint/text_length.py summary             # overruns per kind, per variant
    tools/py tools/context-lint/text_length.py list [--kind K] [--path P] [--only new|old]
    tools/py tools/context-lint/text_length.py commit-title FILE   # exit 3 = refused
    tools/py tools/context-lint/text_length.py old-texts generate  # the inventory, from git history
    tools/py tools/context-lint/text_length.py old-texts prune [--write]

"Old" is a fact git answered once, not a date a person claims: a text is old when it had the
same value in the same file (a file moved without a change included) at `baseline_commit`. The
answer is kept in the inventory of old overruns beside the settings (`text_length_old.txt`),
made from the history by `old-texts generate` on a station that has it, and the linter reads only
the inventory — so a shallow clone (a session in the cloud) gives the verdict a station with the
full history gives. A text shortened or changed stops matching its line and is new; the list
only shrinks (`old-texts prune`).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from typing import Callable

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = "text_length.yaml"
OLD_TEXTS_FILE = "text_length_old.txt"   # beside the settings unless `old_texts:` names another

VARIANTS = ("report", "a", "b")  # not "off": YAML reads an unquoted off as false
TASK_TITLE, DECISION_TITLE, FILE_DESCRIPTION, CLOSED_ROW = (
    "task_title", "decision_title", "file_description", "status_closed_row")
KINDS = (TASK_TITLE, DECISION_TITLE, FILE_DESCRIPTION, CLOSED_ROW)
COMMIT_TITLE = "commit_title"            # over it: a warning
COMMIT_TITLE_MAX = "commit_title_max"    # over it: the hook refuses

# What each kind is called in a message, and what the author is told to do about it.
LABELS = {
    TASK_TITLE: ("task title", "shorten the title to a headline; the detail belongs in the task body"),
    DECISION_TITLE: ("decision title", "shorten the title (an ordinary edit, the decision itself does not change); the detail belongs under `Decision`"),
    FILE_DESCRIPTION: ("file description", "one sentence — what the file is and when to open it; the rest belongs in the file"),
    CLOSED_ROW: ("closed row", "a headline plus a link into data/, not the detail"),
}

CLOSED_ICON = "🟢"
REFUSED = 3                 # the exit code with which the commit-title check refuses, as notify/check_commit.py
ELLIPSIS = "…"
GROUP_EXAMPLES = 3          # paths named in a grouped finding
AUTO_START, AUTO_END = "<!-- AUTO:START -->", "<!-- AUTO:END -->"

# The inventory of old overruns: one letter per kind, and the length of the digest of a text — 40 bits,
# against a few thousand lines: two different texts of one file sharing a digest is not a real risk.
KIND_CODES = {TASK_TITLE: "t", DECISION_TITLE: "d", FILE_DESCRIPTION: "f", CLOSED_ROW: "r"}
CODE_KINDS = {code: kind for kind, code in KIND_CODES.items()}
DIGEST_CHARS = 10
META_BASELINE, META_LIMITS = "# baseline_commit: ", "# limits: "


class SettingsError(Exception):
    """text_length.yaml cannot be read or does not make sense."""


@dataclass(frozen=True)
class Settings:
    variant: str
    baseline: str
    limits: dict
    guard: int
    decisions_dir: str
    exclude: tuple
    path: str = ""
    enforce_commit_title: bool = False
    old_texts: str = OLD_TEXTS_FILE

    def limit(self, kind: str) -> int:
        return self.limits[kind]

    def old_texts_path(self) -> str:
        """The inventory of old overruns: `old_texts` beside the settings file (an absolute path as it is)."""
        return os.path.join(os.path.dirname(self.path) or HERE, self.old_texts)


def load_settings(path: str) -> Settings:
    try:
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise SettingsError(f"{path} cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise SettingsError(f"{path} is not a map of fields")
    variant = raw.get("variant")
    if variant not in VARIANTS:
        raise SettingsError(f"{path}: `variant` is {variant!r}, must be one of {', '.join(VARIANTS)}")
    limits = raw.get("limits") or {}
    for key in (COMMIT_TITLE, COMMIT_TITLE_MAX) + KINDS:
        value = limits.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise SettingsError(f"{path}: `limits.{key}` must be a positive whole number")
    if limits[COMMIT_TITLE_MAX] < limits[COMMIT_TITLE]:
        raise SettingsError(f"{path}: `limits.commit_title_max` is below `limits.commit_title` — "
                            "the refusal would come before the warning")
    guard = raw.get("commit_title_guard", 60)
    if not isinstance(guard, int) or guard <= 0 or guard > limits[COMMIT_TITLE]:
        raise SettingsError(f"{path}: `commit_title_guard` must be a positive number not above "
                            f"`limits.commit_title` — the hook starts Python only for a longer title")
    baseline = str(raw.get("baseline_commit") or "")
    enforce = raw.get("enforce_commit_title", False)
    if not isinstance(enforce, bool):
        raise SettingsError(f"{path}: `enforce_commit_title` must be true or false")
    exclude = tuple(sorted((raw.get("exclude") or {}).keys()))
    old_texts = raw.get("old_texts") or OLD_TEXTS_FILE
    if not isinstance(old_texts, str):
        raise SettingsError(f"{path}: `old_texts` must be a file name — the inventory of old overruns")
    return Settings(variant, baseline, dict(limits), guard,
                    str(raw.get("decisions_dir_name") or "decisions"), exclude, path, enforce, old_texts)


def read_settings(path: str | None = None) -> Settings:
    return load_settings(path or os.path.join(HERE, SETTINGS_FILE))


def fit(text: str, limit: int, parts: tuple = ()) -> str:
    """`text` cut to at most `limit` characters, with an ellipsis where something was cut — for
    a script that composes a title whose full text goes to the body. It cuts at the last of the
    separators in `parts` (the joints of a summary, e.g. "; ") when one lies in the second half,
    else at a word boundary in the last fifth, else inside a word."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    room = text[:limit - 1]
    for separator in parts:
        at = room.rfind(separator)
        if at >= limit // 2:
            return room[:at].rstrip() + ELLIPSIS
    space = room.rfind(" ")
    if space >= limit * 4 // 5:
        room = room[:space]
    return room.rstrip(" ,;:—-(") + ELLIPSIS


def subject_of(message: str) -> str:
    """The first line of a commit message file that git would keep: not blank, not a comment."""
    for line in message.splitlines():
        if line.strip() and not line.startswith("#"):
            return line.rstrip()
    return ""


def commit_title_problem(subject: str, settings: Settings) -> tuple[str, str] | None:
    """What is wrong with a commit title, if anything: ("warn" | "refuse", text for the author).
    Over `commit_title` it is a warning — the agent shortens the title, and may leave a longer one
    in a situation that calls for it; over `commit_title_max` the hook refuses."""
    n = len(subject)
    limit, ceiling = settings.limit(COMMIT_TITLE), settings.limit(COMMIT_TITLE_MAX)
    if n <= limit:
        return None
    advice = (f"nazwij w pierwszej linii efekt, a szczegóły (pliki, liczby, powody) przenieś do treści commita, "
              f"po pustej linii. Dziś: „{fit(subject, 70)}”")
    if n > ceiling:
        return "refuse", (f"✖ commit-msg: tytuł commita ma {n} znaków, a ponad {ceiling} hak go odrzuca. "
                          f"Skróć poniżej {limit} znaków — {advice}")
    return "warn", (f"⚠ commit-msg: tytuł commita ma {n} znaków — skróć poniżej {limit} znaków: {advice}. "
                    f"Commit przechodzi; zostaw dłuższy tylko w ważnej sytuacji (ponad {ceiling} znaków hak odrzuca).")


# --- reading the texts ------------------------------------------------------------------

def git(root: str, *args: str, check: bool = True) -> bytes:
    proc = subprocess.run(["git", "-C", root, *args], capture_output=True)
    if check and proc.returncode != 0:
        raise OSError(proc.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
    return proc.stdout if proc.returncode == 0 else b""


def repo_files(root: str) -> list[str]:
    """Files git sees in the working tree — tracked and new-not-ignored — that exist on disk."""
    out = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    paths = sorted({p for p in out.decode("utf-8", "replace").split("\0") if p})
    return [p for p in paths if os.path.isfile(os.path.join(root, p))]


def header_field(text: str, key: str) -> str | None:
    """A string field of the YAML header; None when there is no header, no such field, or the
    header does not parse (other checks report a broken header)."""
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None
    try:
        data = yaml.load(text[3:end], Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    except (yaml.YAMLError, ValueError):
        return None
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


# The task contract's home in every repository from the template; its `status_columns` (D6) says
# which cell of a board's row holds the state, and so which rows are closed.
TASK_CONTRACT = os.path.join("tools", "tasks", "schema.yaml")
BOARD_ROWS_FILE = os.path.join(HERE, os.pardir, "tasks", "board_rows.py")
_COLUMNS: dict[str, dict | None] = {}
_BOARD_ROWS: list = []


def status_columns(root: str | None) -> dict | None:
    """The `status_columns` of the task contract of `root`, or None — no root, no contract, no key,
    or a value that is not a mapping with a whole-number `state` (the registry's tools report that)."""
    if not root:
        return None
    key = os.path.realpath(root)
    if key not in _COLUMNS:
        value = None
        try:
            with open(os.path.join(root, TASK_CONTRACT), encoding="utf-8") as fh:
                data = yaml.safe_load(fh)
            found = data.get("status_columns") if isinstance(data, dict) else None
            if isinstance(found, dict) and isinstance(found.get("state"), int):
                value = found
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            pass
        _COLUMNS[key] = value
    return _COLUMNS[key]


def _board_rows():
    """board_rows.py beside the registry's tools, loaded once; None when it will not load."""
    if not _BOARD_ROWS:
        module = None
        try:
            spec = importlib.util.spec_from_file_location("text_length_board_rows", BOARD_ROWS_FILE)
            if spec is not None and spec.loader is not None:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
        except Exception:  # noqa: BLE001 — any failure to load reads the state cell here instead
            module = None
        _BOARD_ROWS.append(module)
    return _BOARD_ROWS[0]


def is_closed_row(stripped: str, columns: dict | None = None) -> bool:
    """A closed (🟢) row: under the contract's `status_columns` the one rule of board_rows
    (`green_row`, the mark in the state cell) — the rule the linter's #16 and #17 and the close pass
    read; without the key cell 0 equal to 🟢, as always."""
    if columns:
        module = _board_rows()
        if module is not None:
            return module.green_row(stripped, columns) is not None
        row = [c.strip() for c in stripped.strip("|").split("|")]
        return columns["state"] < len(row) and CLOSED_ICON in row[columns["state"]]
    return stripped.strip("|").split("|", 1)[0].strip() == CLOSED_ICON


def closed_rows(text: str, columns: dict | None = None) -> list[str]:
    """The closed (🟢) rows of a board's hand-written part — the whole table line, stripped; which
    rows are closed is `is_closed_row` under `columns` (the contract's `status_columns`)."""
    rows, inside = [], False
    for line in text.splitlines():
        if AUTO_START in line:
            inside = True
            continue
        if AUTO_END in line:
            inside = False
            continue
        stripped = line.strip()
        if inside or not stripped.startswith("|"):
            continue
        if is_closed_row(stripped, columns):
            rows.append(stripped)
    return rows


@dataclass(frozen=True)
class Text:
    kind: str
    path: str       # repository-relative, forward slashes
    value: str
    limit: int


def _is_listed_name(name: str) -> bool:
    return name.endswith(".md") and not name.startswith("_") and name.lower() != "readme.md"


def catalog_scope(root: str) -> list[str]:
    """The files that owe a `description`: the ones the catalog tool lists, exemptions left
    out — its definition, not a second one (tools/catalog/catalog_core.py)."""
    catalog_dir = os.path.join(root, "tools", "catalog")
    core_file = os.path.join(catalog_dir, "catalog_core.py")
    if not os.path.isfile(core_file):
        return []           # a repository without the catalog tool owes no descriptions
    spec = importlib.util.spec_from_file_location("text_length_catalog_core", core_file)
    if spec is None or spec.loader is None:
        raise OSError(f"{core_file} cannot be loaded as a module")
    sys.path.insert(0, catalog_dir)
    try:
        core = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = core          # a dataclass looks its module up here
        spec.loader.exec_module(core)
        from pathlib import Path
        rules = core.load_rules(Path(root))
        if not rules.listed_dirs:
            return []
        repo = core.Repo.load(rules)
        tree = core.WorkTree(rules.root)
        paths: list[str] = []
        for entity in repo.entities:
            paths += [r.rel for r in core.scope_files(tree, rules, repo, entity) if not rules.excluded(r.rel)]
        return sorted(set(paths))
    finally:
        sys.path.remove(catalog_dir)


def collect(root: str, settings: Settings, catalog_paths: list[str] | None = None,
            files: list[str] | None = None, columns_root: str | None = None) -> list[Text]:
    """Every text the standard bounds, with its limit. `catalog_paths` are the files that owe a
    description (default: asked of the catalog tool); `files` the repository files (default: git's);
    `columns_root` the repository whose task contract says which rows are closed (default: `root` —
    a tree of staged files holds no contract of its own)."""
    files = repo_files(root) if files is None else files
    columns = status_columns(columns_root or root)
    if catalog_paths is None:
        catalog_paths = catalog_scope(root)
    catalog = set(catalog_paths)
    decisions = re.compile(rf"(^|/){re.escape(settings.decisions_dir)}/([^/]+)$")
    tasks = re.compile(r"(^|/)tasks/([^/]+)$")
    out: list[Text] = []
    for path in files:
        if any(path.startswith(prefix) for prefix in settings.exclude):
            continue
        name = path.rsplit("/", 1)[-1]
        wanted: list[tuple[str, Callable[[str], list[str]]]] = []
        m = tasks.search(path)
        if m and _is_listed_name(m.group(2)):
            wanted.append((TASK_TITLE, lambda t: [v] if (v := header_field(t, "title")) is not None else []))
        m = decisions.search(path)
        if m and _is_listed_name(m.group(2)):
            wanted.append((DECISION_TITLE, lambda t: [v] if (v := header_field(t, "title")) is not None else []))
        if path in catalog:
            wanted.append((FILE_DESCRIPTION, lambda t: [v] if (v := header_field(t, "description")) is not None else []))
        if name == "status.md":
            wanted.append((CLOSED_ROW, lambda t: closed_rows(t, columns)))
        if not wanted:
            continue
        try:
            with open(os.path.join(root, path), encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        for kind, extract in wanted:
            for value in extract(text):
                out.append(Text(kind, path, value, settings.limit(kind)))
    return out


# --- old or new: the history, asked once ------------------------------------------------

class Baseline:
    """What git says was already there at `baseline_commit` — asked only to make the inventory
    of old overruns (`old-texts generate`); the linter reads the inventory, never the history.

    A file untouched since it is old in every text; a file moved without a change likewise; a
    file changed since is read at the baseline and each text compared. An old blob is read only
    for a text that is over its limit and sits in a file changed since — a handful, not the base.
    """

    def __init__(self, root: str, commit: str):
        self.root, self.commit = root, commit
        self.error: str | None = None
        self.changes: dict[str, tuple[str, str]] = {}   # path now -> (status letter+score, path at baseline)
        self.untracked: set[str] = set()
        self._blobs: dict[str, str | None] = {}
        try:
            if not commit:
                raise OSError("`baseline_commit` is empty")
            git(self.root, "cat-file", "-e", f"{commit}^{{commit}}")
            parts = git(self.root, "diff", "--name-status", "-z", "--find-renames=100%", commit).decode("utf-8", "replace").split("\0")
            i = 0
            while i < len(parts) and parts[i]:
                code = parts[i]
                if code[0] in "RC":
                    self.changes[parts[i + 2]] = (code, parts[i + 1])
                    i += 3
                else:
                    self.changes[parts[i + 1]] = (code, parts[i + 1])
                    i += 2
            self.untracked = {p for p in git(self.root, "ls-files", "-z", "--others", "--exclude-standard")
                              .decode("utf-8", "replace").split("\0") if p}
        except OSError as exc:
            self.error = f"baseline commit {commit or '(none)'} cannot be read: {exc}"

    def blob(self, path: str) -> str | None:
        if path not in self._blobs:
            raw = git(self.root, "show", f"{self.commit}:{path}", check=False)
            try:
                self._blobs[path] = raw.decode("utf-8") if raw else None
            except UnicodeDecodeError:
                self._blobs[path] = None
        return self._blobs[path]

    def is_old(self, path: str, value: str, extract: Callable[[str], list[str]]) -> bool:
        if self.error is not None:
            raise OSError(self.error)   # an unreadable history must never turn into "everything is old"
        if path in self.untracked:
            return False
        change = self.changes.get(path)
        if change is None:
            return True
        code, old_path = change
        if code == "R100":
            return True
        if code[0] == "A":
            return False
        old = self.blob(old_path)
        return old is not None and value in extract(old)


def extractor(kind: str, root: str | None = None) -> Callable[[str], list[str]]:
    """How a text of `kind` is read out of a file; the closed rows under the task contract of `root`."""
    if kind == CLOSED_ROW:
        columns = status_columns(root)
        return lambda text: closed_rows(text, columns)
    key = "description" if kind == FILE_DESCRIPTION else "title"
    return lambda text: [v] if (v := header_field(text, key)) is not None else []


# --- old or new: the inventory ------------------------------------------------------------

def digest(value: str) -> str:
    """The short digest by which the inventory knows a text: the start of its SHA-256 (UTF-8)."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:DIGEST_CHARS]


def generate_old_texts(root: str, settings: Settings, texts: list[Text] | None = None) -> set:
    """The inventory as git history makes it: every text over its limit that `Baseline` finds
    unchanged since `baseline_commit`, as (path, kind, digest). Raises OSError when the history
    cannot answer (a shallow clone, a baseline commit missing) — an inventory is never guessed."""
    baseline = Baseline(root, settings.baseline)
    if baseline.error:
        raise OSError(baseline.error)
    texts = collect(root, settings) if texts is None else texts
    return {(t.path, t.kind, digest(t.value)) for t in texts
            if len(t.value) > t.limit and baseline.is_old(t.path, t.value, extractor(t.kind, root))}


OLD_TEXTS_HEADER = """\
# Old overruns of the length standard: every text that was over its limit and
# already there at `baseline_commit` of text_length.yaml. Variant `a` reports these as one grouped
# WARN per entity and kind instead of an ERROR each. The linter reads this file and not git history,
# so a shallow clone (a session in the cloud) gives the verdict a station with the full history gives.
# Made by `tools/py tools/context-lint/text_length.py old-texts generate` on a station with the full
# history; never edited by hand. The list only shrinks: a text shortened or changed stops matching
# its line and counts as new, and `old-texts prune --write` drops such lines without the history.
# Made again only when `baseline_commit` moves or a limit is lowered — the linter says when.
# A text whose file moved (nothing lies at its old path any more) and kept its value stays old.
# Format: a line ending in `/` names a folder; under it one line per text: <kind> <digest> <file>,
# kind t task title, d decision title, f file description, r closed row of a board; digest: the
# first 10 hex characters of the SHA-256 of the text (UTF-8).
"""


def render_old_texts(entries, settings: Settings) -> str:
    """The inventory file: the header, the baseline and limits it was made with, then the texts
    folder by folder — sorted, so the same entries always give the same bytes."""
    lines = [OLD_TEXTS_HEADER.rstrip("\n"), META_BASELINE + settings.baseline,
             META_LIMITS + " ".join(f"{kind}={settings.limit(kind)}" for kind in sorted(KINDS))]
    folder = None
    for parent, name, code, value in sorted((p.rpartition("/")[0], p.rpartition("/")[2], KIND_CODES[k], d)
                                            for p, k, d in entries):
        if parent != folder:
            lines.append((parent or ".") + "/")
            folder = parent
        lines.append(f"{code} {value} {name}")
    return "\n".join(lines) + "\n"


def parse_old_texts(text: str) -> tuple[set, dict]:
    """(entries, what the file says it was made with: `baseline_commit`, `limits`) — ValueError
    names the first line that is neither a comment, a folder nor an entry."""
    entries, meta, folder = set(), {}, None
    pattern = re.compile(rf"([{''.join(CODE_KINDS)}]) ([0-9a-f]{{{DIGEST_CHARS}}}) (.+)")
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        if line.startswith("#"):
            if line.startswith(META_BASELINE):
                meta["baseline_commit"] = line[len(META_BASELINE):].strip()
            elif line.startswith(META_LIMITS):
                meta["limits"] = line[len(META_LIMITS):].strip()
            continue
        if line.endswith("/"):
            folder = "" if line == "./" else line[:-1]
            continue
        m = pattern.fullmatch(line)
        if m is None or folder is None:
            raise ValueError(f"line {n} is neither a comment, a folder nor an entry: {line[:60]!r}")
        name = m.group(3)
        entries.add((f"{folder}/{name}" if folder else name, CODE_KINDS[m.group(1)], m.group(2)))
    return entries, meta


def _made_with_problem(meta: dict, settings: Settings) -> str | None:
    """Why an inventory does not fit the settings: made from another baseline, or with a limit
    higher than today's — a text between the two limits would be missing from it."""
    if "baseline_commit" not in meta or "limits" not in meta:
        return "it does not say which baseline and limits it was made with"
    if meta["baseline_commit"] != settings.baseline:
        return (f"it was made from baseline {meta['baseline_commit'][:9] or '(none)'}, "
                f"the settings name {settings.baseline[:9] or '(none)'}")
    for pair in meta["limits"].split():
        kind, _, number = pair.partition("=")
        if kind in KINDS and number.isdigit() and int(number) > settings.limit(kind):
            return f"it was made with the {kind} limit {number}, the settings now say {settings.limit(kind)}"
    return None


class OldTexts:
    """The inventory of old overruns of one repository, read from the file beside the settings.

    A text is old when its (path, kind, digest) has a line, or when a line holds its kind and
    digest under a path where no file lies any more — the file moved, the text kept its value.
    `error` says why the inventory cannot be used (missing, unreadable, made with other settings);
    then every overrun counts as old and the linter says so once, as an ERROR — never silently.
    """

    def __init__(self, root: str, entries=(), error: str | None = None, path: str = ""):
        self.root, self.path, self.error = root, path, error
        self.entries = set(entries)
        self._at: dict[tuple[str, str], set] = {}
        self._where: dict[tuple[str, str], set] = {}
        for p, kind, d in self.entries:
            self._at.setdefault((p, kind), set()).add(d)
            self._where.setdefault((kind, d), set()).add(p)

    @classmethod
    def load(cls, root: str, settings: Settings) -> "OldTexts":
        path = settings.old_texts_path()
        shown = _shown(root, path)
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except FileNotFoundError:
            return cls(root, error=f"the inventory of old overruns {shown} is missing", path=path)
        except (OSError, UnicodeDecodeError) as exc:
            return cls(root, error=f"the inventory of old overruns {shown} cannot be read: {exc}", path=path)
        try:
            entries, meta = parse_old_texts(text)
        except ValueError as exc:
            return cls(root, error=f"the inventory of old overruns {shown} does not parse: {exc}", path=path)
        problem = _made_with_problem(meta, settings)
        if problem:
            return cls(root, error=f"the inventory of old overruns {shown} does not fit the settings: {problem}", path=path)
        return cls(root, entries, path=path)

    def is_old(self, path: str, kind: str, value: str) -> bool:
        if self.error is not None:
            return True          # unknown: reported once as a configuration problem, not as 2000 errors
        d = digest(value)
        if d in self._at.get((path, kind), ()):
            return True
        return any(not os.path.isfile(os.path.join(self.root, p)) for p in self._where.get((kind, d), ()))

    def still_in_file(self, path: str, kind: str, d: str, limit: int) -> bool:
        """The file still holds the text over its limit, though no check collects it today (it left
        the catalog's scope, say) — its line stays, the text was not shortened."""
        try:
            with open(os.path.join(self.root, path), encoding="utf-8") as fh:
                values = extractor(kind, self.root)(fh.read())
        except (OSError, UnicodeDecodeError):
            return False
        return any(len(v) > limit and digest(v) == d for v in values)

    def prune(self, texts: list[Text], settings: Settings) -> tuple[set, list, list]:
        """What stays of the inventory against the texts of today: (entries kept, lines dropped,
        lines moved as (old entry, new entry)). A line whose text is gone from its file or within
        its limit is dropped; a line whose file moved is moved to the one text that carries its
        value now, and kept as it is when several do. Nothing is added — only the history may add
        a line."""
        over = {(t.path, t.kind, digest(t.value)) for t in texts if len(t.value) > t.limit}
        unclaimed: dict[tuple[str, str], list[str]] = {}
        for p, kind, d in over - self.entries:
            unclaimed.setdefault((kind, d), []).append(p)
        kept, dropped, moved = set(), [], []
        for entry in sorted(self.entries):
            p, kind, d = entry
            if entry in over:
                kept.add(entry)
                continue
            if os.path.isfile(os.path.join(self.root, p)):
                if self.still_in_file(p, kind, d, settings.limit(kind)):
                    kept.add(entry)
                else:
                    dropped.append(entry)
                continue
            carriers = unclaimed.get((kind, d), [])
            if len(carriers) == 1:
                new = (carriers[0], kind, d)
                kept.add(new)
                moved.append((entry, new))
            elif carriers:
                kept.add(entry)
            else:
                dropped.append(entry)
        return kept, dropped, moved


# --- the verdict -------------------------------------------------------------------------

@dataclass(frozen=True)
class Overrun:
    text: Text
    old: bool

    @property
    def length(self) -> int:
        return len(self.text.value)


class Context:
    """The settings and the inventory of old overruns of one repository, shared by the checks."""

    def __init__(self, root: str, settings: Settings, old_texts: OldTexts | None = None):
        self.root, self.settings = root, settings
        self.old_texts = old_texts if old_texts is not None else OldTexts.load(root, settings)

    def level(self, old: bool) -> str:
        v = self.settings.variant
        if v == "report":
            return "WARN"
        if v == "b":
            return "ERROR"
        return "WARN" if old else "ERROR"

    def overrun(self, text: Text) -> Overrun | None:
        if len(text.value) <= text.limit:
            return None
        return Overrun(text, self.old_texts.is_old(text.path, text.kind, text.value))

    def overruns(self, texts: list[Text]) -> list[Overrun]:
        return [o for o in map(self.overrun, texts) if o is not None]

    def row_level(self, path: str, row: str) -> str:
        """The level of one oversized closed row of a board — check #17 asks for it."""
        old = self.old_texts.is_old(path, CLOSED_ROW, row)
        return self.level(old)


_CONTEXTS: dict[tuple[str, str], Context | None] = {}


def context(root: str, settings_path: str | None = None) -> Context | None:
    """The context of `root`; None when its settings do not exist (the standard is not set up
    there) or do not load — a broken settings file is reported by `settings_finding`."""
    path = settings_path or os.path.join(HERE, SETTINGS_FILE)
    key = (os.path.realpath(root), os.path.realpath(path))
    if key not in _CONTEXTS:
        try:
            _CONTEXTS[key] = Context(root, load_settings(path))
        except SettingsError:
            _CONTEXTS[key] = None
    return _CONTEXTS[key]


def forget() -> None:
    """For tests: the next `context()` reads again, the task contract's columns too."""
    _CONTEXTS.clear()
    _COLUMNS.clear()


def group_of(path: str) -> str:
    parts = path.split("/")
    if parts[0] == "departments" and len(parts) > 2:
        return "/".join(parts[:2])
    return parts[0] if len(parts) > 1 else path


def lint_findings(ctx: Context, texts: list[Text], finding: Callable, in_scope: Callable[[str], bool]) -> list:
    """Findings for the titles and descriptions: a new text one by one, old ones grouped per
    kind and entity (they are many, and none is anybody's to fix first) — unless the variant
    makes every overrun an error, when each is a finding of its own."""
    settings = ctx.settings
    out = []
    if ctx.old_texts.error:
        where = ctx.old_texts.path or settings.old_texts_path()
        out.append(finding("WARN" if settings.variant == "report" else "ERROR", "text-length", _shown(ctx.root, where),
                           f"{ctx.old_texts.error} — make it on a station with the full history: "
                           f"tools/py tools/context-lint/text_length.py old-texts generate; "
                           f"until then every overrun is reported as old"))
    grouped: dict[tuple[str, str], list[Overrun]] = {}
    for o in ctx.overruns([t for t in texts if t.kind != CLOSED_ROW and in_scope(t.path)]):
        label, advice = LABELS[o.text.kind]
        if o.old and settings.variant != "b":
            grouped.setdefault((o.text.kind, group_of(o.text.path)), []).append(o)
            continue
        suffix = " (old text, but the variant blocks every overrun)" if o.old else ""
        out.append(finding(ctx.level(o.old), "text-length", o.text.path,
                           f"{label} is {o.length} characters (limit {o.text.limit}){suffix} — {advice}"))
    for (kind, group), items in sorted(grouped.items()):
        label, _ = LABELS[kind]
        limit = items[0].text.limit
        examples = ", ".join(o.text.path for o in items[:GROUP_EXAMPLES])
        out.append(finding("WARN", "text-length", group,
                           f"{len(items)} old {label}s over {limit} characters, unchanged since the baseline commit "
                           f"{settings.baseline[:9]} (not blocking under variant {settings.variant}) — e.g. {examples}; "
                           f"all of them: tools/py tools/context-lint/text_length.py list --kind {kind} --path {group}"))
    return out


# --- command line ------------------------------------------------------------------------

def _settings_or_exit() -> Settings:
    try:
        return read_settings()
    except SettingsError as exc:
        print(f"text_length: {exc}", file=sys.stderr)
        raise SystemExit(2)


def _context_or_exit(root: str) -> Context:
    return Context(root, _settings_or_exit())


def _repo_root() -> str:
    return git(HERE, "rev-parse", "--show-toplevel").decode().strip()


def cmd_list(args) -> int:
    root = _repo_root()
    ctx = _context_or_exit(root)
    texts = [t for t in collect(root, ctx.settings) if (not args.kind or t.kind == args.kind)
             and (not args.path or t.path.startswith(args.path.rstrip("/") + "/") or t.path == args.path)]
    for o in sorted(ctx.overruns(texts), key=lambda o: (o.text.kind, o.text.path)):
        status = "old" if o.old else "new"
        if args.only and args.only != status:
            continue
        print(f"{o.text.kind}\t{status}\t{o.length}/{o.text.limit}\t{o.text.path}")
    if ctx.old_texts.error:
        print(f"text_length: {ctx.old_texts.error} — every overrun is shown as old", file=sys.stderr)
    return 0


def cmd_summary(args) -> int:
    root = _repo_root()
    ctx = _context_or_exit(root)
    texts = collect(root, ctx.settings)
    over = ctx.overruns(texts)
    print(f"baseline {ctx.settings.baseline[:9]}; variant now: {ctx.settings.variant}")
    print(f"{'kind':<20}{'limit':>6}{'texts':>7}{'over':>6}{'old':>6}{'new':>6}")
    new_total = old_total = 0
    for kind in KINDS:
        of_kind = [t for t in texts if t.kind == kind]
        o = [x for x in over if x.text.kind == kind]
        old = sum(1 for x in o if x.old)
        new_total += len(o) - old
        old_total += old
        print(f"{kind:<20}{ctx.settings.limit(kind):>6}{len(of_kind):>7}{len(o):>6}{old:>6}{len(o) - old:>6}")
    print(f"variant a: {new_total} errors (new or changed texts), {old_total} warnings (old, grouped)")
    print(f"variant b: {new_total + old_total} errors")
    if ctx.old_texts.error:
        print(f"old-text inventory: {ctx.old_texts.error} — every overrun is counted as old")
    else:
        _, dropped, moved = ctx.old_texts.prune(texts, ctx.settings)
        print(f"old-text inventory: {len(ctx.old_texts.entries)} lines, {len(dropped)} no longer match a text, "
              f"{len(moved)} follow a moved file" + (" — old-texts prune --write" if dropped or moved else ""))
    return 0


def _shown(root: str, path: str) -> str:
    """`path` as a person reads it: from the repository root, or whole where no relative path exists — on
    Windows between two drives (the temporary folder of the pre-commit gate on C:, the repository on D:),
    where os.path.relpath raises ValueError. A relative path is shown as it is."""
    if not os.path.isabs(path):
        return path
    try:
        return os.path.relpath(path, root).replace(os.sep, "/")
    except ValueError:
        return path.replace(os.sep, "/")


def cmd_old_texts_generate(args) -> int:
    """The inventory made from git history at `baseline_commit`: written where the settings
    point (or to --output), refused where the history cannot answer."""
    root = _repo_root()
    settings = _settings_or_exit()
    try:
        entries = generate_old_texts(root, settings)
    except OSError as exc:
        print(f"text_length: {exc} — the inventory needs the full history (git fetch --unshallow)", file=sys.stderr)
        return 2
    target = args.output or settings.old_texts_path()
    text = render_old_texts(entries, settings)
    with open(target, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    print(f"{len(entries)} old overruns from baseline {settings.baseline[:9]} written to "
          f"{_shown(root, os.path.abspath(target))} ({len(text.encode('utf-8'))} bytes)")
    return 0


def cmd_old_texts_prune(args) -> int:
    """Lines of the inventory whose text is gone or no longer over its limit, and lines whose file
    moved; with --write the inventory without the first and with the second at the new path."""
    root = _repo_root()
    ctx = _context_or_exit(root)
    if ctx.old_texts.error:
        print(f"text_length: {ctx.old_texts.error} — make it with `old-texts generate` first", file=sys.stderr)
        return 2
    kept, dropped, moved = ctx.old_texts.prune(collect(root, ctx.settings), ctx.settings)
    for path, kind, _ in dropped:
        print(f"drop\t{kind}\t{path}")
    for (old, _, _), (new, kind, _) in moved:
        print(f"move\t{kind}\t{old} -> {new}")
    if args.write and (dropped or moved):
        with open(ctx.old_texts.path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_old_texts(kept, ctx.settings))
    print(f"{len(dropped)} dropped, {len(moved)} moved, {len(kept)} kept"
          + ("" if args.write or not (dropped or moved) else " — nothing written without --write"))
    return 0


def check_message(message: str, settings: Settings) -> tuple[int, str]:
    """The commit-msg hook's verdict on a commit message: (exit code, text for the author) — the
    text is a warning with exit 0 over the first limit and a refusal with exit 3 over the second.
    While `enforce_commit_title` is off a long title passes with nothing said."""
    problem = commit_title_problem(subject_of(message), settings)
    if problem is None or not settings.enforce_commit_title:
        return 0, ""
    kind, text = problem
    return (REFUSED if kind == "refuse" else 0), text


def cmd_commit_title(args) -> int:
    try:
        settings = read_settings()
    except SettingsError as exc:
        print(f"⚠ commit-msg: {exc} — długość tytułu niesprawdzona", file=sys.stderr)
        return 0
    try:
        with open(args.file, encoding="utf-8", errors="replace") as fh:
            message = fh.read()
    except OSError:
        return 0
    code, text = check_message(message, settings)
    if text:
        print(text, file=sys.stderr)
    return code


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="The length standard of the texts the system writes.")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("summary", help="overruns per kind, and what each variant would make of them")
    s.set_defaults(run=cmd_summary)
    l = sub.add_parser("list", help="the overruns, one per line: kind, old|new, length/limit, path")
    l.add_argument("--kind", choices=KINDS)
    l.add_argument("--path", help="only texts under this path")
    l.add_argument("--only", choices=("old", "new"))
    l.set_defaults(run=cmd_list)
    c = sub.add_parser("commit-title", help="check the first line of a commit message file (the commit-msg hook)")
    c.add_argument("file")
    c.set_defaults(run=cmd_commit_title)
    o = sub.add_parser("old-texts", help="the inventory of old overruns the linter reads instead of git history")
    osub = o.add_subparsers(dest="action", required=True)
    g = osub.add_parser("generate", help="make the inventory from git history at baseline_commit (needs the full history)")
    g.add_argument("--output", help="write here instead of beside the settings")
    g.set_defaults(run=cmd_old_texts_generate)
    p = osub.add_parser("prune", help="lines whose text is gone or moved; --write rewrites the inventory without them")
    p.add_argument("--write", action="store_true")
    p.set_defaults(run=cmd_old_texts_prune)
    args = ap.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
