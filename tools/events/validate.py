#!/usr/bin/env python3
"""Check the whole events ledger — deterministic, read-only, no model.

Reports shape errors (a line that is not one entry, an unknown type, a missing or unknown
field, a duplicated id), broken references (a lifting entry with no block, a result or a
consent pointing at something that is not an intent) and, as warnings, what the ledger says
about consent: a result with no consent written before the act, and an act after a refusal;
and each department's
configuration of the ledger, the `ledger` section of its `box.yaml` (box_ledger.py: a writer
that does not exist, a type the contract does not know, a tool written in no known form). Paths that no longer
exist are warnings here — the ledger is append-only, so an old entry cannot be corrected,
only noticed.

Exit 0 when there is no ERROR, 1 otherwise. Same repository state, same output.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import box_ledger as B
import ledger as L


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=str(L.ROOT), help="repository root")
    ap.add_argument("--quiet", action="store_true", help="print only the summary line")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    contract = L.load_contract()
    ledger = L.read_all(root, contract)
    findings = L.check_ledger(ledger, contract, root)
    findings += B.check(root, contract)  # the departments' configuration of the ledger, with no entries too
    if not ledger.entries and not findings:
        print(f"events: no entries under {L.events_dir(contract, root)} — nothing to check")
        return 0
    findings.sort(key=lambda f: (f.source, f.line_no or 0, f.level))
    if not args.quiet:
        for f in findings:
            print(f.render())
    errors = sum(1 for f in findings if f.level == "ERROR")
    warnings = sum(1 for f in findings if f.level == "WARN")
    types: dict[str, int] = {}
    for e in ledger.entries:
        types[e.typ] = types.get(e.typ, 0) + 1
    breakdown = ", ".join(f"{k} {v}" for k, v in sorted(types.items())) or "no entries"
    print(f"events: {len(ledger.entries)} entries ({breakdown}) — {errors} errors, {warnings} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
