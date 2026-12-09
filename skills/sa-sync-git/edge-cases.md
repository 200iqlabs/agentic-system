---
description: "Full list of edge cases of the sa-sync-git skill — handled, deliberately not handled and unsettled; read when a run meets a case the steps do not describe."
updated: 2026-11-27
review: when the procedure of the sa-sync-git skill changes, or a tool these steps refer to
---

# sa-sync-git — edge cases

Part of the skill [`sa-sync-git`](SKILL.md): the full text of the steps that `SKILL.md` summarises. It binds exactly as `SKILL.md` does; you read it in full before you carry out the step.

## Contents

- Cases

## Cases

**Handled**

- *`sync.py` ends with the result `ok`, `pominiety`, `konflikt` or `blad`.* Continue according to the table of step 0.
- *Origin has nothing new.* Step 4 skipped entirely, fast-forward push (step 4).
- *Origin has new commits, and we have no unpushed ones.* No worktree and no merge commit — a fast-forward through `sync.py run --operator` (step 4).
- *A stopped mechanical run from before the merge trial stands in the middle of a rebase.* Abandoned with the command from `handoff.md`, then the manual path (step 0).
- *A change of a session that is still working.* It stays for the next sync and goes to the report, also in the "fresh chat" variant (step 0.5).
- *A file looks half-edited, or a commit's effect cannot be seen from the diff.* An item for the operator (steps 1 and 2, step 6).
- *A new entity without a row in the scope table.* The row in the same commit (step 2).
- *After a commit the hook leaves a dirty registry index or board, or the commit comes out empty.* According to step 3.
- *The unpushed commits contain a local merge.* It stays as it is, with the resolution it carries (step 4).
- *The worktree path together with the longest path in the repo reaches 260 characters.* A shorter directory, before the worktree is created (step 4).
- *After the merge the old HEAD or origin is not an ancestor of the result, the first parent of the merge commit is not the old HEAD, or the tree differs from a plain merge by more than resolved and generated files.* The main working directory stays untouched, and the matter goes to the operator (step 4, step 6, item 7).
- *A conflict in a list, a table, a scalar with a date or a generated file.* According to 5b and the recipe in the opening of step 5.
- *A collision of a task, decision or linter check number, a mixed line, an uncertain occurrence.* According to 5c.
- *A reference in a file to a commit hash from before the merge trial that is not on origin.* Not part of the procedure — outstanding ones were fixed once on 21.10, and new ones do not arise when merging (step 5.5).
- *A linter ERROR in scope or outside it, a red verifier result.* According to step 7, with a comparison against the baseline from the restore-point tag.
- *The branch moved meanwhile, or generated files or a session event log with a clean tail lie in the way of the fast-forward.* The ways forward of step 8; every other halt is a stop with the worktree and a description of the state.
- *Push rejected because origin moved meanwhile.* `sync.py run --operator`; when origin moves every minute and the push is rejected a second time — the same call twice more, then a question (step 8).
- *A branch without an upstream.* No push, with a line in the report (step 8). A request to bring it into the main branch — `sync.py bring` (step 0, *Another branch into the main branch*).
- *A request to bring in a night branch or another branch outside the cycle, with a stale state of tasks.* `sync.py bring` — in state files the state from the main branch when it is newer, the rest by the doctrine of step 5 (step 0).
- *Our task number went outside the station before it stood on origin.* Renumbered like any other, with `stary → nowy` in the report (step 5c).
- *Some local commits must not go to origin — an explicit instruction of the operator or someone else's work in progress.* Make a worktree from `origin/<gałąź>`, `git cherry-pick` only the commits that are to go, and push `HEAD:<gałąź>` from that worktree; do not touch the local branch. An ordinary synchronisation pushes all local commits (rule `sync-lokalne-commity-ida-na-origin-bez-pytania`).
- *`.git/index.lock` stopped step 8 — `reset --keep` refuses or the result was skipped.* Wait a dozen or so seconds and retry the step. A lock older than a few minutes, empty, with no git process and no open handles, treat as dead and remove after checking these three signals. A lock at which a git process is working stays — report the state to the operator.
- *A case covered neither by the doctrine of step 5 nor by the list of step 6.* To the batch of questions (step 6).

**Deliberately not handled**

- *Substantive closing of the session — extracting findings, archiving 🟢 rows, condensing.* Belongs to `/sa-close-session` and requires the operator's consent (Hard limits).
- *Sending messages, deliverables, switching `status: draft` to `sent`.* This is a command about git (Hard limits); the renumbering note is passed to the other station by the operator.
- *Repositories next to this one.* The skill does not touch them — a read-only repository or one with its own publishing cycle is synchronised by its own path (Hard limits).
- *The submodule pointer.* A bump is a separate decision with a scope from the scope table (Hard limits).
- *A new branch.* The skill works on the one you stand on (Hard limits).
- *Forcing — `--force`, `--force-with-lease`, a conflict settled by taking a side wholesale (`-X ours`, `-X theirs`, `-s ours`), `reset --hard`, a rescue stash.* A merge changes nothing in origin's history, so the push must be a fast-forward, and a side taken wholesale loses the other side's content without a trace (steps 4 and 8).
- *Synchronising systems of record outside git (CRM, payments).* Belongs to the synchronisation skills of those systems in the department or Company layer, not to this skill.

**Unsettled — stop and ask**


A case outside these lists is unsettled: stop and ask.
