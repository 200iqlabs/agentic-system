#!/usr/bin/env python3
"""A folder on the person's computer, copied into the inbox without its secrets.

The onboarding's import of knowledge from the person's computer (skills/sa-onboarding/import-from-computer.md)
and the intake of a folder the person points at (skills/sa-ingest, *Invocation*) both bring files from outside
the repository into `inbox/`. This script is the deterministic half of that: it walks ONE folder the person
consented to, sorts every file into what may be copied and what may not — secrets, technical folders, the
repository itself, large files, links — copies only the first into `inbox/<name>/`, keeping the original where it
is, and takes the copies in with the provenance `wskazany` (pointed at) through the inbox tool's own intake.

    scan FOLDER [--skip SUB …] [--json]
            what a copy of the folder would bring in and what it would leave out, and why; writes nothing
    copy FOLDER --into NAME [--skip SUB …] [--note TEXT] [--write] [--json]
            the plan of the copy into inbox/NAME/ (default), or, with --write, the copy and its intake

It never prints what a file says — only names, sizes and the reason a file stays out. To tell a secret from
knowledge it looks at names and, for a small text file, at its content, locally; a match leaves the file out
and names the rule, never the matched text. A false alarm costs a file left out, which the person can still
bring in on its own; a secret missed would cost a key in the repository's history — so the rules lean wide.

Exit codes:
    scan     0 scanned; 1 the folder is missing, not a folder, or inside the repository; 2 wrong usage
    copy     0 planned, or copied and taken in; 1 refused with a named reason (nothing copied), or some files
             could not be copied or taken in (each named; the rest copied); 2 wrong usage

Task: example-department-8144 (onboarding proposes an import of the company's knowledge from the person's computer).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import inbox as I  # noqa: E402

# Why a file stays out — the classes of `scan`, in the order they are tried.
SECRET, TECHNICAL, REPOSITORY, HIDDEN, LINK, LARGE = "secret", "technical", "repository", "hidden", "link", "large"
PERSON, UNREADABLE = "person", "unreadable"
COPY = "copy"
REASONS = {
    PERSON: "left out at the person's word",
    UNREADABLE: "could not be read — on macOS the app may need access to files and folders; nothing in it was copied",
    SECRET: "looks like a secret — a key, a password store, a token or credentials",
    TECHNICAL: "a technical folder or file — version control, dependencies, caches, placeholders",
    REPOSITORY: "this repository itself",
    HIDDEN: "a hidden file or folder",
    LINK: "a link — not followed",
    LARGE: "above the inbox's size threshold — named only; the person can bring it in on its own",
}

# Folders whose whole content is secret: keys, credentials of command-line tools, password stores.
SECRET_DIRS = {".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".secrets", "secrets",
               ".1password", "1password", "keepass", "keepassxc", "bitwarden", "lastpass", "enpass", "dashlane"}
# Folders of tools, never knowledge.
TECHNICAL_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "site-packages",
                  ".tox", ".mypy_cache", ".pytest_cache", ".cache", ".gradle", ".terraform", "bower_components"}
# File names (matched case-insensitively, as shell patterns) that are secrets whatever they hold.
SECRET_NAMES = [
    ".env", ".env.*", "*.env", ".envrc", ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".htpasswd",
    ".pgpass", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks",
    "*.keystore", "*.ppk", "*.ovpn", "*.kdbx", "*.kdb", "*.1pif", "*.1pux", "*.opvault", "*.agilekeychain",
    "*.psafe3", "*.tfstate", "*.tfstate.*", "credentials", "credentials.*", "*credentials*", "*secret*",
    "*password*", "*passwd*", "*haslo*", "*hasla*", "*hasło*", "*hasła*", "*token*", "service-account*.json",
    "*-sa.json", "*service-account*", "bitwarden_export*", "lastpass*.csv", "*keychain*", "wallet.dat",
]
# Content that marks a secret in a text file — what a key or a token looks like, never a guess at a word.
SECRET_CONTENT = [
    ("private key", re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----")),
    ("AWS access key", re.compile(rb"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("API key of an AI provider", re.compile(rb"\bsk-(ant-|proj-)?[A-Za-z0-9_\-]{20,}")),
    ("GitHub token", re.compile(rb"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}")),
    ("Slack token", re.compile(rb"\bxox[abposr]-[A-Za-z0-9\-]{10,}")),
    ("Google API key", re.compile(rb"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("Stripe key", re.compile(rb"\b(sk|rk)_(live|test)_[A-Za-z0-9]{16,}")),
    ("a secret assigned a value", re.compile(
        rb"(?i)\b(api[_-]?key|secret|token|password|passwd|pwd|has(l|\xc5\x82)o|client[_-]?secret|access[_-]?key)"
        rb"[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9_\-+/=.]{16,}")),
]
SCAN_BYTES = 2 * I.MIB          # how much of a text file is looked at for a secret
BINARY_PROBE = 8192             # a NUL byte in this much makes a file binary — not looked into
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@dataclass
class Item:
    rel: str                    # relative to the scanned folder, forward slashes
    size: int
    why: str                    # COPY or a class of REASONS
    rule: str = ""              # for a secret: the name pattern or the content rule that matched
    folder: bool = False        # a whole folder left out (its files not listed)

    def as_dict(self) -> dict:
        out = {"path": self.rel, "bytes": self.size, "class": self.why}
        if self.rule:
            out["rule"] = self.rule
        if self.folder:
            out["folder"] = True
        return out


@dataclass
class Scan:
    folder: Path
    items: list[Item] = field(default_factory=list)

    @property
    def to_copy(self) -> list[Item]:
        return [i for i in self.items if i.why == COPY]

    @property
    def left_out(self) -> list[Item]:
        return [i for i in self.items if i.why != COPY]

    def as_dict(self) -> dict:
        return {"folder": str(self.folder), "copy": [i.as_dict() for i in self.to_copy],
                "copy_bytes": sum(i.size for i in self.to_copy),
                "left_out": [i.as_dict() for i in self.left_out],
                "counts": {k: sum(1 for i in self.items if i.why == k) for k in [COPY, *REASONS]}}


class Refused(Exception):
    pass


def secret_name(name: str) -> str:
    low = name.casefold()
    for pattern in SECRET_NAMES:
        if fnmatch.fnmatchcase(low, pattern.casefold()):
            return pattern
    return ""


def secret_content(path: Path, size: int) -> str | None:
    """The content rule a small text file matches, or "" — a binary file is not looked into; None when the file
    cannot be read, so it is never copied unchecked."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(min(size, SCAN_BYTES))
    except OSError:
        return None
    if b"\x00" in head[:BINARY_PROBE]:
        return ""
    for label, rx in SECRET_CONTENT:
        if rx.search(head):
            return label
    return ""


def hidden(path: Path, name: str) -> bool:
    return I._hidden(path, name)


def same_path(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def junction(path: Path) -> bool:
    """A Windows junction (a mount point) is a link os.walk would enter. Python before 3.12 has no
    `Path.is_junction`, so the reparse tag of the entry itself decides; another tag — a OneDrive placeholder,
    say — is no link and is walked as a folder."""
    if os.name != "nt":
        return False
    try:
        tag = os.lstat(path).st_reparse_tag
    except (OSError, AttributeError):
        return False
    return tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)


def link(path: Path) -> bool:
    return path.is_symlink() or junction(path)


def repository_roots(root: Path) -> list[Path]:
    """This checkout and the main working tree it belongs to — a worktree lies inside the main one."""
    found = [root.resolve()]
    try:
        main = I.main_checkout(root).resolve()
    except Exception:  # noqa: BLE001 — no main checkout known: this checkout alone
        return found
    return found if main in found else found + [main]


def inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def skip_set(folder: Path, given: list[str] | None) -> set[str]:
    """The subfolders and files the person left out, relative to the folder, forward slashes."""
    out: set[str] = set()
    for raw in given or []:
        p = Path(raw).expanduser()
        if p.is_absolute():
            try:
                rel = p.resolve().relative_to(folder.resolve()).as_posix()
            except ValueError as exc:
                raise Refused(f"--skip {raw}: not inside {folder}") from exc
        else:
            rel = Path(raw.replace("\\", "/")).as_posix()
        rel = rel.strip("/")
        if not rel or rel == "." or rel.startswith("../") or rel == "..":
            raise Refused(f"--skip {raw!r}: a subfolder or a file of the folder")
        out.add(rel)
    return out


def scan(folder: Path, root: Path, cfg: "I.Config", skip: list[str] | None = None) -> Scan:
    """Every file under the folder, sorted into what may be copied and what may not."""
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise Refused(f"{folder}: not a folder")
    repositories = repository_roots(root)
    if any(inside(folder, r) for r in repositories):
        raise Refused(f"{folder}: inside this repository — the import is for folders outside it")
    out = Scan(folder.resolve())
    left = {r.casefold() for r in skip_set(folder, skip)}

    def unreadable(exc: OSError) -> None:
        # os.walk skips a folder it cannot list without a word — the person would see it as empty.
        where = Path(exc.filename) if exc.filename else folder
        try:
            rel = where.relative_to(folder).as_posix()
        except ValueError:
            rel = str(where)
        out.items.append(Item(rel or ".", 0, UNREADABLE, folder=True))

    for dirpath, dirnames, filenames in os.walk(folder, onerror=unreadable, followlinks=False):
        here = Path(dirpath)
        keep: list[str] = []
        for d in sorted(dirnames):
            p = here / d
            rel = p.relative_to(folder).as_posix()
            low = d.casefold()
            if rel.casefold() in left:
                out.items.append(Item(rel, 0, PERSON, folder=True))
            elif link(p):
                out.items.append(Item(rel, 0, LINK, folder=True))
            elif any(same_path(p, r) for r in repositories):
                out.items.append(Item(rel, 0, REPOSITORY, folder=True))
            elif low in SECRET_DIRS:
                out.items.append(Item(rel, 0, SECRET, rule=f"folder {d}", folder=True))
            elif low in TECHNICAL_DIRS:
                out.items.append(Item(rel, 0, TECHNICAL, folder=True))
            elif hidden(p, d):
                out.items.append(Item(rel, 0, HIDDEN, folder=True))
            else:
                keep.append(d)
        dirnames[:] = keep
        for name in sorted(filenames):
            p = here / name
            rel = p.relative_to(folder).as_posix()
            try:
                st = p.lstat()
            except OSError:
                out.items.append(Item(rel, 0, UNREADABLE))
                continue
            if stat.S_ISLNK(st.st_mode):
                out.items.append(Item(rel, 0, LINK))
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            size = st.st_size
            rule = secret_name(name)
            if rel.casefold() in left:
                out.items.append(Item(rel, size, PERSON))
            elif rule:
                out.items.append(Item(rel, size, SECRET, rule=rule))
            elif hidden(p, name):
                out.items.append(Item(rel, size, HIDDEN))
            elif I.skipped(p, name, False, cfg):
                out.items.append(Item(rel, size, TECHNICAL))
            elif size > cfg.threshold_bytes:
                out.items.append(Item(rel, size, LARGE))
            else:
                rule = secret_content(p, size)
                if rule is None:
                    out.items.append(Item(rel, size, UNREADABLE))
                else:
                    out.items.append(Item(rel, size, SECRET, rule=rule) if rule else Item(rel, size, COPY))
    return out


# ─────────────────────────────── the copy ───────────────────────────────

def git_ignored(root: Path, rel: str) -> bool:
    return not not_ignored(root, [rel])


def not_ignored(root: Path, rels: list[str]) -> list[str]:
    """The paths (relative to the root, forward slashes) git would NOT ignore — one call for all of them."""
    if not rels:
        return []
    done = subprocess.run(["git", "-C", str(root), "check-ignore", "--no-index", "--stdin", "-z"],
                          input=("\0".join(rels) + "\0").encode("utf-8"), capture_output=True, **I.NO_WINDOW)
    if done.returncode not in (0, 1):
        raise Refused("git could not say which paths it ignores: "
                      + done.stderr.decode("utf-8", "replace").strip())
    ignored = {x for x in done.stdout.decode("utf-8", "replace").split("\0") if x}
    return [r for r in rels if r not in ignored]


def check_ignored(root: Path, name: str, scanned: Scan) -> None:
    """Refuse the whole copy when git would see any of its files — a rule like `!*.pdf` lets one probe pass."""
    seen = not_ignored(root, [f"{I.INBOX}/{name}/{i.rel}" for i in scanned.to_copy])
    if seen:
        shown = ", ".join(seen[:5]) + (f" and {len(seen) - 5} more" if len(seen) > 5 else "")
        raise Refused(f"git would not ignore {len(seen)} of the copies ({shown}) — they would show up as changes "
                      "to commit; make the root .gitignore ignore everything under inbox/ first")


def link_on_the_way(base: Path, path: Path) -> Path | None:
    """The first existing entry from `base` down to `path`, both included, that is a link or a junction."""
    if link(base):
        return base
    current = base
    for part in path.relative_to(base).parts:
        current = current / part
        if not os.path.lexists(current):
            return None
        if link(current):
            return current
    return None


@dataclass
class Copied:
    done: list[str] = field(default_factory=list)       # copied now, relative to inbox/
    already: list[str] = field(default_factory=list)    # the same content lay there from an earlier run
    conflicts: list[str] = field(default_factory=list)  # another file lies under that name — never overwritten
    failed: list[str] = field(default_factory=list)     # could not be read or written
    intakes: list[str] = field(default_factory=list)    # intake ids written
    problem: str = ""


def plan_target(root: Path, name: str) -> Path:
    if not NAME_RE.match(name) or name in (".", ".."):
        raise Refused(f"--into {name!r}: one plain folder name — letters, digits, dots, hyphens, underscores")
    target = I.inbox_dir(root) / name
    found = link_on_the_way(I.inbox_dir(root), target) if os.path.lexists(I.inbox_dir(root)) else None
    if found is not None:
        raise Refused(f"{found.relative_to(root).as_posix()} is a link — a copy would land wherever it points; "
                      "nothing copied")
    probe = f"{I.INBOX}/{name}/probe.md"
    if not git_ignored(root, probe):
        raise Refused(f"{I.INBOX}/ is not ignored by git in this repository — copied files would show up as changes "
                      "to commit and reach everyone who pulls; add `/inbox/*` to the root .gitignore first")
    return target


def copy(scanned: Scan, root: Path, name: str, note: str, session: str | None) -> Copied:
    target = plan_target(root, name)
    check_ignored(root, name, scanned)
    inbox = I.inbox_dir(root)
    result = Copied()
    copied_now: list[Path] = []
    for item in scanned.to_copy:
        src = scanned.folder / item.rel
        dst = target / item.rel
        rel_inbox = f"{name}/{item.rel}"
        found = link_on_the_way(inbox, dst)
        if found is not None:
            result.failed.append(f"{rel_inbox} (a link on the way: {found.relative_to(inbox).as_posix()})")
            continue
        if dst.exists():
            try:
                same = dst.is_file() and I.checksum(dst) == I.checksum(src)
            except OSError:
                same = False
            (result.already if same else result.conflicts).append(rel_inbox)
            if same:
                copied_now.append(dst)
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not inside(dst.parent, inbox) or link_on_the_way(inbox, dst.parent) is not None:
                result.failed.append(f"{rel_inbox} (its folder resolves outside the inbox)")
                continue
            shutil.copy2(src, dst)
        except OSError as exc:
            result.failed.append(f"{rel_inbox} ({exc.__class__.__name__})")
            continue
        result.done.append(rel_inbox)
        copied_now.append(dst)
    if not copied_now:
        return result
    waiting = []
    for p in copied_now:
        st = p.stat()
        waiting.append(I.Waiting(p, p.relative_to(inbox).as_posix(), st.st_size, I.mtime_of(st)))
    prov = I.Provenance("wskazany", None, None, note or scanned.folder.name)
    with I.Lock(root) as lock:
        if not lock.acquire(I.LOCK_WAIT_S):
            result.problem = (f"another intake has held the lock for over {I.LOCK_WAIT_S} s — the files are copied; "
                              "take them in with `inbox.py intake`")
            return result
        written, problem = I.take_in(root, waiting, session=session, prov=prov)
    result.intakes = [i for i, _ in written]
    result.problem = problem
    return result


# ─────────────────────────────── output ───────────────────────────────

def megabytes(n: int) -> str:
    return f"{n / I.MIB:.1f} MB"


def scan_lines(s: Scan) -> list[str]:
    copy_items = s.to_copy
    lines = [f"folder: {s.folder}",
             f"to copy: {len(copy_items)} files, {megabytes(sum(i.size for i in copy_items))}"]
    top: dict[str, int] = {}
    for i in copy_items:
        head = i.rel.split("/", 1)[0] if "/" in i.rel else "."
        top[head] = top.get(head, 0) + 1
    for head, n in sorted(top.items()):
        lines.append(f"  {head}/  {n}" if head != "." else f"  (top level)  {n}")
    for why in REASONS:
        found = [i for i in s.left_out if i.why == why]
        if not found:
            continue
        lines.append(f"left out — {REASONS[why]}: {len(found)}")
        for i in found:
            tail = f"  [{i.rule}]" if i.rule else ""
            lines.append(f"  {i.rel}{'/' if i.folder else ''}{tail}")
    return lines


def cmd_scan(args) -> int:
    root = Path(args.root).resolve()
    try:
        cfg = I.load_config()
        s = scan(Path(args.folder), root, cfg, args.skip)
    except (Refused, I.ConfigError) as exc:
        print(f"copy_in: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(s.as_dict(), ensure_ascii=False, indent=1))
    else:
        print("\n".join(scan_lines(s)))
    return 0


def cmd_copy(args) -> int:
    root = Path(args.root).resolve()
    try:
        cfg = I.load_config()
        s = scan(Path(args.folder), root, cfg, args.skip)
        target = plan_target(root, args.into)
        check_ignored(root, args.into, s)
    except (Refused, I.ConfigError) as exc:
        print(f"copy_in: {exc}", file=sys.stderr)
        return 1
    if not args.write:
        lines = scan_lines(s) + [f"would copy into: {target.relative_to(root).as_posix()}/"
                                 + ("" if I.inbox_dir(root).is_dir() else f"  ({I.INBOX}/ created)"),
                                 "nothing copied — run again with --write"]
        if args.json:
            print(json.dumps({**s.as_dict(), "into": target.relative_to(root).as_posix(), "written": False},
                             ensure_ascii=False, indent=1))
        else:
            print("\n".join(lines))
        return 0
    try:
        result = copy(s, root, args.into, args.note or "", I.resolve_session(None))
    except Refused as exc:      # the inbox changed between the plan and the copy
        print(f"copy_in: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"into": target.relative_to(root).as_posix(), "written": True, "copied": result.done,
                          "already": result.already, "conflicts": result.conflicts, "failed": result.failed,
                          "intakes": result.intakes, "problem": result.problem,
                          "left_out": [i.as_dict() for i in s.left_out]}, ensure_ascii=False, indent=1))
    else:
        print(f"copied into {target.relative_to(root).as_posix()}/: {len(result.done)}"
              + (f"; already there from an earlier run: {len(result.already)}" if result.already else ""))
        print(f"taken in: {len(result.intakes)}")
        print(f"left out: {len(s.left_out)} (scan the folder for the list)")
        for rel in result.conflicts:
            print(f"NOT copied — another file lies there, never overwritten: {rel}")
        for rel in result.failed:
            print(f"NOT copied — could not be read or written: {rel}")
        if result.problem:
            print(f"NOT taken in: {result.problem}")
    return 1 if (result.conflicts or result.failed or result.problem) else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=str(CODE_ROOT), help="repository root (default: the one this file lies in)")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("scan", help="what a copy of the folder would bring in and leave out; writes nothing")
    p.add_argument("folder", help="the folder the person consented to")
    p.add_argument("--skip", action="append", help="a subfolder or file the person left out (repeatable)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_scan)
    p = sub.add_parser("copy", help="copy the folder into inbox/NAME/ without its secrets, and take the copies in")
    p.add_argument("folder", help="the folder the person consented to")
    p.add_argument("--into", required=True, help="the folder's name inside inbox/")
    p.add_argument("--skip", action="append", help="a subfolder or file the person left out (repeatable)")
    p.add_argument("--note", help="one line on where the files come from (default: the folder's name)")
    p.add_argument("--write", action="store_true", help="copy and take in; without it, only the plan")
    p.add_argument("--json", action="store_true")
    p.add_argument("--root", dest="root_sub", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_copy)
    args = ap.parse_args(argv)
    if getattr(args, "root_sub", None):
        args.root = args.root_sub
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
