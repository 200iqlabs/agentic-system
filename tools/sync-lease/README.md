---
description: The lease that keeps one holder at a time on a clone — a git ref changed by compare-and-swap, shared by every worktree, expiring on its own. The commands, the exit codes, what it does not cover yet, the tests. Open it before taking the lease, wiring it into a script, or reading a lease found held.
updated: 2026-11-06
review: when the mechanical synchronisation (tools/sync-mechanical/sync.py) takes the lease over from its lock file
---

# tools/sync-lease — one holder at a time on a clone

Work that must not run twice on one computer — finishing a stopped synchronisation, later the synchronisation itself — takes this lease first and gives it back after. Ten chats committing at once make ten attempts and one start; the other nine see the lease held and do nothing — one instance at a time per computer, independent of the harness.

## How it holds

- **A ref, not a file.** `refs/sync-mechanical/lease` points at a small JSON blob: `holder`, `station`, `pid` (optional), `started`, `renewed`, `expires`, `note`, and the `token` the holder got. Refs outside `refs/worktree/` live in the clone's common git directory, so the main checkout and every linked worktree see one lease.
- **Compare-and-swap.** Every change is `git update-ref <ref> <new> <old>` (or `-d <ref> <old>`): git moves the ref only when it still holds `<old>`, under its own lock file — the same on macOS, Linux and Windows. Of several callers racing for a free or expired lease exactly one wins; a holder whose lease was taken over can neither renew nor release it, so it cannot free somebody else's.
- **It expires.** `expires` is the truth: a lease past it may be taken by anyone. A holder that gives `--pid` — a long-lived process, such as a script that keeps the lease while it works — lets a caller on the same station take the lease early once that process is gone; a process id never lengthens a lease, because ids are reused, and a lease from another station is never judged by its process id.
- **Nothing leaves the computer.** The ref is never pushed (the synchronisation pushes named branches only) and the mechanical run's pruning leaves it alone: it prunes only refs named after a run's time.

## Commands

```bash
tools/py tools/sync-lease/lease.py acquire --holder <who> [--ttl 1800] [--pid N] [--note "<one line>"]
tools/py tools/sync-lease/lease.py renew   --token <token> [--ttl 1800]
tools/py tools/sync-lease/lease.py release --token <token>
tools/py tools/sync-lease/lease.py status
#   … [--ref refs/sync-mechanical/lease] [--root <a directory of the repository>]
```

Each prints one JSON object; `result` is one of `acquired`, `held`, `renewed`, `released`, `lost`, `not-held`, `free`, `expired`, `dead`, `unreadable`, `error`. `acquire` prints the `token` once — keep it for `renew` and `release`; a view of the lease never shows it. A takeover says why under `took_over` (`expired`, `dead`, `unreadable`).

| Exit | Meaning |
|---|---|
| 0 | done — acquired, renewed, released; `status` always |
| 1 | not done — held by another (`held`), taken over meanwhile (`lost`), not held by this token (`not-held`) |
| 2 | an error — no repository, a bad argument (`--ttl` from 1 to 86 400 s, a ref under `refs/` outside `refs/heads/` and `refs/worktree/`), git failing |

## Not covered yet

- **The mechanical synchronisation does not take the lease** — it keeps its own lock file (`sync-mechanical.lock`). While a stopped run is being finished, a run started by a commit stops at the waiting hand-off as it does today (`czeka nierozstrzygnięty przebieg`), so the two do not collide; when `sync.py` takes the lease over (the task about the synchronisation guard), this module is what it imports, with `--pid` of its own process and a renewal while it works.
- **No renewal from the background.** The default time to live covers a run of finishing a stopped synchronisation.

## Tests

```bash
tools/py -m unittest tools/sync-lease/tests/test_lease.py
```

Real git on throwaway repositories: take, hold, give back; an expired lease taken over, after which the old holder can neither renew nor release; a renewal; an unreadable lease; a dead process on this station freeing the lease early and a live one keeping it; another station's lease never judged by its process; a linked worktree sharing the lease; eight processes racing, three times, exactly one winner each time; the exit codes. The Windows process check (`OpenProcess`, `GetExitCodeProcess`) runs on every system against a fake of `kernel32`; on Windows the same tests run the real call. Run on macOS on 2026-11-06 — 18 tests, OK; not yet run on Windows.
