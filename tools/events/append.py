#!/usr/bin/env python3
"""Append entries to the events ledger — the only sanctioned way to write it.

Input is YAML on stdin (or --file): one entry as a mapping, or a batch as a list. The
script allocates `id` (time + writer + random suffix), fills `kiedy` with the current time
when it is missing, `sesja` with the Claude Code session and — for the types the
contract lists under `station_filled`, when the entry does not carry it — `stacja` with
the name the station's identity file gives, checks every entry against
the contract and against the whole ledger, and appends the whole batch or nothing to this
stream's file (`events/YYYY/MM/<stream>.jsonl`). The ids, the stream's file and the
locked append are stream_write.py's, the one home of the write. It prints one line per written
entry, id first, so a caller can keep the ids (e.g. in its state file).

The stream is --stream, else $EVENTS_STREAM, else the Claude Code session
($CLAUDE_CODE_SESSION_ID — subagents share it with their parent), else a run of its own.

    tools/py tools/events/append.py <<'EOF'
    - typ: dostawa
      faza: zamiar
      encja: departments/EXAMPLE_SALES
      co: follow-up 2/3
      komu: item-1
      kanal: email
    EOF

A result without a consent in the trace is written anyway — the act has already
happened and hiding it would be worse — but the script says so loudly.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ledger as L
import minischema
import stream_write as S  # the write of one stream — ids, file, line, lock; ledger.py loaded it


# The help's example: an intent of a record write, then the person's consent that releases it — a list in
# brackets even for one id.
EXAMPLE = """\
Example — an intent of a record write, then the person's consent releasing it by the id printed:

  tools/py tools/events/append.py <<'EOF'
  typ: zapis_do_systemu_rekordu
  faza: zamiar
  encja: <entity folder>
  system: <system>/<base>
  tabela: <table>
  operacja: update
  pola: [<field>]
  EOF
  tools/py tools/events/append.py <<'EOF'
  typ: decyzja
  encja: <entity folder>
  co: <the person's words>
  przez: <person id>
  zwalnia: [<intent id>]
  EOF"""


def contract_epilog() -> str:
    """The bodies and shapes from the contract, then the example — what `--help` prints after the options."""
    try:
        bodies = L.contract_help(L.load_contract())
    except Exception as exc:  # noqa: BLE001 — the help still names where the contract is
        bodies = f"The contract is tools/events/schema.yaml (it could not be read here: {exc})."
    return f"{bodies}\n\n{EXAMPLE}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog=contract_epilog(),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", help="YAML with one entry or a list of entries (default: stdin)")
    ap.add_argument("--writer", help="person id of the writer (default: $EVENTS_WRITER, then the git identity)")
    ap.add_argument("--stream", help="stream id (default: $EVENTS_STREAM, then the Claude Code session)")
    ap.add_argument("--root", default=str(L.ROOT), help="repository root (paths in entries resolve against it)")
    ap.add_argument("--dry-run", action="store_true", help="check and print the lines, write nothing")
    ap.add_argument("--ids-only", action="store_true", help="print only the allocated ids, one per line")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    contract = L.load_contract()
    # A missing or unreadable --file is the caller's slip, not a crash of this script: it gets one line and
    # the refusal's exit code, so the failure capture does not count it as `awaria-skryptu` — before this,
    # every such slip reached the ledger and clients' diagnostic packages as a crash of the tool (19.11).
    try:
        text = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
    except (OSError, UnicodeDecodeError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        print(f"events: nothing written — cannot read the input file {args.file!r}: {reason}; "
              "write the YAML file first or pass the entries on stdin", file=sys.stderr)
        return 1
    try:
        payload = minischema.load_yaml(text)
    except Exception as exc:  # noqa: BLE001 — report any parse failure the same way
        print(f"events: input is not valid YAML: {exc}", file=sys.stderr)
        return 1
    batch = payload if isinstance(payload, list) else [payload]
    if not batch or not all(isinstance(x, dict) for x in batch):
        print("events: input must be a mapping or a list of mappings", file=sys.stderr)
        return 1
    for owned in ("id", "sesja"):
        if any(owned in x for x in batch):
            print(f"events: `{owned}` is filled by this script — remove it from the input", file=sys.stderr)
            return 1
    writer = L.resolve_writer(args.writer, root)
    stream = S.resolve_stream(args.stream)
    path = S.stream_path(L.events_dir(contract, root), stream)
    existing = L.read_all(root, contract)
    target = path.relative_to(root).as_posix()
    broken = [f for f in existing.findings if f.level == "ERROR"]
    if any(f.source == target for f in broken):
        print(f"events: this stream's file is broken — fix it before appending ({target}):", file=sys.stderr)
        for f in broken:
            if f.source == target:
                print("  " + f.render(), file=sys.stderr)
        return 1
    if broken:
        print(f"events: UWAGA — {len(broken)} broken line(s) in other streams; run tools/events/validate.py",
              file=sys.stderr)
    taken = {e.id for e in existing.entries}
    now = datetime.now(timezone.utc)
    stamps = [L.id_time(e.id) for e in existing.entries if L.ID_RE.match(e.id)]
    if stamps:
        latest = max(stamps)
        if now < latest - timedelta(minutes=10):
            print(f"events: WARNING — the clock says {now.isoformat()}, earlier than the newest entry "
                  f"({latest.isoformat()}); check the station's date before trusting these ids", file=sys.stderr)
    ids = S.new_ids(writer, len(batch), taken, now)
    stamp = S.now_local()

    session = S.session()
    people, prefix = L.registry_contract(root)
    with_station = L.station_types(contract)
    station = (L.resolve_station(root, contract)
               if any(x.get("typ") in with_station and L.STATION_FIELD not in x for x in batch) else None)
    new_entries: list[L.Entry] = []
    problems: list[str] = []
    for n, (raw, event_id) in enumerate(zip(batch, ids), start=1):
        data = {"id": event_id, **raw}
        data.setdefault("kiedy", stamp)
        if session:
            data["sesja"] = session
        if station and data.get("typ") in with_station:
            data.setdefault(L.STATION_FIELD, station)
        for level, msg in L.check_entry(data, contract, people, prefix, root, strict_paths=True):
            problems.append(f"entry {n}: {level} {msg}")
        new_entries.append(L.Entry(line_no=0, data=data))
    refs = L.check_references(existing.entries, contract, new=new_entries, root=root)
    for f in refs:
        n = next((i for i, e in enumerate(new_entries, start=1) if e.id == f.event_id), "?")
        if f.level == "ERROR":
            problems.append(f"entry {n}: ERROR {f.message}")
    if problems:
        print("events: nothing written —", file=sys.stderr)
        for p in problems:
            print("  " + p, file=sys.stderr)
        return 1

    lines = [L.dump_line(e.data, contract) for e in new_entries]
    if args.dry_run:
        print("\n".join(lines))
        return 0
    try:
        S.append_stream(path, S.stream_header(stream, now), lines, ids)
    except RuntimeError as exc:
        print(f"events: nothing written — {exc}; run again", file=sys.stderr)
        return 1

    for f in refs:
        if f.level == "WARN":
            print(f"events: UWAGA {f.event_id}: {f.message}", file=sys.stderr)
    for e in new_entries:
        if args.ids_only:
            print(e.id)
            continue
        d = e.data
        what = d.get("co") or d.get("czym") or d.get("tabela") or ""
        phase = f" {d['faza']}" if d.get("faza") else ""
        print(f"{e.id}  {e.typ}{phase}  {what}".rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
