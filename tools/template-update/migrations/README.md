---
description: Migrations of the files a client writes — the scripts a foundation release carries when it changes the shape of a register, a store or a header the client fills in, which the update runs to rewrite the client's file in the new shape with every value kept; the contract a migration keeps, the helper it is built on, how the update runs it, and when one is written and removed. Open it before writing a migration, before a release that changes the shape of a client's file, or when an update's plan shows MIGRATE.
updated: 2026-11-15
review: when update.py changes how it runs migrations, when _migration.py changes, and at the first release that carries a migration
---

# Migrations of the client's files

## Why they exist

A client writes some foundation-shaped files itself: registers it adds rows to, stores whose counters it raises, headers of its tasks, the configuration it fills in at setup (the `keep` list of the update). The update never replaces them — they hold the client's values — so when a release changes their shape (a key renamed, a file moved, a value spelled anew), the client's copy stays in the old shape while the release's tools read only the new one. A release that does this therefore carries a **migration**: a script that rewrites the client's file in the new shape and keeps every value in it. The update runs it; nobody at the client edits a file by hand ([`../README.md`](../README.md) → *A file your repository writes into is never one the template ships*).

## How the update runs them

`tools/template-update/update.py` takes the migrations from the release it fetched, never from the copy here, so the plan and the write use the same code:

1. **The plan** runs the release's migrations in the order of their names on a copy of the repository — the files git tracks, byte for byte, as they stand on disk (untracked and ignored files stay behind). Each runs without `--write`, then with it on the copy, so the next one reads its result: a release carries every migration a client on an older release may need, and one file can pass through several in turn (`rzeczy` → `items` in one release, `items` → `things` in a later one). Each file a migration would rewrite is a `MIGRATE` line naming the migration, the release its files come from and what changes. The repository itself is not touched; without `--write` a migration only reads, and the plan checks that `git status` of the copy is the same after it. Copying costs time with the number of files — about a second and a half per thousand on a Windows station.
2. **What stops `--apply`** before anything is written — a migration that refuses a file (a file in a mixed shape, a value it cannot map), prints no valid result, names a file no migration may write, or would rewrite a file with uncommitted changes. The plan shows it as `CONFLICT` (the migration) or `SKIP` (the file), and runs none of the migrations after it: they would read the files it left in the old shape. Under the new tools a file left in the old shape is the very failure migrations exist for, so the update writes nothing of the release until it is fixed.
3. **`--apply`** writes the release's files, then runs each migration that had work with `--write`, then once more without it: a second run that still finds work is reported as `FAILED`, as is a migration that fails at the write, with the command to run it again. A failure never undoes the update.
4. **`--only`** runs no migration — they rewrite files outside the paths it names — and the plan says the release carries some.

Every migration is idempotent, so the update runs all the release carries on every run and records nothing about which already ran: a repository already in the new shape gives an empty result. A fresh installation runs them too, and finds nothing to do.

## The contract

| What | Rule |
|---|---|
| Name | `NNNN-<slug>.py` directly in this folder — four digits of order, then lowercase words joined by `-` (`0003-measure-ids-in-english.py`). The update runs them in the order of the names; nothing else here (`_migration.py`, `tests/`, this file) matches, so nothing else is run |
| Releases | the module docstring's first line says what changes; the constant `FROM_RELEASE = "wydanie-RRRR-MM-DD"` names the last release whose files have the old shape — the plan prints it. The migration takes a client from that release, and every older one it can read, to the first release that carries the file |
| Call | `<migration>.py <root> [--write]`, run by the interpreter `tools/py` chose, with the repository's root as the working directory |
| Result | exit 0 and one JSON object on stdout, `{"changes": [{"path": "...", "note": "..."}]}` — every file it would rewrite (dry run) or rewrote (`--write`), paths from the root with `/`; nothing else on stdout. Exit 1 and the reason on stderr when it refuses a file, having written nothing |
| Reach | files of this repository the client writes: outside the update's `paths`, and the `keep` files. Never a foundation file (the update writes those), `.git/`, `tools/template-update/synced.json`, or the history in `events/` and `sessions/` — the history is rewritten under new names only by a person's own command. The update refuses a result naming any of them |
| Values | every value the client wrote survives, and nothing else in the file changes — comments, order, quotes and line endings stay byte for byte. A value the migration cannot map is a refusal naming the file, never a guess |
| Idempotent | a file already in the new shape is no change; the second run of a migration finds nothing. A file holding both shapes is refused, with the lines to fix |
| Station | only the repository's files. The state of a station (outside the repository) and the scheduler of its system are not migrated here — that is a step on each station, which this folder does not have yet |
| No vendor values | the migration ships to every client: it carries no names of ours — no person, client, department or repository of the vendor — in its maps, messages or tests |
| Test | `tests/test_NNNN_<slug>.py` beside it: old shape → new with every value kept, new shape → no change, mixed → refused, second run → empty. `test_migrations.py` one folder up checks every shipped migration against this table |

## The helper

`_migration.py` does what is the same in every migration, so a migration says only how one kind of file changes shape. A migration is a function that yields what would change, reading and never writing:

```python
"""Measures are listed under `measures`, not `miary` — every value kept."""

from _migration import Change, Refused, main, read_text, tracked

FROM_RELEASE = "wydanie-2026-11-04"


def plan(root):
    for rel in tracked(root, "departments/*/data/measures.yaml"):
        text, newline = read_text(root, rel)
        old, new = "\nmiary:" in "\n" + text, "\nmeasures:" in "\n" + text
        if old and new:
            raise Refused(f"{rel}: both `miary` and `measures` — keep the one with your values and run the update again")
        if old:
            yield Change(rel, ("\n" + text).replace("\nmiary:", "\nmeasures:")[1:], "`miary` → `measures`", newline)


if __name__ == "__main__":
    raise SystemExit(main(plan))
```

| Piece | What it does |
|---|---|
| `tracked(root, *patterns)` | the files git tracks matching git's glob pathspecs (`*` inside one folder, `**` across folders) — an untracked file is somebody's work in progress |
| `read_text(root, rel)` | the file as text with `\n` endings, and the endings it has on disk — pass them back to `Change` so a CRLF checkout stays CRLF; a file that is not UTF-8 is refused |
| `Change(path, text, note, newline)` | the file holds `text` after the migration; a change that leaves the file as it is, is dropped |
| `Rename(old, new, note)` | the file moves, through `git mv` when git tracks it; already moved is no change, both there is a refusal |
| `Refused(message)` | the migration cannot rewrite a file safely; the message names the file and what the person does |
| `main(plan)` | reads the arguments, works out every new content before it opens any file for writing, refuses a path outside the repository or through a link, writes only with `--write` (each file through a temporary file beside it) and prints the result |

A migration that renames a file also fixes what points at it in the client's files — a path in another register, a link in Markdown — in the same migration, so the update leaves no dead reference behind.

## When a migration is written, and when it goes

- **Written** in the change that alters the shape: the same commit changes the tool that reads the file and adds the migration with its test. A release whose trial update from the previous release shows new errors in a client's files lacks one.
- **The first release with this mechanism.** A repository whose update predates migrations gets this folder from that update but does not run it — its update is the old one. Its next run of `/update-tools` does, and the plan shows the `MIGRATE` lines. So the first release carrying this folder carries no migration; from the next one on, every client's update knows them.
- **Removed** once no deployment stands on `FROM_RELEASE` or an older release (the vendor's register of deployments says which release each one is on) — a release that drops it says so in its description.

## Tests

```bash
tools/py -m unittest tools/template-update/test_migrations.py
```

The helper on a small git repository; the update with a release that carries a migration — an old client repository reaches the new shape with every value kept, the release's tool then reads it, and a second run changes nothing; the refusals that stop `--apply`; and every migration shipped here against the contract.
