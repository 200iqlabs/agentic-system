# tools/events — the events ledger

One append-only ledger for the whole repository: what happened, when, by whom, and to which entity. It records the facts a board would otherwise lose — a material taken in, a block and its lifting, a decision, an act that leaves the repository and the consent before it. No model anywhere in the path: plain parsing against a contract.

## Layout

Each writer — a Claude Code session, or a script run with no session — appends to its own stream file, so two sessions never touch the same file and nothing has to be merged:

```
events/<YYYY>/<MM>/<stream id>.jsonl
```

The first line of a stream describes the stream; every further line is one entry with an id (`EV-<UTC time>Z-<writer>-<suffix>`). Readers take every stream and order the entries by id. The entry types and the fields each one carries are in `schema.yaml` — the contract every script here reads; nothing else defines them.

The ledger is a long file: never read it whole — ask a script below, or `grep` for one id.

## Scripts

| Script | What it does |
|---|---|
| `append.py` | the only sanctioned way to write: YAML on stdin (one entry or a list), id and time allocated, every entry checked against the contract and the whole ledger, the batch appended whole or not at all; `--dry-run` checks and writes nothing |
| `validate.py` | checks the whole ledger, read-only: shape errors, unknown types or fields, duplicated ids, broken references; exit 1 on an ERROR |
| `chain.py` | reports acts as chains — intent → consent → result — and what is missing in each: a result with no consent, a consent written after the act, an act with no intent |
| `project.py` | writes the live blocks (a `blokada` entry with no lifting entry) into the board of their entity, between `<!-- AUTO-BLOCK:START -->` and `<!-- AUTO-BLOCK:END -->`; a board opts in by carrying the markers |
| `box_ledger.py` | checks the optional `ledger` section of each department's `box.yaml` against the contract |
| `ledger.py`, `stream_write.py` | the library the scripts share: the contract, the line format, the id, the locked append |

```bash
tools/py tools/events/append.py --dry-run <<'EOF'
- typ: blokada
  encja: departments/EXAMPLE_SALES
  co: "waiting for the signed order"
  pilka_po: "the client"
EOF
tools/py tools/events/validate.py --quiet
tools/py tools/events/chain.py --dzien 2026-01-15
tools/py tools/events/project.py --check
```

## Who writes here

The tools, not the model by hand: taking in raw material (`tools/inbox/`), the exchange of changes with the team (`tools/sync-*`), recording decisions during onboarding, and the pre-commit hook, which stages the streams the commit's session wrote and recomputes the block regions of the boards. A person or an agent writes an entry only through `append.py`.

