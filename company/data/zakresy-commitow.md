---
description: "The tables of canonical commit scopes: entities with their department and folder, and the system scopes of this repository; the commit scope tool reads them."
updated: 2026-10-22
review: when an entity is created, moved or removed
---

# Commit scopes — tables

The commit scope tool (`tools/commit-scope/commit_scope.py`) reads the two tables under the heading *Commit Convention* below and the foundation's table from `tools/commit-scopes.md`.

## Commit Convention

The canonical scopes of this repository:

| Canonical scope | Department | Folder | Rejected variants from history |
|---|---|---|---|
| `company` | — | `company/` | — |

System scopes — for changes outside entities:

| Scope | Covers |
|---|---|
| `tools` | `.githooks/` — the small entries of the git hooks, which call `tools/hooks/` |
