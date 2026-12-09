---
description: "Table of the output contract of the skill sa-sync-git — what must hold after the run (branch, commits, number registers, registry versions, linter, restore tag, log, report) and who checks it; read before the report."
updated: 2026-11-22
review: when the procedure of the skill sa-sync-git or a tool these steps refer to changes
---

# sa-sync-git — output contract: the table

Part of the skill [`sa-sync-git`](SKILL.md): the full text of the steps that `SKILL.md` summarises. It binds just as `SKILL.md` does; you read it in full before you carry out a step.

## Contents

- Output contract

## Output contract

The result is a branch synchronised with origin and a report for the operator. The run is finished when every row of the table that applies to its path holds:

| What | Where | What must hold |
|---|---|---|
| branch and origin | the branch from `git rev-parse --abbrev-ref HEAD` and its upstream | after the push `git log --oneline origin/<gałąź>..HEAD` and `git log --oneline HEAD..origin/<gałąź>` are empty; with `bez-pusha` and on a stop the branch is not pushed, and the report says why (step 9, point 6) |
| commits | the branch's history | one commit per scope, the description `<prefiks>(<SCOPE>): <co zostało dowiezione>` with the scope from the scope tables (steps 2–3); after the merge our commits from before the synchronisation are in the history with the same commit hashes, and the merge commit has the subject from step 4 and the old HEAD as its first parent (integrity check, step 4); fixes — regeneration, renumbering — committed on top of it, and `$WT` clean before landing (step 8) |
| number registers | the tree that goes to origin | `tools/py tools/sync-git/task_ids.py verify` and `tools/py tools/sync-git/counters.py verify` with no duplicate and no dangling reference that were not in the baseline from the restore tag (step 7) |
| linter | the same tree | no new ERROR in the scope of the run (step 7) |
| restore tag | the repository | `sync-git-backup-<data>` created on the manual path before the first change (step 0.1) |
| entry in the event log | type `przebieg_synchronizacji` | `sync.py run` and `sync.py land` write it themselves; a plain `git push` you record through `tools/events/append.py` with `wynik: ok` (step 8) |
| report | the answer in the chat, in the person's language | seven parts in the order of step 9, and in them what the steps say to add to the report: the name of the restore tag (step 0.1), changes of sessions that are still working and the rebuilt files of the intersection (step 0.5), paths excluded by the argument (step 1), the number of the merge commit (step 9, point 3), staging of the log removed by the landing (the `uwaga:` line, step 8), the renumbering note for the other station and the things from 5e with the cost of reversing them (step 9, point 4) |

**Who checks.** There is no script that checks this contract as a whole. The state of the branch is checked by the git commands of step 0.1, the number registers — by the verifiers compared with the baseline from the restore tag, and the tree — by the linter with our configuration (step 7); the completeness of the report is checked by the operator, by reading it.
