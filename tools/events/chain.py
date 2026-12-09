#!/usr/bin/env python3
"""Report what the ledger says about acts: intent → consent → result, and what is missing.

For every intent in the window: the consent that released it (who, when), a refusal if
there was one, and every result pointing back at it — with a verdict per intent:

    OK            consent written before the act, at least one result
    NO CONSENT    a result exists and no consent was ever written
    LATE CONSENT  the only consent was written after the act
    AFTER REFUSAL a result exists although the intent was turned down
    APPROVED      released, no result yet (not executed, or the result is not written)
    PENDING       neither consent nor refusal yet
    REFUSED       turned down, nothing done

Acts recorded without any intent (a plain `dostawa` or `zapis_do_systemu_rekordu`) are listed
separately — they are acts the protocol never saw.

    tools/py tools/events/chain.py --dzien 2026-09-24 --encja departments/EXAMPLE_SALES
    tools/py tools/events/chain.py --zamiar EV-20260925T074017.042Z-bob   # one chain
    tools/py tools/events/chain.py --zadanie REPO-461      # every entry of one task
    tools/py tools/events/chain.py --rekord item-1

--zamiar prints one intent's chain — consents, refusals, and the results with the records
they wrote — which is the road from a state item holding an intent id to the records.

--strict exits 1 when any intent in the window is NO CONSENT, LATE CONSENT or AFTER REFUSAL,
or when an act has no intent — the check of a day under the protocol.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import ledger as L

BAD = {"NO CONSENT", "LATE CONSENT", "AFTER REFUSAL"}


def verdict(chain: L.Chain) -> str:
    if chain.results:
        if chain.refusals and not chain.consents:
            return "AFTER REFUSAL"
        if not chain.consents:
            return "NO CONSENT"
        first = min(L.id_time(c.id) for c in chain.consents)
        acts = [L.when_latest(str(r.data.get("kiedy"))) for r in chain.results]
        return "LATE CONSENT" if first > min(acts) else "OK"
    if chain.consents:
        return "APPROVED"
    if chain.refusals:
        return "REFUSED"
    return "PENDING"


def local_day(e: L.Entry) -> date:
    value = str(e.data.get("kiedy"))
    return date.fromisoformat(value[:10])


def describe(e: L.Entry) -> str:
    d = e.data
    if e.typ == "dostawa":
        core = f"{d.get('co')} → {d.get('komu')}" + (f" ({d['kanal']})" if d.get("kanal") else "")
        if d.get("artefakt"):
            core += f" · {d['artefakt']}"
        return core
    if e.typ == "zapis_do_systemu_rekordu":
        rec = d.get("rekord") or d.get("pozycja") or "?"
        return f"{d.get('operacja')} {d.get('system')}/{d.get('tabela')} {rec}"
    if e.typ == "decyzja":
        return f"{d.get('co')} — {d.get('przez')}"
    if e.typ in ("zmiana_skilla", "zmiana_doktryny"):
        where = d.get("skill") or d.get("magazyn")
        rule = f" · {d['regula']}" if d.get("regula") else ""
        commit = f" · {d['commit']}" if d.get("commit") else ""
        return f"{d.get('co')} · {where}{rule}{commit}"
    return str(d.get("co") or d.get("czym") or "")


def print_chain(chain: L.Chain) -> str:
    """One chain as the window view prints it: the verdict line, then consents, refusals
    and results. Returns the verdict."""
    v = verdict(chain)
    print(f"{v:13} zamiar {chain.intent.id}  {describe(chain.intent)}")
    for x in chain.consents:
        print(f"{'':13}   zgoda   {x.id}  {describe(x)}")
    for x in chain.refusals:
        print(f"{'':13}   odmowa  {x.id}  {describe(x)}")
    for x in chain.results:
        print(f"{'':13}   wynik   {x.id}  {describe(x)}")
    return v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=str(L.ROOT), help="repository root")
    ap.add_argument("--dzien", help="one day (YYYY-MM-DD) of `kiedy`")
    ap.add_argument("--od", help="from this day (YYYY-MM-DD), inclusive")
    ap.add_argument("--do", dest="do_", help="to this day (YYYY-MM-DD), inclusive")
    ap.add_argument("--encja", help="only this entity (repo-relative path)")
    ap.add_argument("--zamiar", help="print the one chain of this intent id — its consents, refusals and results")
    ap.add_argument("--zadanie", help="list every entry of one task, in time order")
    ap.add_argument("--rekord", help="list every entry naming one record (rekord, pozycja, komu, artefakt)")
    ap.add_argument("--strict", action="store_true", help="exit 1 on an act without consent or intent")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    contract = L.load_contract()
    ledger = L.read_all(root, contract)
    entries = sorted(ledger.entries, key=L.sort_key)
    all_chains, loose = L.chains(entries, contract)

    if args.zamiar:
        chain = all_chains.get(args.zamiar)
        if chain is None:
            found = next((e for e in entries if e.id == args.zamiar), None)
            if found is None:
                print(f"events: {args.zamiar} is not in the ledger", file=sys.stderr)
            else:
                phase = f" {found.data['faza']}" if found.data.get("faza") else ""
                print(f"events: {args.zamiar} is not an intent (faza: zamiar) — it is a {found.typ}{phase}",
                      file=sys.stderr)
            return 1
        print_chain(chain)
        return 0

    if args.zadanie or args.rekord:
        keys = ("rekord", "pozycja", "komu", "artefakt")
        hits = [e for e in entries
                if (args.zadanie and e.data.get("zadanie") == args.zadanie)
                or (args.rekord and any(e.data.get(k) == args.rekord for k in keys))]
        for e in hits:
            phase = f" {e.data['faza']}" if e.data.get("faza") else ""
            print(f"{e.id}  {str(e.data.get('kiedy'))[:16]}  {e.typ}{phase}  {describe(e)}")
        print(f"events: {len(hits)} entr{'y' if len(hits) == 1 else 'ies'}")
        return 0

    lo = date.fromisoformat(args.dzien or args.od) if (args.dzien or args.od) else None
    hi = date.fromisoformat(args.dzien or args.do_) if (args.dzien or args.do_) else None

    def in_window(e: L.Entry) -> bool:
        if args.encja and str(e.data.get("encja", "")).rstrip("/") != args.encja.rstrip("/"):
            return False
        day = local_day(e)
        return (lo is None or day >= lo) and (hi is None or day <= hi)

    shown = [c for c in all_chains.values() if in_window(c.intent)]
    loose = [e for e in loose if in_window(e)]
    counts: dict[str, int] = {}
    for c in shown:
        v = print_chain(c)
        counts[v] = counts.get(v, 0) + 1
    for e in loose:
        print(f"{'NO INTENT':13} akt    {e.id}  {e.typ}  {describe(e)}")
    summary = ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "no intents"
    print(f"events: {len(shown)} intent(s) — {summary}; {len(loose)} act(s) without an intent")
    failing = sum(v for k, v in counts.items() if k in BAD) + len(loose)
    return 1 if (args.strict and failing) else 0


if __name__ == "__main__":
    sys.exit(main())
