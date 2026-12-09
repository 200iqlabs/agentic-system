---
description: Reserving a task number by pushing the new task to origin — the two commands, how a reservation runs and when it renumbers, the attempt limit and exit codes, what the local branch gets, what the reservation commit skips, the cloud-session path, configuration and tests. Open it before calling reserve.py, wiring it into a skill, or reading a failed reservation in the events ledger.
updated: 2026-10-25
review: after the first week of reservations on both stations — attempts, renumberings and failures from git log and the ledger
---

# tools/task-reserve — a task number reserved by a push

## Why it exists

The registry generator numbers a new task as the highest number in the working tree plus one (`regen.py --next-id`). Two stations on diverged branches therefore give two tasks the same number, and the collision shows only when the branches meet on origin — 12.08, 08.09, 06.10. By then the number has usually left the station in a prompt or a message, and references to it sit in several files.

The method: the number stays the task's identity and a push reserves it — the script counts the number, the new task goes to origin at once, an accepted push means the number is free, a rejected one means renumber and push again. Rule R17: synchronisation at task creation is urgent, because it lets the number change before anything refers to it. The task: reserving a task number by push. The contract: the OpenSpec change `rezerwacja-numeru-zadania` (vendor material).

## Commands

```bash
tools/py tools/task-reserve/reserve.py next                       # first free number, after a fetch
tools/py tools/task-reserve/reserve.py next --no-fetch            # from the last fetch, no network
tools/py tools/task-reserve/reserve.py next --entity company      # id_scheme: entity-random — drawn under the entity's prefix
tools/py tools/task-reserve/reserve.py claim <task file>          # reserve: commit, push, local copy
tools/py tools/task-reserve/reserve.py claim <task file> -m "docs(X): założone zadanie {id} …"
tools/py tools/task-reserve/reserve.py claim <task file> --dry-run # what it would do, nothing written
tools/py tools/task-reserve/reserve.py claim <task file> --json    # one JSON object instead of lines
```

`next` prints the number alone on stdout; without the network it prints the number from the local view and says so on stderr. `claim` prints notes, a `[branch sha] subject` line for the commit the branch got (the session register picks commits up from that line), and as its last line one sentence saying what happened — with the final number first, because that is the number the agent writes into references.

| Exit code | Meaning |
|---|---|
| 0 | reserved, and the local branch has the files (with `--dry-run`: reservable) |
| 1 | reserved on origin, but the local commit is left to the agent — detached HEAD, a git operation in progress, a branch that kept moving |
| 2 | not reserved — refused (the agent fixes something) or failed (the system did; a ledger entry is left) |

## How a reservation runs

1. **Prepare — only new, valid task files.** A reservation carries task files and nothing else; there is no option to add another file. Every named file must be:
   - a task — `.md` directly in a `tasks/` directory, not in the archive — in a directory the contract allows: one entity's, as the generator resolves them through `layout.py`, and the registry's only while the contract lets it take new tasks. With `registry_takes_tasks: false` in the task contract (this repository since 12.10.2026) a task straight in the registry is refused with a sentence naming where it goes — the narrowest entity, up to the company; the registry and its archive still count when a number is given out;
   - new — absent from `HEAD`. A task already committed locally went through the hooks with a commit of its own, and synchronisation settles its number (step 5c of `sa-sync-git`);
   - valid — its header passes `task_header.problems` against the task contract: the same function and the same contract the generator (and so the pre-commit hook) and the linter judge a header with. The reservation commit skips the hook, so the check is made here, and a header the contract refuses is never pushed.
   - short enough — its title fits the task-title limit of the length standard (`tools/context-lint/text_length.yaml`), unless its variant is `report` or its exclusions name the path: block 25 of the pre-commit hook halts a new title over the limit, and the reservation commit skips the hook, so the check is made here; a title over the limit is refused with its length and the limit, and nothing is pushed. A standard that cannot be read refuses nothing.

   All of them must belong to one scope — a commit has one. The message check runs once (below).
2. **Fetch** the remote's main branch by an explicit refspec, with `gc.auto=0` and `maintenance.auto=false`.
3. **Count what is taken.** A number is taken when a task file — archives included, the published template excluded — holds it on the remote's main branch, in `HEAD`, or in the working tree, tracked or untracked and not ignored. The working tree counts because another session on this station may have written a task it has not committed yet. Which file is a task and which number it holds is decided by the template's header module, `task_header.py`, the same one the generator and the linter ask.
4. **Renumber when taken.** A task whose number another file holds gets the highest taken number plus one (see *Renumbering*).
5. **Check the paths against the remote.** A path the remote already holds is refused, whatever its content: another task took the slug, or this one was reserved before.
6. **Build the commit on the remote's tip**, on a temporary index: the tip's tree plus the task files, the tip as parent. The real index — where other sessions' staged work may sit — is not touched.
7. **Check the tree before `commit-tree`.** Against its parent, the tree may only add the reserved task files: each an added path (`A`), a plain file, in a `tasks/` directory, with a header that passes the contract and carries the number the reservation settled on. Anything else — a modified or deleted path, a file outside `tasks/`, a task nobody named — and nothing is committed or pushed. The check reads the tree itself, not the list of what was meant to go in.
8. **Push** it to the main branch, without force, and read the answer (*Attempts*).
9. **Give the local branch the same patch** (*The local branch*).

## The two shapes of a number

The task contract's `id_scheme` says how a new number is made (tools/tasks/README.md → *Identyfikator zadania*). `sequential` (this repository): `<id_prefix>-<number>`, the highest number held plus one. `entity-random` (a client's repository from its start): `<entity prefix>-NNNN`, drawn from 1000–9999 until no task on the remote's main branch, in `HEAD` or in the working tree holds it — `next` then needs `--entity` (the entity folder the task is born in, or `company`) and refuses without it, or for an entity with no prefix, naming the file to fill in. A drawn number makes a reservation less needed — two stations draw the same number rarely — but `claim` works the same for it. Both shapes are read whatever the scheme: a task file carrying either may be claimed, and both count as taken.

## Renumbering

A taken number is replaced by the shape it has: a sequential one by the next free number of the series, a drawn one by a new draw **in the same prefix** — the prefix says where the task was born. The draw is seeded by the old number and the task's path, so `--dry-run` names the number the reservation then gives.


The old number is rewritten in the task file — its `id` field and any mention in its body, since every line of a new file is this reservation's — and in the commit message, which also gets a paragraph `Rezerwacja numeru: <old> zajęty na originie — zadanie dostało <new>.` (counted later with `git log --grep "Rezerwacja numeru:"`). A number one digit longer (`REPO-80` against `REPO-8`) is never touched, and several renumberings go in one pass, so 8→9 and 9→10 never chain into 8→10.

References outside the task file are not looked for, and no other file can go into the reservation. R17 says there are none yet — the agent writes references after the reservation, with the number it returned, in an ordinary commit that goes through the hooks. That order is the skill's to keep, not the script's.

## Attempts

| Push answer | What happens next |
|---|---|
| accepted | reserved |
| rejected (`[rejected]`) — the branch moved after the fetch | fetch and recount at once, after a random pause up to `pause_seconds`; a rejection does not mean the number is taken, so the number changes only when the recount shows another holder |
| refused by the remote (`[remote rejected]`) — a protected branch, a hook | failure at once: policy, not a race, and another attempt would get the same answer |
| network error, time limit, anything else | a pause doubling from `pause_seconds`, then another attempt |

All attempts together stay within `max_attempts`; a failed fetch uses one too. A push whose answer was lost — a timeout after the remote took the commit — does not produce a second commit: the next fetch shows the commit on the remote and the reservation ends there; after the last attempt the script looks once more before reporting a failure.

A failure (limit reached, refusal by the remote) leaves the task file where it is, with the number last counted as a provisional one, and writes one `przebieg_synchronizacji` entry with `wynik: blad`, `system: git/<remote>` and the task's number to the events ledger — a detected problem of the system has to leave a trace someone can take up. A successful reservation writes no entry: the commit on the remote is its trace, and an `ok` entry would pass for a synchronisation of the branch, which the `last-sync` heartbeat signal counts. A refusal the agent can act on (a file that is not a new task, a header the contract refuses, a path taken, two scopes, the message check, a tree that would carry more than the task) writes nothing either.

## The local branch

After the push the current branch gets the reserved files:

- the branch stood on the tip the commit was built on — it moves to the reservation commit (`update-ref` with the old value, so a commit landing meanwhile is not lost);
- otherwise — a commit on `HEAD` with HEAD's tree plus the reserved files and the same message, i.e. **the identical patch**.

The index gets the files' entries first and the branch moves second; the other order would leave, for a moment, a deletion staged against the new `HEAD`. No other index entry changes. A branch that moved meanwhile gets the step again on the new `HEAD`, up to three times.

The identical patch is deliberate. A rebase drops such a commit as already upstream, and the integrity check of the mechanical synchronisation explains its absence (`git cherry`); a merge takes two identical additions of one file without a conflict; the session register, which looks a rebased commit up by its subject, finds the reservation commit with the same subject. A commit carrying anything else would come through a rebase as a second commit with the same subject.

## What the reservation commit skips

Neither commit goes through the repository's hooks — the one on the remote is built with plumbing, and the local one is its copy. That is why it may carry nothing but new task files, checked as above: a reservation is not a way to put anything else on the main branch past the hooks.

| What a hook would have done | What covers it |
|---|---|
| validated the task header against the contract (pre-commit, block 3, the generator) | the same function, `task_header.problems`, with the same contract, before the first push and again on the tree right before `commit-tree`; a header it refuses is never pushed |
| the regenerated registry index and the entity board's `AUTO` section | catch up at the next commit carrying a task file (pre-commit, block 3) or at a synchronisation's regeneration; the generator reads the task files, not the index |
| the check of the message — a note for the owner of somebody else's task (`commit-msg`) | the script runs the same check itself before the push, on a temporary index holding `HEAD` plus the reservation's files, so `git diff --cached` shows the check exactly what the reservation commits; exit 3 refuses, as in the hook |
| the session register entry | the `[branch sha] subject` line the script prints |
| the synchronisation after the commit | not needed: the commit is already on the remote |

## Cloud sessions

A cloud session has its own clone in a container, sometimes tracking only the session's branch, with no git hooks, and works on a `claude/…` branch. The script needs nothing different there: it fetches and pushes the main branch by explicit refspecs whatever the current branch is, and the session branch gets the commit with the identical patch. Merging `origin/main` into the session branch at the end of the turn (the rule that a cloud session merges with the main branch before it hands the turn back) takes both identical additions cleanly.

Left outside the repository, and named in the OpenSpec change: the first client remote, where a protected main branch turns every attempt into "refused by the remote" — reservation then does not work there and renumbering at synchronisation stays. The other two were settled in cloud sessions: the container's git proxy lets a push to `refs/heads/main` through from a `claude/…` branch (08.10: `reserve.py claim` exited 0 on the first of five attempts; 10.10: the bare commands `git push origin HEAD:main` and `git push origin <sha>:refs/heads/main` went through too), and the commit identity in the cloud is set by four `GIT_*` variables of the cloud environment (closed 09.10).

## What it never does

Push with force; commit or push any file but new, valid task files — there is no option for another file; touch any working-tree file other than the ones named; stage anything else; rebase or merge the local branch; reserve a task already committed; follow references outside the task file.

## Configuration

[`deployment.yaml`](deployment.yaml), read with the foundation's deployment reader: the remote, the task contract's path, the directories not scanned, attempts and pauses, the default message and the renumbering paragraph, the message check and the ledger script. Each key names the variable that overrides it on one station or in a test. The main branch is not among them: it comes from `main_branch` in [`tools/deployment/deployment.yaml`](../deployment/deployment.yaml), the one home every tool shares (`main` when it is not set), and `TASK_RESERVE_BRANCH` overrides it for the reservation alone. The code knows no path of this repository and finds the foundation's modules in either layout (`tools/…` or `tools/…`), so it moves to the template unchanged — together with `tools/sync-git/` and `tools/sync-mechanical/`.

## Tests

```bash
tools/py -m unittest discover -s tools/task-reserve/tests     # about 2 minutes on Windows
```

Under `id_scheme: entity-random` (`EntityRandomTest`): `next --entity` draws under the company's and a department's prefix, refuses without `--entity` and for an entity with no prefix; a drawn number taken on the origin is drawn again in the same prefix; a free drawn number is reserved as it stands; an old `<prefix>-<number>` still renumbers in its series.

43 cases on throwaway repositories — a bare origin and stations cloned from it, never the real origin: the next number from the remote, `HEAD` and the working tree, and without the network; a free number with other sessions' work in progress left byte for byte; a station with its own commit getting the identical patch and a rebase dropping it; the race of two stations for one number, staged between one station's fetch and its push, ending with every number held by one file; a race with no new task keeping the number; the attempt limit with its ledger entry; a lost push answer with no second commit; a refusal by a server hook; renumbering in the task file and the message, with a longer number left alone; the gates against carrying anything else — no option and no API parameter for another file, a header the contract refuses (four ways), a title over the length standard's limit, a `tasks/` directory the contract does not allow, a task straight in a registry closed to new tasks (and the number still counted past its archive), a task already committed locally, a path the remote already holds, a second claim of the same file, and a tree that would carry a file outside `tasks/` or an unnamed task, staged by swapping the tree builder — each ending with origin untouched; two scopes; the message check, which sees only the reservation's files; the registry's scope; a dry run; a detached `HEAD`; a CRLF checkout; a cloud session branch in a single-branch clone merged with the main branch; a full mechanical synchronisation run after a reservation, configured as this repository configures it; and both output forms.
