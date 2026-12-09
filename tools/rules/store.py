"""
Rule stores — discovery, loading and validation shared by validate.py and view.py.

A rule store is a YAML file holding the rules of one rule home: a header plus a list of
records in the six-field shape (content, scope, anti-scope, exception path, source signal,
home) with a state and a counter. The contract is described in README.md next to this file.

A rule that stopped binding is `withdrawn`: it keeps its record, says since when
(`withdrawn_on`) and what replaced it (`replaced_by`, the ids of its successors in the same home — or an empty list
and one sentence why, `withdrawn_reason`); each successor names it back in `replaces`. The links are checked both ways
within the home.

A record that stopped binding — `withdrawn` or `refused` — lies in the home's **archive**, the file beside the store
named after it (`rules.yaml` → `rules.archive.yaml`, `<name>.yaml` → `<name>.archive.yaml`), with its own signature
`schema: rule-archive/1`, the store's `home` and records of the same shape (README.md
next to this file, "The archive"). An archive is never a store: discovery never counts it as one, and reading a store
never opens it — `load` and `load_all` read the store alone, so the session-start hooks, the home's view and `collect.py`
never read an archive. A tool that needs the records that stopped binding reads the archive by
name: `check_archive` (the validator, the change and counter scripts), `load_archive` (a rule looked up by its id).

Discovery is by name and by signature, never by a list:
  - every `rules.yaml` in the repository is a candidate; it is a store when its header
    carries `schema: rule-store/1`, and a file of another contract that merely shares
    the name (e.g. the finance classification rules) is reported as skipped;
  - any other `.yaml` / `.yml` whose first lines declare the same signature is a store
    that is not yet in its home, and must say where it is going (`target_home`);
  - a file named `<name>.archive.yaml` (or `.yml`), or one whose first lines declare
    `schema: rule-archive/1`, is an archive — found apart (`discover_all`), never a store.

The covering role named in a store's header is checked against the people registry, read
through that registry's own reader (`tools/people/people_registry.py`), and resolved to the
people who hold it — so the agent can name who should answer a change of those rules.
"""

import importlib.util
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import yaml

# Stores are parsed with PyYAML's C loader (libyaml) when the interpreter's PyYAML carries it —
# the same values as `yaml.safe_load`, which always takes the pure-Python parser, at 11-16 times
# the speed (measured 15.10.2026); the session-start hooks read two stores through view.py in
# every session. Else SafeLoader, as on the copy bundled in tools/_vendor/, which ships without
# libyaml. Through libyaml, a store that does not parse is reported in libyaml's words.
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

STORE_NAME = "rules.yaml"
SIGNATURE_KEY = "schema"
SIGNATURE = "rule-store/1"
SIGNATURE_RX = re.compile(r"^schema:\s*[\"']?rule-store/", re.M)
SIGNATURE_HEAD_BYTES = 4096
# The signature and keys before 22.10.2026, when the schema took English names: a file that
# still carries them is a store in the old shape — found like any store, so that validation fails on it
# instead of the store vanishing from every view.
LEGACY_SIGNATURE_KEY = "schemat"
LEGACY_SIGNATURE_RX = re.compile(r"^schemat:\s*[\"']?magazyn-regul/", re.M)

# The archive beside a store: the records of the home that stopped binding.
ARCHIVE_SIGNATURE = "rule-archive/1"
ARCHIVE_SIGNATURE_RX = re.compile(r"^schema:\s*[\"']?rule-archive/", re.M)
ARCHIVE_INFIX = ".archive"
ARCHIVE_NAME = "rules.archive.yaml"     # the archive beside a `rules.yaml`: known by its name alone
ARCHIVE_HEADER_REQUIRED = ("schema", "home", "last_updated", "rules")
ARCHIVE_HEADER_OPTIONAL = ("description",)
ARCHIVE_SKIP = "a rule archive — read beside its store, never as a store (tools/rules/README.md, \"The archive\")"

# Directories never scanned. Hidden directories (.git, .claude with its worktrees, IDE link
# farms) are skipped as a class; the named ones are sealed or archived material and the
# published template, whose stores are checked where the template is consumed.
EXCLUDED_DIRS = {"template", "archive", "output", "communication", "_archive", "node_modules"}

ROOT_HOME = "foundation"  # the root store: the foundation; before 23.10.2026 `fundament`, before 06.10.2026 `repozytorium`
COMPANY_HOME = "company"

# The root home's name before 23.10.2026, when the fourth round of English names renamed it. A root store that
# still names it is a store in the old shape: every tool that reads stores says so, with the migration command, and
# refuses it — a store read as if it were new, or passed over in silence, would drop the foundation's rules from
# every session without a word (the same rule as the decisions tool's, tools/decisions/README.md "A file in the old shape").
LEGACY_ROOT_HOME = "fundament"
HOME_MIGRATION = ("the licensor's migration of the fourth round of names: "
                  "migruj_dom_regul.py . --write")
OLD_HOME_NOTE = f"old shape — home {LEGACY_ROOT_HOME} (now {ROOT_HOME}); migrate it: {HOME_MIGRATION}"


# What the fourth round of English names (23.10.2026) renamed in the stores besides the root home: the
# home of the store of good practices, and the marker of a field nobody has settled (`UNSETTLED`, below). A store that
# still carries an old name is in the old shape in the same way as a root store named `fundament`: the validator reports
# it with the command, the tools that read stores refuse it and no tool reads it as if it were new.
RENAMED_HOMES = {"tworzenie-nowych-elementow": "element-building"}
LEGACY_UNSETTLED = "nieustalone"
RENAME_MIGRATION = ("the licensor's migration of the fourth round of names: "
                    "migruj_reguly.py . --write")


class StoreShapeError(Exception):
    """A rule tool met a store in the old shape (or the old name of a home) and refuses to go on; the message says
    what to run."""


# Stores that bind in every session, wherever the work happens, in the order they apply: the
# foundation store at the root and the company store (the company layer — the
# company is the bag of rules no box holds, so it rides along with every conversation).
# Repository-relative paths: collect.py adds them for every path, autoload.py watches them
# for the Codex copy; the session-start hooks name their homes in .claude/settings.json.
ALWAYS_BINDING = (STORE_NAME, f"{COMPANY_HOME}/{STORE_NAME}")

STATES = ("proposed", "accepted", "refused", "withdrawn")
# The states that bind the agent (README.md, "States — what binds"); a refused record is the trace of a refusal and a
# withdrawn one the trace of a rule that bound and stopped.
BINDING_STATES = ("accepted", "proposed")
WITHDRAWN = "withdrawn"
REFUSED = "refused"
# The states of the records an archive holds — every state that binds no more; a binding rule lies in the store.
ARCHIVE_STATES = (REFUSED, WITHDRAWN)
SIGNAL_KINDS = (
    "rules-core",           # copied from the rules core (FOUNDATION.md, company/RULES.md)
    "decision",             # a row in a decision registry
    "operator-correction",  # the person corrected or instructed the agent
    "incident",             # an event observed in the work, lesson drawn by the agent
    "measurement",          # a measurement
    "element-catalogue",    # the `kiedy_nie` field of an element catalogue entry
    "audit-method",         # a check of the perspective audit method
)

HEADER_REQUIRED = ("schema", "home", "covering_role", "last_updated", "rules")
HEADER_OPTIONAL = ("description", "target_home")
RULE_FIELDS = (
    "id", "content", "scope", "anti_scope", "exception_path",
    "source_signal", "home", "state", "counter",
)
# Optional: `on_top: true` raises a rule to the top of every view by hand — the counter measures
# how often a rule's signal came back, not what breaking it costs, and a rule about an irreversible
# act may have counted 1 and still belong on top (04.10, the company layer).
# `replaces` — in a successor, the ids of the withdrawn rules it replaces; `withdrawn_on`, `replaced_by` and
# `withdrawn_reason` — only in a withdrawn record.
WITHDRAWAL_FIELDS = ("withdrawn_on", "replaced_by", "withdrawn_reason")
RULE_OPTIONAL = ("on_top", "replaces", *WITHDRAWAL_FIELDS)
TEXT_FIELDS = ("content", "scope", "anti_scope", "exception_path")
REGULATING_FIELDS = TEXT_FIELDS   # the four fields an edit may change
SIGNAL_FIELDS = ("kind", "source")
# `source` holds the first occurrence of the signal (where, with a date); `last`, once the signal came back, the most
# recent one — tools/rules/counter.py replaces it at every repeat instead of appending to `source`. A record written
# before 18.11.2026 may still hold every occurrence in `source` until its store is migrated (task example-department-1750).
SIGNAL_OPTIONAL = ("last",)

ID_RX = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
HOME_RX = re.compile(r"^[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*$")
ISO_DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
UNSETTLED = "unsettled"   # before 23.10.2026 `nieustalone` (LEGACY_UNSETTLED, above)


def default_root() -> Path:
    """Repository root: `git rev-parse --show-toplevel`, else the working directory."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout.strip()
        if out:
            return Path(out)
    except (OSError, subprocess.CalledProcessError):
        pass
    return Path.cwd()


def signed(head: str) -> bool:
    """The head of a file declares a store — in today's shape or in the one before 22.10.2026."""
    return bool(SIGNATURE_RX.search(head) or LEGACY_SIGNATURE_RX.search(head))


def _head(path: Path) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(SIGNATURE_HEAD_BYTES)
    except OSError:
        return ""


def has_signature(path: Path) -> bool:
    return signed(_head(path))


def archive_path(store_path: Path) -> Path:
    """The archive of the store at `store_path`: the file beside it named after it — `rules.yaml` →
    `rules.archive.yaml`."""
    store_path = Path(store_path)
    return store_path.with_name(f"{store_path.stem}{ARCHIVE_INFIX}{store_path.suffix}")


def is_archive_name(name: str) -> bool:
    """A file name of an archive: `<name>.archive.yaml` or `<name>.archive.yml`."""
    return any(name.endswith(f"{ARCHIVE_INFIX}{suffix}") and len(name) > len(ARCHIVE_INFIX) + len(suffix)
               for suffix in (".yaml", ".yml"))


def store_name_of(archive_name: str) -> str | None:
    """The file name of the store an archive name belongs to (`rules.archive.yaml` → `rules.yaml`); None for a
    name that is not an archive's."""
    if not is_archive_name(archive_name):
        return None
    stem, _, suffix = archive_name.rpartition(".")
    return f"{stem[:-len(ARCHIVE_INFIX)]}.{suffix}"


def is_archive(name: str, head: str) -> bool:
    """A YAML file with this name and these first lines is an archive — `rules.archive.yaml` by its name, any other
    file only by its signature, so a file of another contract that happens to end in `.archive.yaml` is not taken
    for one."""
    return name == ARCHIVE_NAME or bool(ARCHIVE_SIGNATURE_RX.search(head[:SIGNATURE_HEAD_BYTES]))


def excluded(rel_path: str) -> bool:
    """True for a path inside a directory discovery never enters (hidden or sealed)."""
    return any(part.startswith(".") or part in EXCLUDED_DIRS for part in rel_path.split("/")[:-1])


def classify(name: str, text: str) -> str | None:
    """Whether a YAML file with this name and text is a store: None when it is, otherwise
    the reason it is not. A `rules.yaml` that fails to parse counts as a store, because a
    broken store must fail validation, not vanish; so does one without the signature that carries both
    `rules` and `home` — a store that lost its signature line. `rules` alone is not enough: the finance
    classification rules (company/data/finanse/rules.yaml) keep a list under that key too. A store
    in the shape before 22.10.2026 counts as well, and fails validation. An archive — by its name or its
    signature — is never a store (`ARCHIVE_SKIP`)."""
    if is_archive(name, text):
        return ARCHIVE_SKIP
    if name != STORE_NAME:
        return None if signed(text[:SIGNATURE_HEAD_BYTES]) else "no signature"
    try:
        data = yaml.load(text, Loader=LOADER)
    except yaml.YAMLError:
        return None
    if isinstance(data, dict) and (SIGNATURE_KEY in data or LEGACY_SIGNATURE_KEY in data
                                   or ("rules" in data and "home" in data)):
        return None
    return f"same file name, different contract (no `{SIGNATURE_KEY}: {SIGNATURE}`)"


def discover_all(root: Path) -> tuple[list[Path], list[Path], list[tuple[Path, str]]]:
    """Return (candidate stores, archives, skipped files with the reason) under `root`, sorted. An archive is found
    by its name (`rules.archive.yaml`) or its signature and is never among the stores."""
    stores: list[Path] = []
    archives: list[Path] = []
    skipped: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d not in EXCLUDED_DIRS
        )
        for name in sorted(filenames):
            if not name.endswith((".yaml", ".yml")):
                continue
            path = Path(dirpath) / name
            if name == ARCHIVE_NAME:
                archives.append(path)
                continue
            head = _head(path) if name != STORE_NAME else ""
            if name != STORE_NAME and not signed(head):
                if ARCHIVE_SIGNATURE_RX.search(head):
                    archives.append(path)
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                stores.append(path)  # unreadable: load() reports it
                continue
            reason = classify(name, text)
            if reason is None:
                stores.append(path)
            elif reason == ARCHIVE_SKIP:
                archives.append(path)
            else:
                skipped.append((path, reason))
    return stores, archives, skipped


def discover(root: Path) -> tuple[list[Path], list[tuple[Path, str]]]:
    """Return (candidate stores, skipped files with the reason) under `root`, sorted — the archives left out."""
    stores, _archives, skipped = discover_all(root)
    return stores, skipped


def rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def home_matches_directory(home: str, store_path: Path, root: Path) -> bool:
    """A `rules.yaml` lies in its home: the root is `foundation`, any other directory is
    named by its trailing path components (`SALES`, or `SALES/data/copy`)."""
    rel_dir = rel(store_path.parent, root)
    if rel_dir in ("", "."):
        return home == ROOT_HOME
    parts = rel_dir.split("/")
    wanted = home.split("/")
    return len(wanted) <= len(parts) and parts[-len(wanted):] == wanted


class Store:
    """One loaded store, its findings and the rules that parsed as mappings."""

    kind = "store"

    def __init__(self, path: Path, root: Path):
        self.path = path
        self.root = root
        self.rel = rel(path, root)
        self.header: dict = {}
        self.rules: list[dict] = []
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.covering_people: list[str] = []  # ids holding `covering_role`, from the people registry
        self.archive: "Archive | None" = None  # set by `check_archive` only — a store read alone never opens it

    @property
    def home(self) -> str:
        value = self.header.get("home")
        return value if isinstance(value, str) else "?"

    @property
    def in_old_home(self) -> bool:
        """The root store, still naming the home it had before 23.10.2026."""
        return (self.path.name == STORE_NAME and self.header.get("home") == LEGACY_ROOT_HOME
                and rel(self.path.parent, self.root) in ("", "."))

    @property
    def old_home_note(self) -> str | None:
        """What to run when the store names a home by the name it had before 23.10.2026 — the root's or another's —
        otherwise None."""
        if self.in_old_home:
            return OLD_HOME_NOTE
        home = self.header.get("home")
        if isinstance(home, str) and home in RENAMED_HOMES:
            return f"old shape — home {home} (now {RENAMED_HOMES[home]}); migrate it: {RENAME_MIGRATION}"
        return None

    def count(self, state: str) -> int:
        return sum(1 for r in self.rules if r.get("state") == state)


class Archive(Store):
    """The archive beside a store: the records of its home that stopped binding, refused or withdrawn."""

    kind = "archive"

    def __init__(self, path: Path, root: Path):
        super().__init__(path, root)
        self.store: Store | None = None   # the store it lies beside, once `check_archive` paired them


def _is_nonempty_text(value) -> bool:
    return isinstance(value, str) and value.strip() != ""


def old_marker_note(field: str) -> str:
    """The finding for a field whose whole value is the marker as it was written before 23.10.2026."""
    return (f"old shape — `{field}: {LEGACY_UNSETTLED}` (now `{UNSETTLED}`); "
            f"migrate it: {RENAME_MIGRATION}")


def _check_header(store: Store, data: dict) -> None:
    err = store.errors.append
    if LEGACY_SIGNATURE_KEY in data:
        err(f"header: `{LEGACY_SIGNATURE_KEY}: {data[LEGACY_SIGNATURE_KEY]}` is the store's shape before 22.10.2026 —"
            f" rename its keys and values to `{SIGNATURE_KEY}: {SIGNATURE}` (tools/rules/README.md, \"The store\")")
    for key in HEADER_REQUIRED:
        if key not in data:
            err(f"header: missing `{key}`")
    for key in data:
        if key not in HEADER_REQUIRED and key not in HEADER_OPTIONAL:
            err(f"header: unknown key `{key}`")
    if "schema" in data and data["schema"] != SIGNATURE:
        err(f"header: `schema` is `{data['schema']}`, this validator reads `{SIGNATURE}`")
    home = data.get("home")
    if "home" in data:
        if not (isinstance(home, str) and HOME_RX.match(home)):
            err("header: `home` must be a name — letters, digits, `-`, `_`, parts joined by `/`")
        elif store.old_home_note:
            err(f"header: {store.old_home_note}")
        elif store.path.name == STORE_NAME and not home_matches_directory(home, store.path, store.root):
            where = rel(store.path.parent, store.root) or "."
            err(f"header: `home: {home}` does not name the directory the store lies in (`{where}`;"
                f" the repository root is `{ROOT_HOME}`)")
    if store.path.name != STORE_NAME and not _is_nonempty_text(data.get("target_home")):
        err(f"header: a store not named `{STORE_NAME}` is outside its home and must say where it"
            " is going and who moves it (`target_home`)")
    if "covering_role" in data and not _is_nonempty_text(data.get("covering_role")):
        err(f"header: `covering_role` must be a role name or `{UNSETTLED}`")
    elif isinstance(data.get("covering_role"), str) and data["covering_role"].strip() == LEGACY_UNSETTLED:
        err(f"header: {old_marker_note('covering_role')}")
    if "last_updated" in data:
        value = data["last_updated"]
        if not (isinstance(value, date) or (isinstance(value, str) and ISO_DATE_RX.match(value))):
            err("header: `last_updated` must be an ISO date (YYYY-MM-DD)")
    if "description" in data and not _is_nonempty_text(data.get("description")):
        err("header: `description`, when present, must be text")
    if "rules" in data and not isinstance(data["rules"], list):
        err("header: `rules` must be a list (empty is fine)")


def _check_rule(store: Store, index: int, rule) -> None:
    if not isinstance(rule, dict):
        store.errors.append(f"rule #{index}: not a mapping")
        return
    rid = rule.get("id")
    label = f"rule `{rid}`" if isinstance(rid, str) and rid else f"rule #{index}"
    err = lambda msg: store.errors.append(f"{label}: {msg}")  # noqa: E731
    for key in RULE_FIELDS:
        if key not in rule:
            err(f"missing `{key}`")
    for key in rule:
        if key not in RULE_FIELDS and key not in RULE_OPTIONAL:
            err(f"unknown key `{key}`")
    if "on_top" in rule and not isinstance(rule["on_top"], bool):
        err("`on_top`, when present, must be `true` or `false`")
    if "id" in rule and not (isinstance(rid, str) and ID_RX.match(rid)):
        err("`id` must be kebab-case (a-z, 0-9, single hyphens)")
    for key in TEXT_FIELDS:
        if key in rule:
            if not _is_nonempty_text(rule[key]):
                err(f"`{key}` must be non-empty text")
            elif rule[key].strip() == LEGACY_UNSETTLED:
                err(old_marker_note(key))
            elif rule[key].strip().lower().startswith(UNSETTLED):
                store.warnings.append(f"{label}: `{key}` is `{UNSETTLED}` — the record is incomplete in substance")
    signal = rule.get("source_signal")
    if "source_signal" in rule:
        if not isinstance(signal, dict):
            err("`source_signal` must be a mapping with `kind` and `source`")
        else:
            for key in SIGNAL_FIELDS:
                if key not in signal:
                    err(f"`source_signal` is missing `{key}`")
            for key in signal:
                if key not in SIGNAL_FIELDS and key not in SIGNAL_OPTIONAL:
                    err(f"`source_signal` has unknown key `{key}`")
            if "kind" in signal and signal["kind"] not in SIGNAL_KINDS:
                err(f"`source_signal.kind` is `{signal['kind']}`, allowed: {', '.join(SIGNAL_KINDS)}")
            if "source" in signal and not _is_nonempty_text(signal["source"]):
                err("`source_signal.source` must name the source")
            if "last" in signal and not _is_nonempty_text(signal["last"]):
                err("`source_signal.last`, when present, must name the latest occurrence")
    if "home" in rule and rule["home"] != store.header.get("home"):
        renamed = {LEGACY_ROOT_HOME: ROOT_HOME, **RENAMED_HOMES}.get(rule["home"])
        if renamed is not None and store.header.get("home") == renamed:
            err(f"old shape — `home: {rule['home']}` (now `{renamed}`), the header already says `{renamed}`: "
                f"change this record by hand (the migration refuses a store that names both homes)")
        else:
            err(f"`home: {rule['home']}` differs from the store's home `{store.header.get('home')}`")
    if "state" in rule and rule["state"] not in STATES:
        err(f"`state` is `{rule['state']}`, allowed: {', '.join(STATES)}")
    count = rule.get("counter")
    if "counter" in rule and (isinstance(count, bool) or not isinstance(count, int) or count < 1):
        err("`counter` must be a whole number, at least 1")
    _check_withdrawal(rule, rid, err)


def _id_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and ID_RX.match(v) for v in value)


def _check_withdrawal(rule: dict, rid, err) -> None:
    """The fields of a withdrawn rule and of a successor, each on its own record; the links between records are
    checked by `_check_links`."""
    if rule.get("state") != WITHDRAWN:
        for key in WITHDRAWAL_FIELDS:
            if key in rule:
                err(f"`{key}` belongs only to a withdrawn rule (`state: {WITHDRAWN}`)")
    else:
        for key in ("withdrawn_on", "replaced_by"):
            if key not in rule:
                err(f"a withdrawn rule needs `{key}`")
        if "withdrawn_on" in rule:
            value = rule["withdrawn_on"]
            if not (isinstance(value, date) or (isinstance(value, str) and ISO_DATE_RX.match(value))):
                err("`withdrawn_on` must be an ISO date (YYYY-MM-DD)")
        replaced_by = rule.get("replaced_by")
        if "replaced_by" in rule:
            if not _id_list(replaced_by):
                err("`replaced_by` must be a list of rule ids (empty when nothing replaces the rule)")
            elif len(set(replaced_by)) != len(replaced_by):
                err("`replaced_by` names a rule twice")
            elif rid in replaced_by:
                err("`replaced_by` names the rule itself")
            elif replaced_by and "withdrawn_reason" in rule:
                err("`withdrawn_reason` is written only when nothing replaces the rule — its successors say what "
                    "holds now")
            elif not replaced_by and not _is_nonempty_text(rule.get("withdrawn_reason")):
                err("a withdrawn rule nothing replaces needs `withdrawn_reason` — one sentence why it stopped binding")
    if "replaces" in rule:
        replaces = rule["replaces"]
        if not _id_list(replaces) or not replaces:
            err("`replaces` must be a non-empty list of the ids of the withdrawn rules it replaces")
        elif len(set(replaces)) != len(replaces):
            err("`replaces` names a rule twice")
        elif rid in replaces:
            err("`replaces` names the rule itself")


def _check_links(store: "Store", archive: "Archive | None" = None, *, local: bool = True) -> None:
    """`replaced_by` and `replaces` name each other, both ways, within the home — its store and its archive: a
    withdrawn rule's successor exists and names it back; a successor's predecessor exists, is withdrawn and names it
    back. With `local` (a store read alone, `load_text`) only the links whose both ends lie in the store are judged:
    an id the store does not hold may lie in its archive, which a store read alone never opens. Without it
    (`check_archive`) every link the store alone could not judge — one end in the archive, or an id neither file
    holds. A finding goes to the file its record lies in."""
    files = [store] + ([archive] if archive is not None else [])
    where: dict[str, tuple[Store, dict]] = {}
    for f in files:
        for r in f.rules:
            if isinstance(r.get("id"), str):
                where.setdefault(r["id"], (f, r))
    missing = "this store" + (" or its archive" if archive is not None else "")
    for f in files:
        for rule in f.rules:
            rid = rule.get("id")
            if not isinstance(rid, str):
                continue

            def note(other_file, message: str, f=f, rid=rid) -> None:
                if (f is store and other_file is store) == local:
                    f.errors.append(f"rule `{rid}`: {message}")

            replaced_by = rule.get("replaced_by") if rule.get("state") == WITHDRAWN else None
            if _id_list(replaced_by):
                for successor in replaced_by:
                    other_file, other = where.get(successor, (None, None))
                    back = other.get("replaces") if other is not None else None
                    if other is None:
                        note(None, f"`replaced_by` names `{successor}`, which is not a rule of {missing}")
                    elif not (_id_list(back) and rid in back):
                        note(other_file, f"`replaced_by` names `{successor}`, whose `replaces` does not name `{rid}` "
                                         "back")
            replaces = rule.get("replaces")
            if _id_list(replaces):
                for predecessor in replaces:
                    other_file, other = where.get(predecessor, (None, None))
                    back = other.get("replaced_by") if other is not None else None
                    if other is None:
                        note(None, f"`replaces` names `{predecessor}`, which is not a rule of {missing}")
                    elif other.get("state") != WITHDRAWN:
                        note(other_file, f"`replaces` names `{predecessor}`, which is not withdrawn "
                                         f"(`state: {other.get('state')}`)")
                    elif not (_id_list(back) and rid in back):
                        note(other_file, f"`replaces` names `{predecessor}`, whose `replaced_by` does not name "
                                         f"`{rid}` back")


def load(path: Path, root: Path) -> Store:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        store = Store(path, root)
        store.errors.append(f"cannot read: {exc}")
        return store
    return load_text(path, root, text)


def load_text(path: Path, root: Path, text: str) -> Store:
    """A store checked from its text, as if it lay at `path` — what `load` does once the file is read, and what a
    tool that edits a store runs on the text it is about to write (tools/rules/change.py)."""
    store = Store(path, root)
    try:
        data = yaml.load(text, Loader=LOADER)
    except yaml.YAMLError as exc:
        store.errors.append(f"not valid YAML: {' '.join(str(exc).split())}")
        return store
    if not isinstance(data, dict):
        store.errors.append("the file is not a mapping with a header and `rules`")
        return store
    store.header = {k: v for k, v in data.items() if k != "rules"}
    _check_header(store, data)
    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list):
        return store
    seen: dict[str, int] = {}
    for index, rule in enumerate(raw_rules, start=1):
        _check_rule(store, index, rule)
        if isinstance(rule, dict):
            store.rules.append(rule)
            rid = rule.get("id")
            if isinstance(rid, str):
                if rid in seen:
                    store.errors.append(f"rule `{rid}`: `id` repeats rule #{seen[rid]} — ids are unique within a home")
                else:
                    seen[rid] = index
    _check_links(store)
    return store


# --------------------------------------------------------------------------- the archive beside a store

def _check_archive_header(archive: Archive, data: dict) -> None:
    err = archive.errors.append
    for key in ARCHIVE_HEADER_REQUIRED:
        if key not in data:
            err(f"header: missing `{key}`")
    for key in data:
        if key not in ARCHIVE_HEADER_REQUIRED and key not in ARCHIVE_HEADER_OPTIONAL:
            err(f"header: unknown key `{key}` — an archive's header is {', '.join(ARCHIVE_HEADER_REQUIRED)} and, "
                f"optionally, {', '.join(ARCHIVE_HEADER_OPTIONAL)}")
    if "schema" in data and data["schema"] != ARCHIVE_SIGNATURE:
        err(f"header: `schema` is `{data['schema']}`, an archive of rules reads `{ARCHIVE_SIGNATURE}`")
    if "home" in data and not (isinstance(data["home"], str) and HOME_RX.match(data["home"])):
        err("header: `home` must be a name — letters, digits, `-`, `_`, parts joined by `/`")
    if "last_updated" in data:
        value = data["last_updated"]
        if not (isinstance(value, date) or (isinstance(value, str) and ISO_DATE_RX.match(value))):
            err("header: `last_updated` must be an ISO date (YYYY-MM-DD)")
    if "description" in data and not _is_nonempty_text(data.get("description")):
        err("header: `description`, when present, must be text")
    if "rules" in data and not isinstance(data["rules"], list):
        err("header: `rules` must be a list (empty is fine)")


def load_archive_text(path: Path, root: Path, text: str) -> Archive:
    """An archive checked from its text, as if it lay at `path`: its header, every record in the shape of a store's,
    only refused and withdrawn records, ids unique within it. What lies outside the one file — the home equal to the
    store's, ids unique across both, the links between them — is `check_archive`'s."""
    archive = Archive(path, root)
    try:
        data = yaml.load(text, Loader=LOADER)
    except yaml.YAMLError as exc:
        archive.errors.append(f"not valid YAML: {' '.join(str(exc).split())}")
        return archive
    if not isinstance(data, dict):
        archive.errors.append("the file is not a mapping with a header and `rules`")
        return archive
    archive.header = {k: v for k, v in data.items() if k != "rules"}
    _check_archive_header(archive, data)
    raw_rules = data.get("rules")
    if not isinstance(raw_rules, list):
        return archive
    seen: dict[str, int] = {}
    for index, rule in enumerate(raw_rules, start=1):
        _check_rule(archive, index, rule)
        if not isinstance(rule, dict):
            continue
        archive.rules.append(rule)
        rid = rule.get("id")
        label = f"rule `{rid}`" if isinstance(rid, str) and rid else f"rule #{index}"
        if rule.get("state") in BINDING_STATES:
            archive.errors.append(f"{label}: `state: {rule['state']}` binds — an archive holds only refused and "
                                  "withdrawn rules; a rule that binds lies in the store")
        if isinstance(rid, str):
            if rid in seen:
                archive.errors.append(f"{label}: `id` repeats rule #{seen[rid]} — ids are unique within a home")
            else:
                seen[rid] = index
    return archive


def load_archive(path: Path, root: Path) -> Archive:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        archive = Archive(path, root)
        archive.errors.append(f"cannot read: {exc}")
        return archive
    return load_archive_text(path, root, text)


def check_archive(store: Store, text: str | None = None) -> Archive | None:
    """Judge the home of `store` as a whole: read the archive beside it (or check `text` as that archive), keep it on
    `store.archive` and check what a store read alone cannot — the archive's home equal to the store's, an id never in
    both files, the links between `replaced_by` and `replaces` with an end in the archive or in neither. A record that
    binds no more and still lies in the store is a warning until the stores are migrated (task example-department-1750).
    Returns the archive, or None when the home has none."""
    path = archive_path(store.path)
    if text is not None:
        archive = load_archive_text(path, store.root, text)
    elif path.is_file():
        archive = load_archive(path, store.root)
    else:
        archive = None
    store.archive = archive
    if archive is not None:
        archive.store = store
        home, own = archive.header.get("home"), store.header.get("home")
        if isinstance(home, str) and isinstance(own, str) and home != own:
            archive.errors.append(f"header: `home: {home}` differs from the home of its store `{store.rel}` (`{own}`)"
                                  " — an archive belongs to the home of the store it lies beside")
        in_store = {r.get("id") for r in store.rules if isinstance(r.get("id"), str)}
        for rule in archive.rules:
            if rule.get("id") in in_store:
                archive.errors.append(f"rule `{rule['id']}`: `id` is a rule of the store `{store.rel}` too — an id is "
                                      "unique across a home's store and archive, and never used again")
    _check_links(store, archive, local=False)
    left = sum(1 for r in store.rules if r.get("state") in ARCHIVE_STATES)
    if left:
        store.warnings.append(f"{left} rule(s) refused or withdrawn still in the store — they bind no more and belong "
                              f"in its archive `{rel(path, store.root)}`, where the migration moves them (task "
                              f"example-department-1750); which: `tools/py tools/rules/view.py --home {store.home} "
                              f"--state refused --state withdrawn`")
    return archive


def orphan_archives(stores: list[Store], archives: list[Path], root: Path) -> list[Archive]:
    """The archives no store lies beside — each read, with the error that says so. An archive is the file named
    after its store, beside it (`archive_path`)."""
    paired = {archive_path(s.path).resolve() for s in stores}
    out: list[Archive] = []
    for path in archives:
        if path.resolve() in paired:
            continue
        archive = load_archive(path, root)
        name = store_name_of(path.name)
        if name is None:
            archive.errors.append("an archive is named after the store it lies beside — `<store file>.archive.yaml`;"
                                  " this one names no store")
        else:
            archive.errors.append(f"no store `{name}` lies beside it — an archive belongs to the store it is named "
                                  "after")
        out.append(archive)
    return out


def covering_roles(people_root: Path) -> tuple[dict[str, list[str]] | None, str]:
    """Role → ids of the people who hold it, read through the people registry's own reader
    (its README: import the reader, never parse the registry yourself). None, with the
    reason, when this repository has no registry or it cannot be read."""
    reader = people_root / "tools" / "people" / "people_registry.py"
    if not reader.is_file():
        return None, "this repository has no people registry (tools/people/people_registry.py)"
    spec = importlib.util.spec_from_file_location("people_registry", reader)
    module = importlib.util.module_from_spec(spec)
    try:
        sys.modules.setdefault(spec.name, module)
        spec.loader.exec_module(module)
        registry = module.load(people_root / module.REGISTRY_REL)
    except Exception as exc:  # the reader raises RegistryError with the fix; any failure is reported, not fatal
        return None, f"the people registry cannot be read: {' '.join(str(exc).split())}"
    roles: dict[str, list[str]] = {}
    for person in registry.people:
        if person.role:
            roles.setdefault(person.role, []).append(person.id)
    return roles, ""


def check_roles(stores: list[Store], people_root: Path) -> None:
    """`covering_role` names a role somebody in the people registry holds, or says
    `unsettled`; the people holding it are kept on the store for the view."""
    roles, why = covering_roles(people_root)
    for store in stores:
        role = store.header.get("covering_role")
        if not _is_nonempty_text(role):
            continue  # the header check has already reported it
        role = role.strip()
        if role == LEGACY_UNSETTLED:
            continue  # the header check has already reported the old marker, with the command
        if role == UNSETTLED:
            store.warnings.append(
                f"header: `covering_role` is `{UNSETTLED}` — asked to approve a change of these rules,"
                " the agent can only say that no role covers this home")
        elif roles is None:
            store.warnings.append(f"header: `covering_role: {role}` not checked — {why}")
        elif role not in roles:
            store.errors.append(
                f"header: `covering_role: {role}` is not a role anybody holds in the people registry"
                f" ({', '.join(sorted(roles))}) — the agent would name nobody")
        else:
            store.covering_people = roles[role]


def check_homes(stores: list[Store], others: list[Store] = ()) -> None:
    """One store per rule home. A duplicate is reported on the later of `stores`; `others`
    take part only as earlier holders of a home (the stores not being validated)."""
    by_home: dict[str, Store] = {}
    for store in list(others) + list(stores):
        home = store.header.get("home")
        if not isinstance(home, str):
            continue
        if home in by_home:
            if store in stores:
                store.errors.append(f"header: home `{home}` is already the home of `{by_home[home].rel}`"
                                    " — one store per rule home")
        else:
            by_home[home] = store


def refuse_old_home(stores: list[Store]) -> None:
    """Raise StoreShapeError when a store still names a home by the name it had before 23.10.2026 — the root store
    `fundament`, the store of good practices `tworzenie-nowych-elementow`."""
    old = [s for s in stores if s.old_home_note]
    if old:
        raise StoreShapeError(f"{old[0].rel}: {old[0].old_home_note}")


def refuse_old_home_name(homes: list[str], stores: list[Store]) -> None:
    """Raise StoreShapeError when someone asks for the root home by the name it had before 23.10.2026 and no store
    carries that name: the answer would be empty, and an empty answer reads as 'no rules'."""
    if LEGACY_ROOT_HOME in homes and not any(s.home == LEGACY_ROOT_HOME for s in stores):
        raise StoreShapeError(f"`{LEGACY_ROOT_HOME}` is the old name of the home of the root store — it is "
                              f"`{ROOT_HOME}` since 23.10.2026; ask for `{ROOT_HOME}`")
    for old_name, new_name in RENAMED_HOMES.items():
        if old_name in homes and not any(s.home == old_name for s in stores):
            raise StoreShapeError(f"`{old_name}` is the old name of the home `{new_name}` — renamed on 23.10.2026 "
                                  f"; ask for `{new_name}`")


def load_all(root: Path, paths: list[Path] | None = None,
             people_root: Path | None = None) -> tuple[list[Store], list[tuple[Path, str]]]:
    """Load the given files, or every discovered store; then check homes across stores and
    each covering role against the people registry of `people_root` (default: `root`). The archives are not read
    (`check_archive` reads one)."""
    if paths:
        found, skipped = list(paths), []
    else:
        found, skipped = discover(root)
    stores = [load(p, root) for p in found]
    check_homes(stores)
    check_roles(stores, people_root or root)
    return stores, skipped
