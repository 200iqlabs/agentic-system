#!/usr/bin/env python3
"""Does every person the repository names resolve to an entry in the people registry?

    tools/py tools/people/check.py                  # task owners + commit authors of 30 days
    tools/py tools/people/check.py --since 90.days
    tools/py tools/people/check.py --json
    tools/py tools/people/check.py --signal          # the same reading as JSON

Two populations are checked, because they fail in two different ways:

1. **Owners from the task contract** (`owners` in tools/tasks/schema.yaml, minus the
   shared owner, which is not a person). An owner with no entry has tasks nobody can
   address by role or reach on a channel.
2. **Authors of recent commits** (`git log --since=<window> --format=%ae`). An address no
   entry claims is either a new station — somebody committing from a machine whose git
   e-mail was never registered — or a person missing from the registry. Both look the same
   from here, and both make every tool that attributes a commit to a person guess.

A third check holds the departments a person works in (`departments`): every name has to be a
department of the task contract's layout — a folder with the marker file under a department
root, read by the template's entity layout module. A name no department carries would switch
on nothing on the person's station and switch off the department the person meant.

A fourth holds departures (`left_on`): a commit authored on or after the day its author left
is a failure — the person's access was not taken away, or the day is wrong. A task owner who has
left (or leaves on a set day) is listed as information: their live tasks need handing over and
the task contract still names them as an owner.

Fields holding `unsettled` are listed as information, not failures: an explicit unknown
is the registry telling the truth. So are the task owners whose departments the registry does
not establish yet — onboarding asks them.

Exit codes: 0 — every owner and every author resolves, every department exists and nobody
committed after leaving, 3 — at least one does not (MISSING_EXIT: a state described, not a
failure of this script; before 16.11.2026 it was 1), 2 — the registry, the task contract or git
cannot be read. 1 stays what Python gives a script that broke, so whoever reads the code — a
person in a terminal, a script that runs the check — can tell "somebody is missing" from "the
check did not work".

With `--signal` it prints the same reading as JSON instead (`people-registry`) and exits 0 whatever it found; 2 stays the
exit for an input that cannot be read. Until 16.11.2026 the pre-commit hook ran this check on every commit (block 15);
it left the hook because it cost each commit about a second.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import people_registry as reg  # noqa: E402

DEFAULT_TASK_SCHEMA = reg.REPO_ROOT / "tools" / "tasks" / "schema.yaml"
# The template's entity layout module — the one place that says which folders are departments.
LAYOUT_MODULE = reg.REPO_ROOT / "tools" / "tasks" / "layout.py"
DEFAULT_SINCE = "30.days"
UNKNOWN_AUTHOR = "new station or missing entry"
MISSING_EXIT = 3  # at least one finding: the registry lacks somebody — a state described, not a failure


class CheckError(RuntimeError):
    """An input the check depends on cannot be read."""


@dataclass
class Report:
    since: str
    owners_checked: list[str] = field(default_factory=list)
    owners_missing: list[str] = field(default_factory=list)
    shared_owner: str | None = None
    shared_owner_has_entry: bool = False
    authors: dict[str, set[str]] = field(default_factory=dict)  # email -> names seen
    authors_resolved: dict[str, str] = field(default_factory=dict)  # email -> person id
    unset: dict[str, list[str]] = field(default_factory=dict)  # person id -> fields
    contract_found: bool = True
    # Departments: the ones the layout finds (None when nobody names one, so it was not read),
    # the names a person gives that none carries, and task owners whose departments are not set.
    departments_known: list[str] | None = None
    departments_unknown: dict[str, list[str]] = field(default_factory=dict)  # person id -> names
    departments_not_set: list[str] = field(default_factory=list)
    # Departures: person id -> {left, count, last, emails} for commits authored on or after the
    # day the person left, and task owner -> the day they left (or leave).
    departed_commits: dict[str, dict] = field(default_factory=dict)
    owners_left: dict[str, str] = field(default_factory=dict)

    @property
    def authors_unknown(self) -> list[str]:
        return sorted(e for e in self.authors if e not in self.authors_resolved)

    @property
    def missing_count(self) -> int:
        return (
            len(self.owners_missing)
            + len(self.authors_unknown)
            + (1 if self.shared_owner_has_entry else 0)
            + sum(len(names) for names in self.departments_unknown.values())
            + len(self.departed_commits)
        )


def load_contract(path: Path) -> tuple[list[str], str | None] | None:
    """Owners and the shared owner, or None when this deployment runs no task registry."""
    if not path.exists():
        return None
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise CheckError(f"{path}: not valid YAML — {exc}") from exc
    owners = raw.get("owners")
    if not isinstance(owners, list):
        raise CheckError(f"{path}: `owners` is missing or not a list")
    shared = raw.get("shared_owner")
    return [str(o) for o in owners], (str(shared) if shared else None)


def known_departments(schema_path: Path, repo_root: Path) -> list[str]:
    """Folder names of the departments the task contract's layout finds — none without a contract."""
    if not schema_path.exists():
        return []
    import importlib.util
    spec = importlib.util.spec_from_file_location("people_check_layout", LAYOUT_MODULE)
    if spec is None or not LAYOUT_MODULE.is_file():
        raise CheckError(f"the entity layout module is missing: {reg.shown(LAYOUT_MODULE)}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up while it loads
    try:
        spec.loader.exec_module(module)
        layout = module.load(repo_root, module.load_schema(schema_path))
    except (OSError, yaml.YAMLError) as exc:
        raise CheckError(f"the entity layout cannot be read from {schema_path}: {exc}") from exc
    return sorted(d.name for d in layout.departments)


def recent_commits(repo_root: Path, since: str) -> list[tuple[str, str, date | None]]:
    """(e-mail, author name, author day) for commits reachable from HEAD within the window.

    The author day, not the commit day: a rebase by somebody else rewrites the second, and the
    question the departure check asks is when the person did the work.
    """
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "log", f"--since={since}", "--format=%ae%x09%an%x09%as"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise CheckError(f"git log failed: {proc.stderr.strip()}")
    commits: list[tuple[str, str, date | None]] = []
    for line in proc.stdout.splitlines():
        email, _, rest = line.partition("\t")
        name, _, day = rest.rpartition("\t")
        key = reg.normalise_email(email)
        if key:
            try:
                authored = date.fromisoformat(day.strip())
            except ValueError:
                authored = None
            commits.append((key, name.strip(), authored))
    return commits


def recent_authors(repo_root: Path, since: str) -> dict[str, set[str]]:
    """E-mail -> author names, for commits reachable from HEAD within the window."""
    return _authors(recent_commits(repo_root, since))


def _authors(commits: list[tuple[str, str, date | None]]) -> dict[str, set[str]]:
    authors: dict[str, set[str]] = {}
    for email, name, _ in commits:
        authors.setdefault(email, set()).add(name)
    return authors


def run_check(registry: reg.Registry, schema_path: Path, repo_root: Path, since: str) -> Report:
    report = Report(since=since)
    contract = load_contract(schema_path)
    if contract is None:
        report.contract_found = False
    else:
        owners, shared = contract
        report.shared_owner = shared
        report.shared_owner_has_entry = bool(shared) and registry.get(shared) is not None
        for owner in owners:
            if owner == shared:
                continue
            report.owners_checked.append(owner)
            if registry.get(owner) is None:
                report.owners_missing.append(owner)

    commits = recent_commits(repo_root, since)
    report.authors = _authors(commits)
    for email in report.authors:
        person = registry.person_for_email(email)
        if person is not None:
            report.authors_resolved[email] = person.id

    for email, _, authored in commits:
        person = registry.get(report.authors_resolved.get(email))
        if person is None or person.left is None or authored is None or authored < person.left:
            continue
        found = report.departed_commits.setdefault(
            person.id, {"left": person.left.isoformat(), "count": 0, "last": authored.isoformat(), "emails": []})
        found["count"] += 1
        found["last"] = max(found["last"], authored.isoformat())
        if email not in found["emails"]:
            found["emails"].append(email)
    for owner in report.owners_checked:
        person = registry.get(owner)
        if person is not None and person.left is not None:
            report.owners_left[owner] = person.left.isoformat()

    for person in registry.people:
        if person.unset:
            report.unset[person.id] = list(person.unset)

    named = {p.id: p.departments for p in registry.people if p.departments}
    if named:
        report.departments_known = known_departments(schema_path, repo_root)
        for person_id, names in named.items():
            unknown = [n for n in names if n not in report.departments_known]
            if unknown:
                report.departments_unknown[person_id] = unknown
    for owner in report.owners_checked:
        person = registry.get(owner)
        if person is not None and person.departments is None:
            report.departments_not_set.append(owner)
    return report


def render(report: Report, registry: reg.Registry) -> str:
    out: list[str] = [f"People registry: {reg.shown(registry.path)} ({len(registry.people)} entries)", ""]

    if report.contract_found:
        resolved = len(report.owners_checked) - len(report.owners_missing)
        out.append(f"Task owners: {resolved} of {len(report.owners_checked)} have an entry"
                   + (f" (shared owner `{report.shared_owner}` skipped — not a person)"
                      if report.shared_owner else ""))
        for owner in report.owners_missing:
            out.append(f"  MISSING  `{owner}` — owner in the task contract with no entry; "
                       f"add it to {reg.shown(registry.path)}")
        if report.shared_owner_has_entry:
            out.append(f"  WRONG    `{report.shared_owner}` has an entry, but it is the shared "
                       f"owner, not a person — remove the entry")
    else:
        out.append("Task owners: no task contract in this deployment — skipped")
    out.append("")

    resolved = len(report.authors_resolved)
    out.append(f"Commit authors since {report.since}: {resolved} of {len(report.authors)} "
               f"addresses resolve to an entry")
    for email in sorted(report.authors):
        names = ", ".join(sorted(report.authors[email])) or "?"
        if email in report.authors_resolved:
            out.append(f"  ok       {email} ({names}) → `{report.authors_resolved[email]}`")
        else:
            out.append(f"  UNKNOWN  {email} ({names}) — {UNKNOWN_AUTHOR}: add the address to "
                       f"`{reg.KEY_GIT}` of the right person")
    out.append("")

    if report.departments_unknown:
        known = ", ".join(report.departments_known or []) or "none"
        out.append(f"Departments (`{reg.KEY_DEPARTMENTS}`): names no department carries — the departments are {known}")
        for person_id, names in report.departments_unknown.items():
            for name in names:
                out.append(f"  UNKNOWN  `{person_id}` names department `{name}` — correct it in "
                           f"{reg.shown(registry.path)} to a department folder name")
        out.append("")
    if report.departments_not_set:
        out.append(f"Departments not established (information — onboarding asks the person): "
                   f"{', '.join(f'`{p}`' for p in report.departments_not_set)}")
        out.append("")

    if report.departed_commits:
        out.append(f"Commits after leaving (`{reg.KEY_LEFT}`):")
        for person_id, found in report.departed_commits.items():
            out.append(f"  AFTER    `{person_id}` left on {found['left']}, yet {found['count']} commit(s) since, "
                       f"latest {found['last']}, from {', '.join(found['emails'])} — access not revoked? "
                       f"Take it away, or correct the day in {reg.shown(registry.path)}")
        out.append("")
    if report.owners_left:
        out.append("Task owners who left or leave on a set day (information — hand over their live tasks "
                   "and take them off the owners of the task contract): "
                   + ", ".join(f"`{o}` ({day})" for o, day in report.owners_left.items()))
        out.append("")

    if report.unset:
        out.append(f"Fields marked `{reg.UNSET}` (information, not a failure):")
        for person_id, fields in report.unset.items():
            out.append(f"  `{person_id}`: {', '.join(fields)}")
        out.append("")

    out.append(f"Missing: {report.missing_count}")
    return "\n".join(out)


def as_json(report: Report) -> str:
    return json.dumps(
        {
            "since": report.since,
            "task_contract": report.contract_found,
            "owners_checked": report.owners_checked,
            "owners_missing": report.owners_missing,
            "shared_owner": report.shared_owner,
            "shared_owner_has_entry": report.shared_owner_has_entry,
            "authors": {e: sorted(n) for e, n in sorted(report.authors.items())},
            "authors_resolved": dict(sorted(report.authors_resolved.items())),
            "authors_unknown": report.authors_unknown,
            "unset": report.unset,
            "departments": {
                "known": report.departments_known,
                "unknown": report.departments_unknown,
                "not_established": report.departments_not_set,
            },
            "departures": {
                "commits_after": report.departed_commits,
                "owners_left": report.owners_left,
            },
            "missing": report.missing_count,
        },
        ensure_ascii=False,
        indent=2,
    )


def as_signal(report: Report) -> str:
    """The JSON reading: one item per line that does not resolve — so the value is
    `missing_count` — and the kinds counted in the details."""
    items = [{"kind": "owner-missing", "who": owner, "detail": "owner in the task contract"}
             for owner in report.owners_missing]
    items += [{"kind": "author-unknown", "who": email,
               "detail": ", ".join(sorted(report.authors[email])) or "?"}
              for email in report.authors_unknown]
    if report.shared_owner_has_entry:
        items.append({"kind": "shared-owner-entry", "who": report.shared_owner,
                      "detail": "the shared owner is not a person"})
    items += [{"kind": "department-unknown", "who": person_id, "detail": name}
              for person_id, names in report.departments_unknown.items() for name in names]
    items += [{"kind": "commit-after-leaving", "who": person_id,
               "detail": f"left {found['left']}, {found['count']} commit(s), latest {found['last']}"}
              for person_id, found in report.departed_commits.items()]
    details = {
        "since": report.since,
        "owners_missing": len(report.owners_missing),
        "authors_unknown": len(report.authors_unknown),
        "shared_owner_entry": 1 if report.shared_owner_has_entry else 0,
        "departments_unknown": sum(len(n) for n in report.departments_unknown.values()),
        "commits_after_leaving": len(report.departed_commits),
    }
    return json.dumps({"value": report.missing_count, "details": details, "items": items},
                      ensure_ascii=False)


def main(argv: list[str]) -> int:
    reg.readable_output()
    parser = argparse.ArgumentParser(description="Check that owners and commit authors have an entry")
    parser.add_argument("--since", default=DEFAULT_SINCE, help="git log window (default 30.days)")
    parser.add_argument("--registry", type=Path, default=reg.DEFAULT_REGISTRY)
    parser.add_argument("--schema", type=Path, default=DEFAULT_TASK_SCHEMA)
    parser.add_argument("--repo", type=Path, default=reg.REPO_ROOT)
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    parser.add_argument("--signal", action="store_true",
                        help="the JSON reading; exit 0 whatever was found")
    args = parser.parse_args(argv)

    try:
        registry = reg.load(args.registry)
        report = run_check(registry, args.schema, args.repo, args.since)
    except (reg.RegistryError, CheckError) as exc:
        print(f"check: {exc}", file=sys.stderr)
        return 2

    if args.signal:
        print(as_signal(report))
        return 0
    print(as_json(report) if args.json else render(report, registry))
    return MISSING_EXIT if report.missing_count else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
