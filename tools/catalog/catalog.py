#!/usr/bin/env python3
"""catalog — the listing sections of an entity's `catalog.md`, generated from file headers.

The description of a file lives in the file's own header (`description:`), written once,
when the file is made. The sections of `catalog.md` that list a directory are derived from
those headers, between markers that name the directory:

    <!-- AUTO-CATALOG:START data -->
    - [`pipeline-map.md`](data/pipeline-map.md) — what the file is and why to open it
    <!-- AUTO-CATALOG:END -->

Everything outside the markers — headings, prose, groupings — stays the author's.

    tools/py tools/catalog/catalog.py generate --entity <path> [--dry-run] [--stats]
    tools/py tools/catalog/catalog.py generate --all [--dry-run] [--stats]
    tools/py tools/catalog/catalog.py stage                  # the pre-commit hook: from the git index
    tools/py tools/catalog/catalog.py verify [--ref REF]     # after the fact: is a commit in step?
    tools/py tools/catalog/catalog.py check [--summary]      # which files in scope lack a description
    tools/py tools/catalog/catalog.py migrate [--dry-run | --write] [--entity <path> ...] [--json]
    tools/py tools/catalog/catalog.py describe-plan [--budget-chars N] [--head-chars N] [--entity <path> ...] [--json]
    tools/py tools/catalog/catalog.py describe-apply RESULT.json [RESULT.json ...] [--dry-run]

Common options: `--root` (default: the repository this file lies in), `--config` (default:
`tools/catalog/config.yaml` under the root).

`stage` and `verify` follow the task registry generator (`tools/tasks/regen.py
--stage` / `--verify`) and borrow its functions — the index snapshot, staging through a
scratch index, the tree of a commit — rather than copying them: a commit carries the
sections recomputed from what it holds, never from the working tree, where other sessions
keep work in progress. `check` speaks the linter's wire format for external checks (level,
check, path, message, tab-separated; exit 0 clean, 1 with an ERROR, 2 when it cannot run).
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_core as C  # noqa: E402
import catalog_describe as D  # noqa: E402
import catalog_measure as MS  # noqa: E402
import catalog_migrate as M  # noqa: E402


def say(message: str) -> None:
    print(message, file=sys.stderr)


def machine_lines(lines) -> None:
    # A machine contract read line by line: a bare \n on every platform (regen.print_paths).
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")
    for line in lines:
        print(line)


# --- generate -------------------------------------------------------------------------------

def stats_line(entity: str, stats: list[C.SectionStats], hypothetical: bool, current: int | None,
               fold: C.Fold | None = None) -> list[str]:
    total_bytes = sum(s.bytes for s in stats)
    total_rows = sum(s.rows for s in stats)
    kind = "hipotetyczne — catalog.md bez znaczników" if hypothetical else "ze znaczników"
    head = (f"{entity}: sekcje {len(stats)} ({kind}), {total_bytes} B, wierszy {total_rows}"
            + (f"; catalog.md dziś {current} B" if current is not None else "; brak catalog.md"))
    lines = [head]
    if fold is not None and fold.dirs:
        lines.append("  " + fold_line(fold))
    for s in stats:
        lines.append(f"  {s.dir}: {s.bytes} B, wierszy {s.rows} (pliki {s.files}, katalogi {s.dirs}"
                     + (f", w tym zwinięte {s.folded}" if s.folded else "")
                     + f", bez opisu {s.undescribed})")
    return lines


def fold_line(fold: C.Fold) -> str:
    """What the size of a catalog folded, in one sentence: the numbers are the size limits'."""
    lim = fold.limit
    line = (f"zwinięte podkatalogi {len(fold.dirs)}: pełny spis {fold.full_bytes} B > {lim.warn_at:.0%} limitu "
            f"{lim.limit} B (`{lim.kind}`), po zwinięciu {fold.bytes} B")
    if fold.short:
        line += (f" — nie schodzi do {lim.target} B (`clean_to`), bo nie ma czego więcej zwinąć: reszta to pliki "
                 "w samych katalogach sekcji i część ręczna, do sprzątnięcia przez człowieka")
    return line


def hypothetical_stats(tree, rules, repo, entity) -> list[C.SectionStats]:
    out = []
    for inst in C.listed_dir_instances(tree, rules, entity, repo.nested):
        rel = inst[len(entity) + 1:]
        _, st = C.render_section(tree, rules, entity, rel, "\n", nested=repo.nested)
        out.append(st)
    return out


def cmd_generate(args, rules: C.Rules) -> int:
    repo = C.Repo.load(rules)
    if not args.entity and not args.all:
        say("catalog: podaj --entity <path> (jedną albo kilka) albo --all")
        return 2
    try:
        explicit = [repo.entity_arg(e) for e in (args.entity or [])]
    except C.ConfigError as exc:
        say(f"catalog: {exc}")
        return 2
    entities = explicit or repo.entities
    tree = C.WorkTree(rules.root)
    rc = 0
    unprepared: list[str] = []
    changed = unchanged = 0
    size_problem_said = False
    for entity in entities:
        path = C.join(entity, C.CATALOG)
        if not tree.is_file(path):
            if explicit:
                say(f"catalog: {entity}: brak catalog.md — encja nieprzygotowana, nic nie zapisano")
                rc = 1
            elif args.stats:
                machine_lines(stats_line(entity, hypothetical_stats(tree, rules, repo, entity), True, None))
            continue
        old = tree.read_bytes(path)
        try:
            new, stats, fold = C.build(old, entity, tree, rules, repo.nested)
        except C.Unprepared:
            unprepared.append(entity)
            if explicit:
                say(f"catalog: {entity}: encja nieprzygotowana — catalog.md nie ma znaczników "
                    "`<!-- AUTO-CATALOG:START <directory> -->`; plik bez zmian")
                rc = 1
            if args.stats:
                machine_lines(stats_line(entity, hypothetical_stats(tree, rules, repo, entity), True, len(old)))
            continue
        except C.MarkerError as exc:
            say(f"catalog: {path}: {exc} — plik bez zmian")
            rc = 1
            continue
        if fold.problem and not size_problem_said:
            # Said once: the same settings answer for every catalog of the run.
            say(f"catalog: podkatalogi nie są zwijane — {fold.problem}")
            size_problem_said = True
        if args.stats:
            machine_lines(stats_line(entity, stats, False, len(old), fold))
        if new == old:
            unchanged += 1
            continue
        changed += 1
        if args.dry_run:
            print(f"do przeliczenia: {path}")
        else:
            (rules.root / path).write_bytes(new)
            print(f"przeliczono: {path}")
        if fold.dirs and not args.stats:
            print(f"  {path}: {fold_line(fold)}")
    if args.all and unprepared:
        print(f"encje nieprzygotowane (bez znaczników, pominięte): {len(unprepared)} — {', '.join(unprepared)}")
    if not args.stats:
        verb = "do przeliczenia" if args.dry_run else "przeliczone"
        print(f"katalogi: {verb} {changed}, bez zmian {unchanged}, nieprzygotowane {len(unprepared)}")
    return rc


# --- stage / verify (borrowed from the task registry generator) ------------------------------

def regen_module(rules: C.Rules):
    """The task registry generator, configured for the root — its git helpers, index
    snapshot and staging are what `stage` and `verify` run on."""
    if str(C.LAYOUT_DIR) not in sys.path:
        sys.path.insert(0, str(C.LAYOUT_DIR))
    import regen  # noqa: E402 — imported only by the two modes that need it
    regen.configure(rules.root, rules.schema_path)
    return regen


def staged_changes(regen) -> list[str]:
    """Every path the commit adds, changes, deletes or moves — both ends of a move."""
    out = regen.git("diff", "--cached", "--name-status", "-M", "-z")
    records = out.split(b"\0")
    paths: list[str] = []
    i = 0
    while i < len(records):
        status = records[i].decode("ascii", "replace")
        i += 1
        if not status:
            continue
        take = 2 if status[0] in "RC" else 1
        for _ in range(take):
            if i < len(records):
                paths.append(records[i].decode("utf-8", "surrogateescape"))
                i += 1
    return paths


def touched(paths: list[str], entity: str, regions: list[C.Region]) -> bool:
    catalog = C.join(entity, C.CATALOG)
    dirs = [C.join(entity, r.dir) for r in regions]
    return any(p == catalog or any(C.under(p, d) for d in dirs) for p in paths)


def cmd_stage(args, rules: C.Rules) -> int:
    """Recompute the sections of the entities the commit touches, from the git index, and
    stage the catalogs that changed; then recompute the same catalogs in the working tree,
    for the eye, staging nothing of it. Never blocks the commit: a failure is said and the
    exit code is 0 — the after-the-fact check (`verify`) and its heartbeat signal catch a
    commit that went without."""
    try:
        regen = regen_module(rules)
        regen.absolute_git_env()
        entries = regen.index_entries()
        changes = staged_changes(regen)
        repo = C.Repo.load(rules)
    except (Exception, SystemExit) as failed:  # noqa: BLE001 — never block, always say
        say(f"catalog: sekcje katalogów nie zostały przeliczone dla tego commita — {failed}")
        return 0

    by_entity: dict[str, list[str]] = {}
    for p in changes:
        owner = repo.owner(p)
        if owner:
            by_entity.setdefault(owner, []).append(p)
    if not by_entity:
        return 0

    tree = C.GitTree(entries, C.cat_file_batch(regen.git))
    fresh: dict[str, bytes] = {}
    processed: list[str] = []
    try:
        tree.prefetch([C.join(e, C.CATALOG) for e in by_entity], keep_bytes=True)
        for entity, paths in sorted(by_entity.items()):
            catalog = C.join(entity, C.CATALOG)
            if catalog not in entries:
                continue
            old = tree.read_bytes(catalog)
            try:
                regions = C.parse_regions(C.split_lines(old.decode("utf-8")))
            except (C.MarkerError, UnicodeDecodeError) as exc:
                say(f"catalog: {catalog}: {exc} — sekcje nieprzeliczone w tym commicie")
                continue
            if not regions or not touched(paths, entity, regions):
                continue
            processed.append(entity)
            try:
                new, _ = C.regenerate(old, entity, tree, rules, repo.nested)
            except (C.MarkerError, C.Unprepared) as exc:
                say(f"catalog: {catalog}: {exc} — sekcje nieprzeliczone w tym commicie")
                continue
            if new != old:
                fresh[catalog] = new
    except (regen.GitError, OSError, ValueError) as failed:
        say(f"catalog: sekcje katalogów nie zostały przeliczone dla tego commita — {failed}")
        return 0

    staged: list[str] = []
    if fresh:
        with tempfile.TemporaryDirectory(prefix="catalog-stage-", ignore_cleanup_errors=True) as tmp:
            snapshot = Path(tmp)
            try:
                # `git add` in the snapshot reads `.gitattributes` from it, like regen's own staging.
                attrs = [p for p in entries if p.rsplit("/", 1)[-1] == ".gitattributes"]
                regen.write_snapshot(snapshot, attrs, entries)
                for catalog, data in fresh.items():
                    target = snapshot / catalog
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    if entries[catalog][0] == "100755":
                        target.chmod(0o755)
                staged = regen.stage_files(snapshot, sorted(fresh), entries)
            except (regen.GitError, OSError, ValueError) as failed:
                say(f"catalog: przeliczone katalogi nie weszły do indeksu (commit idzie dalej) — {failed}")
                staged = []

    # The working tree is recomputed for the eye, silently: its own sections, between its own
    # markers — a change another session left outside them stays exactly where it is.
    work = C.WorkTree(rules.root)
    for entity in processed:
        catalog = C.join(entity, C.CATALOG)
        try:
            old = work.read_bytes(catalog)
            new, _ = C.regenerate(old, entity, work, rules, repo.nested)
            if new != old:
                (rules.root / catalog).write_bytes(new)
        except (OSError, C.MarkerError, C.Unprepared):
            pass

    regen.print_paths(staged)
    return 0


def verify(rules: C.Rules, ref: str) -> list[str]:
    """The catalogs of `ref` whose sections differ from a regeneration from what `ref`
    holds. Writes nothing. Raises regen's GitError when the commit cannot be read."""
    regen = regen_module(rules)
    entries = regen.tree_entries(ref)
    repo = C.Repo.load(rules)
    tree = C.GitTree(entries, C.cat_file_batch(regen.git))
    catalogs = [C.join(e, C.CATALOG) for e in repo.entities if C.join(e, C.CATALOG) in entries]
    tree.prefetch(catalogs, keep_bytes=True)
    stale = []
    for entity in repo.entities:
        catalog = C.join(entity, C.CATALOG)
        if catalog not in entries:
            continue
        old = tree.read_bytes(catalog)
        try:
            new, _ = C.regenerate(old, entity, tree, rules, repo.nested)
        except C.Unprepared:
            continue
        except C.MarkerError as exc:
            say(f"catalog: {catalog}: {exc} — nie da się przeliczyć, liczony jako nieprzeliczony")
            stale.append(catalog)
            continue
        if new != old:
            stale.append(catalog)
    return stale


def cmd_verify(args, rules: C.Rules) -> int:
    try:
        stale = verify(rules, args.ref)
    except (Exception, SystemExit) as failed:  # noqa: BLE001 — "could not tell" must never read as "in step"
        say(f"catalog: --verify nie mógł sprawdzić {args.ref}: {failed}")
        return 2
    machine_lines(stale)
    return 1 if stale else 0


# --- check ----------------------------------------------------------------------------------

def cmd_check(args, rules: C.Rules) -> int:
    if not rules.listed_dirs:
        return 0
    repo = C.Repo.load(rules)
    result = C.run_check(C.WorkTree(rules.root), rules, repo)
    errors = any(f[0] == "ERROR" for f in result.findings)
    if args.summary:
        keys = ("in_scope", "described", "undescribed", "unreadable", "excluded")
        total = {k: sum(c[k] for c in result.per_entity.values()) for k in keys}
        lines = [f"pliki w zakresie: {total['in_scope']}; z opisem: {total['described']}; "
                 f"bez opisu: {total['undescribed']}; z nagłówkiem nieczytelnym: {total['unreadable']}; "
                 f"wyłączone z wymogu (description_exclude): {total['excluded']}"]
        for entity, c in sorted(result.per_entity.items()):
            lines.append(f"  {entity}: w zakresie {c['in_scope']}, z opisem {c['described']}, "
                         f"bez opisu {c['undescribed']}, nieczytelne {c['unreadable']}, wyłączone {c['excluded']}")
        machine_lines(lines)
    else:
        machine_lines("\t".join(f) for f in result.findings)
    return 1 if errors else 0


# --- migrate --------------------------------------------------------------------------------

def cmd_migrate(args, rules: C.Rules) -> int:
    repo = C.Repo.load(rules)
    try:
        entities = [repo.entity_arg(e) for e in (args.entity or [])] or None
    except C.ConfigError as exc:
        say(f"catalog: {exc}")
        return 2
    reports, ctx = M.build(rules, repo, entities)
    written = M.write(reports, ctx) if args.write else None
    if args.json:
        sys.stdout.write(M.json_report(reports, written))
    else:
        sys.stdout.write(M.text_report(reports, args.limit, written,
                                       index_name=rules.self_index_marker or "_index.md"))
    return 0


# --- describe-plan / describe-apply (the wave of descriptions written by subagents) -----------

def cmd_describe_plan(args, rules: C.Rules) -> int:
    if args.budget_chars < 1 or args.head_chars < 0:
        say("catalog: --budget-chars musi być dodatnie, a --head-chars nieujemne")
        return 2
    repo = C.Repo.load(rules)
    try:
        entities = [repo.entity_arg(e) for e in (args.entity or [])] or None
        plan = D.build_plan(rules, repo, entities, args.budget_chars, args.head_chars)
    except C.ConfigError as exc:
        say(f"catalog: {exc}")
        return 2
    sys.stdout.write(D.plan_json(plan) if args.json else D.plan_text(plan))
    return 0


def cmd_measure(args, rules: C.Rules) -> int:
    try:
        result = MS.measure(rules.root, args.since, args.until, args.ref)
    except RuntimeError as exc:
        say(f"catalog: {exc}")
        return 2
    if args.json:
        import json
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(MS.report(result))
    return 0


def cmd_describe_apply(args, rules: C.Rules) -> int:
    repo = C.Repo.load(rules)
    try:
        entries = D.load_results([Path(p) for p in args.result])
    except C.ConfigError as exc:
        say(f"catalog: {exc}")
        return 2
    report = D.apply_results(rules, repo, entries, args.dry_run)
    sys.stdout.write(D.apply_text(report))
    return 0


# --- entry point ----------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=str(C.TOOL_REPO), help="repository root (default: the one this file lies in)")
    ap.add_argument("--config", default=None, help="config (default: tools/catalog/config.yaml under the root)")
    sub = ap.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="recompute the AUTO-CATALOG sections of entity catalogs")
    g.add_argument("--entity", action="append", metavar="PATH", help="an entity (repeatable)")
    g.add_argument("--all", action="store_true", help="every entity; those without markers are skipped and counted")
    g.add_argument("--dry-run", action="store_true", help="write nothing, name the catalogs that would change")
    g.add_argument("--stats", action="store_true", help="size of each section that would be written "
                   "(hypothetical sections for every listed directory when the catalog has no markers)")

    sub.add_parser("stage", help="for the pre-commit hook: recompute from the git index and stage the result")

    v = sub.add_parser("verify", help="print the catalogs of a commit whose sections are stale; exit 1 when "
                       "there is one, 2 when the commit could not be checked")
    v.add_argument("--ref", default="HEAD", help="the commit checked (default: HEAD)")

    c = sub.add_parser("check", help="files in scope without a description — the linter's external-check format")
    c.add_argument("--summary", action="store_true", help="counts instead of findings")

    m = sub.add_parser("migrate", help="move descriptions from catalog.md into file headers")
    mode = m.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="the control run (default): a report, nothing written")
    mode.add_argument("--write", action="store_true", help="write the proven descriptions into headers")
    m.add_argument("--entity", action="append", metavar="PATH", help="limit to an entity (repeatable)")
    m.add_argument("--json", action="store_true", help="the report as JSON")
    m.add_argument("--limit", type=int, default=None, help="list at most this many items per list in the text report")

    dp = sub.add_parser("describe-plan", help="what the wave of descriptions has to describe, cut into batches "
                        "by what a subagent reads; writes nothing")
    dp.add_argument("--budget-chars", type=int, default=D.DEFAULT_BUDGET_CHARS, metavar="N",
                    help=f"characters one batch may cost (default: {D.DEFAULT_BUDGET_CHARS})")
    dp.add_argument("--head-chars", type=int, default=D.DEFAULT_HEAD_CHARS, metavar="N",
                    help=f"characters of a file's head a subagent reads (default: {D.DEFAULT_HEAD_CHARS})")
    dp.add_argument("--entity", action="append", metavar="PATH", help="limit to an entity (repeatable)")
    dp.add_argument("--json", action="store_true", help="the plan as JSON")

    da = sub.add_parser("describe-apply", help="put the descriptions a subagent returned into the headers, "
                        "refusing each invalid one with its reason")
    da.add_argument("result", nargs="+", metavar="RESULT.json",
                    help="a list of {\"sciezka\": …, \"opis\": …} (`plik` is read as `sciezka`)")
    da.add_argument("--dry-run", action="store_true", help="validate and report, write nothing")

    ms = sub.add_parser("measure", help="the share of commits that change a catalog, and change its hand-written "
                        "part, in a window of git history — the measure of this change")
    ms.add_argument("--since", required=True, help="start of the window, a date git understands")
    ms.add_argument("--until", required=True, help="end of the window")
    ms.add_argument("--ref", default="HEAD", help="the history counted (default: HEAD)")
    ms.add_argument("--json", action="store_true", help="the counts as JSON")

    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        rules = C.load_rules(root, Path(args.config) if args.config else None)
    except C.ConfigError as exc:
        if args.command == "stage":
            say(f"catalog: sekcje katalogów nie zostały przeliczone dla tego commita — {exc}")
            return 0
        say(f"catalog: {exc}")
        return 2
    handler = {"generate": cmd_generate, "stage": cmd_stage, "verify": cmd_verify,
               "check": cmd_check, "migrate": cmd_migrate,
               "describe-plan": cmd_describe_plan, "describe-apply": cmd_describe_apply,
               "measure": cmd_measure}[args.command]
    return handler(args, rules)


if __name__ == "__main__":
    sys.exit(main())
