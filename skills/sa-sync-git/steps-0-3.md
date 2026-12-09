---
description: "Full text of steps 0–3 of the skill sa-sync-git (mechanical run, restore point, reconnaissance, scope, split into commits, commits); read before each of these steps."
updated: 2026-11-27
review: when the procedure of the skill sa-sync-git or a tool these steps refer to changes
---

# sa-sync-git — steps 0–3: mechanical run, restore point, reconnaissance, scope, commits

Part of the skill [`sa-sync-git`](SKILL.md): the full text of the steps that `SKILL.md` summarises. It binds just as `SKILL.md` does; you read it in full before you carry out a step.

## Contents

- Step 0 — the mechanical run
- Another branch into the main branch — `sync.py bring`
- Step 0.1 — the restore point
- Step 0.5 — reconnaissance before you touch anything
- Who else works in this directory
- Step 1 — set the scope
- Why a fresh chat pulls in other people's work
- Step 2 — split into commits
- Step 3 — commit

## Step 0 — the mechanical run

The typical case — fetch, merge with origin, push — is done by a script with no model, the same one the post-commit hook starts in the background ([description](../../tools/sync-mechanical/README.md)). The skill starts with it and itself does only what the script does not do (commits, renumbering) or did not settle:

```bash
tools/py tools/sync-mechanical/sync.py run --operator      # z `bez-pusha`: `check` zamiast `run` — przebieg pushuje
```

`--operator`, because the skill always runs on a person's instruction: other sessions and fresh files do not stop such a run, and other people's work is protected by the fast-forward of the branch itself, which refuses rather than overwrites. Until 31.10 the guard skipped more than 90 % of runs here, and the agent rebuilt by hand what the script already can do.

The last line of the output says what happened:

| Result | What next |
|---|---|
| `ok` | The branch and origin agree. With no work of your own to commit in the scope from step 1 — straight to the report (step 9) with that sentence. With work — steps 1–3, then `sync.py run --operator` once more instead of steps 4–8, and its `ok` means the commits are pushed; lint (step 7) in the main working directory and the report. A second result other than `ok` — the row below that matches it. |
| `pominiety` | A git operation or another run is under way in the main working directory — the reason is in the sentence. The manual path would hit the same thing: wait and retry. If it does not clear — check who holds it and tell the operator. |
| `konflikt` | The sentence points to `handoff.md` — the files, both versions and the worktree in which the merge is under way („czeka nierozstrzygnięty przebieg” [a stopped run is waiting] is the same file from an earlier run, even one from the hook). You start from it: you settle in that worktree by the doctrine of step 5, then steps 7–8 with it as `$WT` (without `--scratch`, because the script cleans up the worktree directory itself); `OLD` is the ref `…/ours` named in the file. When the branch or origin has moved since the run stopped (compare with `handoff.md`), first bring the new changes into the result in that worktree, as in step 8 (the section "The branch moved meanwhile — merge the new commits" and the row `konflikt`: origin has commits the result does not have); you start over only when that fails — you abandon the run with the command from `handoff.md` and run `sync.py run --operator` once more. Rewritten history, a catch-up stopped by a conflict outside step 5, and a third move of the branch are not "it failed": there it is a stop or a question to the operator, as in step 8. A file from a run from before the merge trial (before 11.10) describes a worktree in the middle of a rebase — you do not finish that: you abandon it with the abandon command from `handoff.md` and take the manual path from step 0.1. |
| `blad` | The sentence goes into the report, and you take the manual path from step 0.1. |

`sync.py` does not commit dirty files, does not renumber and does not hide other people's work — the rest of this skill stays for what the run did not do.

### Another branch into the main branch — `sync.py bring`

1. **When.** The person asks to bring into the main branch a branch other than the current one with an upstream — a session branch without an upstream (usually from a worktree) or a night branch on origin; you recognise it by the sense of the request (`/sa-sync-git wprowadź <gałąź>`, "merge night branch X into main"). With `bez-pusha` you do not touch `bring`, because it pushes — the report says the branch is waiting to be brought in.
2. **What `bring` does.**
   - First an ordinary run of the main branch with origin, then the merge of the branch being brought in with the main branch in a separate worktree, the fast-forward of the main working directory and a push without forcing.
   - A state file — a task file of the registry, according to `bring.state_files` in [`tools/sync-mechanical/config.yaml`](../../tools/sync-mechanical/config.yaml) — changed on both sides is taken whole from the main branch when its last commit touching it has a strictly newer author date than the branch's last commit; the merge commit's description lists such files. The rest goes by the doctrine of step 5, and what the script does not settle ends with the result `konflikt` with `handoff.md`, like every run ([description](../../tools/sync-mechanical/README.md), section *Wprowadzenie innej gałęzi — `bring`*).
   - It does not touch the branch being brought in or its worktree — it does not move it, delete it or switch to it.
3. **Who starts it** — the main agent itself runs `tools/py tools/sync-mechanical/sync.py bring --branch '<gałąź>'` (the name in single quotes; a name with a character outside `[A-Za-z0-9._/-]`, or starting with anything other than a letter or a digit, you do not type into the shell — you ask the person about it; `bring` would refuse it anyway), from any directory of the repository, a worktree included, and goes by the table of results of *Step 0*. The difference: on `konflikt` with a stop in the ordinary phase (the sentence says the branch was not brought in), after landing it runs `bring` once more.
4. **`blad`** — on either path: the sentence goes into the report and to the person. Commits are not carried over by hand, path by path, unless the person asks for it.

## Step 0.1 — the restore point

Before you change anything:

```bash
git tag sync-git-backup-$(date +%Y%m%d-%H%M%S) HEAD
git fetch origin --prune
git status --porcelain
MAIN=$(tools/py tools/deployment/deployment.py get tools/deployment main_branch)   # gałąź główna (np. main)
git log --oneline origin/$MAIN..HEAD    # nasze niewypchnięte
git log --oneline HEAD..origin/$MAIN    # ich, do zaciągnięcia
```

The tag is the only thing that makes this whole exchange reversible after the push of a botched merge. Give its name in the final report — without it the operator has nothing to return to.

Take the branch from `git rev-parse --abbrev-ref HEAD`, and the upstream from `@{upstream}`. Do not assume
`main` — assuming a branch name is the same class of error as an absolute path to the
repository beside this one: it works on one station and silently breaks on the other.

## Step 0.5 — reconnaissance before you touch anything

Measure what you are walking into. Three commands, and they settle things you would otherwise wonder about halfway through the merge, when undoing is already expensive.

```bash
BASE=$(git merge-base HEAD origin/<gałąź>)
# powierzchnia konfliktu — pliki ruszone po OBU stronach
comm -12 <(git diff --name-only $BASE origin/<gałąź> | sort) \
         <(git diff --name-only $BASE HEAD | sort)
# kolizje identyfikatorów — znane PRZED scaleniem, nie w jego środku
tools/py tools/sync-git/task_ids.py collisions --against origin/<gałąź>   # zadania
tools/py tools/sync-git/counters.py collisions --against origin/<gałąź>   # decyzje, sprawdzenia lintera
```

What to do with it:

- **The intersection is empty or only in generated files** → the merge is safe, go on.
- **The intersection includes files you rebuilt in this series of commits** → list them in the report. This is the only moment at which the question "maybe better not merge now" makes sense, and this list answers it, not deliberation.
- **Uncommitted changes lie in the main working directory** → count their intersection with the files changed on origin since the merge-base: `comm -12 <(git diff --name-only $BASE origin/<gałąź> | sort) <(git diff --name-only HEAD | sort)`. A file waiting for the operator's consent in the intersection — ask before the work, not in step 8. An intersection made up only of generated files and event logs has ways forward in step 8.
- **Identifier collisions** → you know of them at once, not from the linter at the end of the exchange. ⚠️ **`--against` is mandatory here.** Without it the command walks the working directory, in which the other side is not present yet, and reports zero with two collisions coming — checked on 08.09.2026, when it answered exactly that just before two task numbers clashed.

⚠️ **There are at most as many expected conflicts as files in the intersection**, usually fewer: the merge puts the two sides together once, file by file, not each of our commits separately, and conflicts only where the same area of one file diverged.

### Who else works in this directory

The station usually has a dozen or more open sessions (10.09.2026: 15 `claude` processes,
12.09: 19), most of them idle. Whether the sync gets in somebody's way is decided by
**activity**, not by the number. Three signals:

1. the session state — `list_sessions` from the app's tools, field `isRunning` (when that tool
   is in the session); a session `local_<uuid>` is the transcript `<uuid>.jsonl`;
2. transcripts changed in the last hour **from all directories**, not only this
   repo, because sessions in other repositories that were given tasks append reports to task files:
   `find ~/.claude/projects -name '*.jsonl' -mmin -60` (skip your own);
3. repo files changed in the last hour:
   `find . -path ./.git -prune -o -type f -mmin -60 -print`.

The author of an uncommitted change is found by `grep -rl "<fraza z diffu>" ~/.claude/projects --include='*.jsonl'`. **A change of a session that is still working does not go into this sync's commit** — also in the "fresh chat" variant (step 1). It stays for the next sync; list it in the report. The merge does not touch it, because it happens in a separate worktree (step 4).

## Step 1 — set the scope

Settled by **one question: have you already touched any repo file in THIS conversation?**

| State of the chat | Scope |
|---|---|
| fresh chat, `/sa-sync-git` is the first command | **the whole working directory** — everything `git status` shows |
| the chat has work behind it | **only the paths created or changed by this session** |

Take the list of paths for the second variant **from this conversation's own tool history**,
not from `git status`. `git status` does not tell your work from other people's, and that is exactly the
difference that matters here.

The argument narrows either variant. List the excluded paths in the report — a silently skipped
file looks to the operator exactly like a file that was never there.

### Why a fresh chat pulls in other people's work

The rule for several sessions in one directory — in the company part of the rules (`company/RULES.md`), if
you have it — forbids committing files outside your own scope. **The "fresh chat" variant suspends that rule deliberately**, and this is not
an oversight: a chat opened only to do a sync has no scope of its own — its
scope is order in the repo. If it kept to that rule, it would have nothing to commit
and the command would be empty.

The price is real: you may publish somebody's work in progress. That is why three things hold
despite the suspension:

- **A change of a session that is still working stays for the next sync** (step 0.5, "Who else
  works in this directory") — even when `git status` shows it.

- **`git add -A` and `git commit -a` remain forbidden, always.** You list the paths explicitly,
  also when you list all of them. The difference is not cosmetic — the explicit list is
  what you see before the commit and what goes into the report.
- **A file that looks half-edited does not go into a commit silently** — it is an item
  for the operator's decision (step 5). Signs: conflict markers in the content, a zero-length file,
  front matter without `name`/`title`, an `_index.md` or `catalog.md` without the section the generator
  would add.

## Step 2 — split into commits

One commit per scope. **The scope of paths comes from the tool of the canonical scope tables** —
`tools/py tools/commit-scope/commit_scope.py <ścieżki>`,
from the table of entities and system scopes in your rules and from the table of scopes shared with the template,
[`tools/commit-scopes.md`](../../tools/commit-scopes.md) — read them from there, do not rebuild them from folder
names. An entity's scope is literally the name of its directory (`FOUNDATION.md` → *Commit Convention*);
outside entities the system scopes apply (`tools`, `skills`, `tasks`, `registry`, `repo` and those
your rules add).

Rules of the split:

- **A new entity without a row in the table** — add the row in the same commit. So says
  `FOUNDATION.md` → *Commit Convention*, and the sync is the last moment at which it can be done before publication.
- **A task has the scope of its entity**, not `tasks`. The scope `tasks` is for the generated
  task index (`registry/task-index.md`).
- **The commit message names the effect, not the files.** "six LinkedIn DMs sent", not
  "status.md update". This is not aesthetics: `git log --oneline -- <ścieżka>` is an
  independent trace of state, reconciled with `status.md` (`FOUNDATION.md` → *Status Protocol*),
  and it works only with such descriptions.
- **Do not guess the effect.** If the diff alone does not show what was shipped, sent or
  settled — it is an item for the operator's decision, not an invitation to make up a sentence.

## Step 3 — commit

```bash
git add <jawnie wyliczone ścieżki tego scope'u>
git commit -m "<prefiks>(<SCOPE>): <co zostało dowiezione>" -- <te same ścieżki>
```

You give the paths in the commit itself too: without them git takes everything anybody has staged in the shared index, and the pre-commit hook refuses such a commit from an agent session (`tools/hooks/commit-paths.sh`).

**Read the stderr of every commit.** The hook `tools/hooks/pre-commit` regenerates the task registry and adds the generated files to the commit by itself:

- **The task registry** — the hook recalculates the index `registry/task-index.md` and the `AUTO` sections in `status.md` from the content of the commit, not from the working directory, and adds that recalculation to the commit. It recalculates the working directory separately, together with other sessions' work in progress. A registry index or an entity board that stays dirty after the commit therefore differs from the commit only by other people's work in progress — their untracked or unstaged tasks. **Do not commit them**: they will go into the commit of the session that work belongs to. A commit of such a file alone goes through empty — the tree as in HEAD — and the hook warns that this commit carries nothing; then undo it with `git reset --soft HEAD~1`. A board to which you added a row of your own you commit normally — the hook will recalculate its `AUTO` section from the content of the commit.

Do not commit the `*/skills/*` symlinks — they are gitignored by definition.
