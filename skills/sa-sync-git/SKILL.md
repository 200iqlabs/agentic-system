---
name: sa-sync-git
description: "Syncs the repo with origin: commits per scope, merge, conflicts by chronology, renumbering of collisions, linter, push; asks only on content disputes. Triggers: '/sa-sync-git', 'merge with origin', 'bring branch into main'. NOT session close."
metadata:
  contract: "1"
  area: repository-sync
  gates: "write-to-our-repository commit-sesji-agenta-ze-sciezkami-i-wlasnym-opisem renumeracja-przy-synchronizacji sporne-pozycje-przed-pushem"
license: PolyForm-Noncommercial-1.0.0
---

# /sa-sync-git — the full exchange with origin

## Contents

- How to read this skill
- Invocation · Read first
- Step 0 — the mechanical run · Another branch into the main branch · Step 0.1 — the restore point · Step 0.5 — reconnaissance before you touch anything · Step 1 — set the scope · Step 2 — split into commits · Step 3 — commit
- Step 4 — merge in a separate worktree
- Step 5 — conflicts: chronology settles them (5a–5e) · Step 5.5 — hashes of our commits written into files
- Step 6 — questions to the operator · Step 7 — lint · Step 8 — result to the main working directory and push · Step 9 — report
- Hard limits · Output contract · Gates · Edge cases · After the run

## How to read this skill

This file carries the run and the gates. The full text of each step lies in the file beside it that the step below names: **before you carry out a step, read its part of that file in full** — the summary here does not replace it, and the rules, tables and exceptions stand only there. A run that ends at step 0 with the result `ok` reads only [`steps-0-3.md`](steps-0-3.md) → *Step 0*. The rule files and sections the skill refers to by name: [`references.md`](references.md).

## Invocation

```
/sa-sync-git                          → pełny obieg, zakres wykryty automatycznie
/sa-sync-git nie ruszaj departments/<DEPARTMENT>/tools/<tool>  → to samo, z wyłączeniem
/sa-sync-git wszystko                 → wymuś zakres „cały katalog roboczy" mimo niepustego czatu
/sa-sync-git bez-pusha                → zatrzymaj się po lincie, nie publikuj
/sa-sync-git wprowadź <gałąź>   → wprowadza na gałąź główną gałąź sesji bez upstreamu albo gałąź nocną (krok 0)
```

The argument is **free text** — a description of what not to touch. Do not parse it
like flags: "leave the department's reports alone", "skip Ania's changes in the EXAMPLE_DEPARTMENT department" and
`nie ruszaj departments/EXAMPLE_DEPARTMENT/data/raporty/` are meant to mean the same. Recognise the two keywords above
(`wszystko`, `bez-pusha`) as well, anywhere in the argument; recognise a request for another branch by its sense, not by a word (e.g. "merge night branch X into main").

By default the command **pushes**. Invoking `/sa-sync-git` is an instruction to publish —
it is the exception to the rule "do not push without an instruction", because here the instruction has been given.

**The person gets to settle only contradictions of substance** — two sides
claiming different things about the same thing. Everything that is the mechanics of the exchange — which entry
stands higher, which task gets a new number, which references have to be rewritten because of it —
you do yourself. These are actions, not decisions, and handing them to the person wastes
the one thing this command exists for. The operator settles disputes of substance
**before** the push, not after (step 6) — except a dispute in the text of a Markdown file, which, when
non-blocking disputes are switched on, waits in a „do uzgodnienia” (to be settled) block while the exchange goes on (5d).

## Read first

First the lessons that bind this run — what the person accepted after earlier runs that went wrong:

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-sync-git
```

Then the synchronisation rules from this skill's rule store, [`rules.yaml`](rules.yaml) beside it — steps 4 and 8 refer to them by name; a script reads them:

```bash
tools/py tools/rules/view.py --home sa-sync-git --state accepted --state proposed
```

## Step 0 — the mechanical run

A script with no model does the typical case: `tools/py tools/sync-mechanical/sync.py run --operator` (with `bez-pusha`: `check`). Its last line — `ok`, `pominiety`, `konflikt` or `blad` — says which step comes next. The table of results: [`steps-0-3.md`](steps-0-3.md) → *Step 0*.

A request to bring another branch into the main branch — a session branch without an upstream, or a night branch — goes to `sync.py bring --branch <gałąź>` started by the main agent; never by the manual path: [`steps-0-3.md`](steps-0-3.md) → *Another branch into the main branch*.

## Step 0.1 — the restore point

The manual path starts with the tag `sync-git-backup-<data>` and a fetch of origin; the tag's name goes into the report. [`steps-0-3.md`](steps-0-3.md) → *Step 0.1*.

## Step 0.5 — reconnaissance before you touch anything

Measure what you are walking into and find out who else works in this directory; you do not touch the changes of sessions that are still working. [`steps-0-3.md`](steps-0-3.md) → *Step 0.5* with the section *Who else works in this directory*.

## Step 1 — set the scope

One question: have you already touched a repository file in this conversation. [`steps-0-3.md`](steps-0-3.md) → *Step 1* with the section *Why a fresh chat pulls in other people's work*.

## Step 2 — split into commits

One commit per scope, the scope from the tool of scope tables. [`steps-0-3.md`](steps-0-3.md) → *Step 2*.

## Step 3 — commit

A commit only with named paths. [`steps-0-3.md`](steps-0-3.md) → *Step 3*.

## Step 4 — merge in a separate worktree

The merge with origin happens in a separate worktree (`$WT`), never in the main working directory and never through stash. [`step-4-merge.md`](step-4-merge.md) → *Step 4* with the section *Integrity check — before you add anything*.

## Step 5 — conflicts: chronology settles them

You settle the mechanics yourself, by the date of the commits; a contradiction of substance by reasoning or by a question. [`step-5-conflicts.md`](step-5-conflicts.md) — with the sections *5a. Order of commits*, *5b. Content conflict in a list or table*, *5c. Identifier collision — tasks, decisions, linter checks*, *5d. What chronology does NOT settle* and *5e. Settled by a rule, but worth showing*.

## Step 5.5 — hashes of our commits written into files

With a merge this step is not part of the exchange. [`step-5-conflicts.md`](step-5-conflicts.md) → *Step 5.5*.

## Step 6 — questions to the operator

All disputed items at once, in one batch, before the lint and the push. [`steps-6-9.md`](steps-6-9.md) → *Step 6*.

## Step 7 — lint

The linter and the verifiers of the number registers in `$WT`, compared with the baseline from the restore tag. [`steps-6-9.md`](steps-6-9.md) → *Step 7*.

## Step 8 — result to the main working directory and push

`sync.py land` carries the result from `$WT` into the main working directory and to origin, always fast-forward. [`steps-6-9.md`](steps-6-9.md) → *Step 8* with the sections *The branch moved meanwhile — merge the new commits*, *What `land` clears out of the way itself*, *Every other halt is a stop*, *A successful push by the manual path stays in the log*.

## Step 9 — report

Short, in the person's language, seven parts in a fixed order. [`steps-6-9.md`](steps-6-9.md) → *Step 9*.

## Hard limits

- **Sends no messages, creates no deliverables, does not switch `status: draft` to `sent`.**
  This is a command about git. Closing the session in substance — extracting what the conversation settled into
  `status.md` and `data/`, reviewing stale data — is done by `/sa-close-session`, and the two
  do not replace each other.
- **Does not touch the repositories beside this one.** A repository that the deployment's rules describe as
  read-only or as having its own publication flow is synchronised its own way.
- **Does not move the submodule pointer** as a side effect. A submodule bump is a separate
  decision, with the scope the scope table gives it (the skills submodule — `skills`).
- **Does not archive 🟢 rows to `status_archive.md`** and does not condense long rows —
  that belongs to `/sa-close-session` and needs the operator's consent.
- **Does not create a branch and does not switch to another.** It works on the one you stand on; only `sync.py bring` brings another branch into the main branch, and it neither touches nor deletes that branch.
- **Does not hide other people's work.** No `git stash`, `checkout`, `restore` or `clean` on the files of other sessions — the merge happens in a separate worktree (step 4), and the main working directory is changed only by the fast-forward of `sync.py land` (step 8). The only restore in the main working directory is done by that script, on generated files, which it recreates at once with the generator, and on the session's event log, whose tail it keeps and appends back — nothing of anybody's work is lost.

## Output contract

The result is a branch synchronised with origin and a report for the operator. The run is finished when every row of the table in [`output-contract.md`](output-contract.md) that applies to its path holds — branch and origin, commits, number registers, linter, restore tag, entry in the event log, report; who checks what is there too. Read it before the report (step 9).

## Gates

Gate rows that hold the acts of this skill.

| Act or rule | Where the run stops | Who rules | Row |
|---|---|---|---|
| commits in our repository — one per scope (step 3), the merge commit, fixes after the merge, regeneration — and the restore tag and the entry in the event log | does not stop: git on our repository is reversible and carries its own trace | nobody, by design | `write-to-our-repository` |
| a commit only with named paths (`git commit … -- <ścieżki>`; `git add -A` and `git commit -a` forbidden) | step 3, at every commit | script — the pre-commit hook `tools/hooks/commit-paths.sh` rejects an agent session's commit without paths | `commit-sesji-agenta-ze-sciezkami-i-wlasnym-opisem` |
| the merge with origin in a separate worktree and carrying the result into the main working directory by `sync.py land` (`git merge --ff-only`) | step 4 — the integrity check after the merge; step 8 — `land` stops on a dirty worktree, on a result without the branch or origin, and the fast-forward itself refuses on a collision | script — the ancestry tests of step 4, `land` and git; the agent reads the result's tree (step 4); an ancestry test that fails, or content changed without a decision — the operator (step 6, item 7) | `write-to-our-repository` |
| push to `origin` — `sync.py run` or `sync.py bring`, `sync.py land` or a plain `git push` (step 8), always fast-forward | after steps 6 and 7 — before the push the run stops only on disputed items (the row below) and on blocks from the linter and the verifiers; `bez-pusha` ends the run after the lint | the operator — by the invocation of `/sa-sync-git` itself, which is an instruction to publish; no separate consent is asked before each push | `write-to-our-repository` |
| disputed items from the closed list of step 6 — a contradiction of substance and the others | step 6 — all at once, in one batch, before the lint and the push | the operator | `sporne-pozycje-przed-pushem` |
| renumbering of colliding numbers of tasks, decisions and linter checks, with the references rewritten — also of a number that has left the station (step 5c) | does not stop: it is an action, not a decision (step 6, "What a question is NOT"); a new duplicate or a dangling reference blocks the push (step 7) | the scripts `counters.py` and `task_ids.py` — plan, rewrite, verification; the agent reads mixed rows and references the tool did not prove; renumbering of a number cited outside the registry goes into the report with the cost of reversing it (5e) | `renumeracja-przy-synchronizacji` |
| rule: no `--force` and no `--force-with-lease` on push, no settling of a conflict by taking one side wholesale (`-X ours`, `-X theirs`, `-s ours`), no `reset --hard` | steps 4 and 8 | the agent; a need to force — the operator (step 6, item 5) | — the row `write-to-our-repository` covers the push of the mechanical run only without forcing |
| rule: other people's work is not hidden — no `git stash`, `checkout`, `restore` or `clean` on the files of other sessions, and a change of a session that is still working does not go into the sync's commit | steps 0.5, 1, 4 and 8 | the agent — the three activity signals of step 0.5 | — the rule `sync-rebase-w-osobnym-worktree` in the rule store of the home `sa-sync-git` (`tools/py tools/rules/view.py --home sa-sync-git`) |
| rule: a branch moved meanwhile, and generated files or the session's event log with a clean tail in the way of the fast-forward, each have one way forward; every other halt is a stop | step 8 | script — `land` checks the generated content and the tail of the log; merging the branch's commits — the agent; a third move of the branch — stop | — the rules `sync-galaz-ruszona-przepnij-nowe-commity`, `sync-odmowa-resetu-na-plikach-generowanych` and `sync-odmowa-resetu-na-ogonie-dziennika-zdarzen` in the same store |

The skill only prepares the renumbering note for the other station, in the report (step 9, point 4); the operator passes it on — that is their act, not the skill's, and it has no row.

## Edge cases

Handled cases (each with the rule or step that settles it) and cases deliberately not handled (each with its reason): [`edge-cases.md`](edge-cases.md) — you read it when the run meets a case no step describes.

A case outside these lists is unsettled: stop and ask.

## After the run

This skill has the lesson bank `lessons/sa-sync-git.yaml` at the repository root — the bank of a foundation skill lies outside its folder. Record a case in it when the operator rejected the result of the synchronisation — ordered a return to the restore tag, or did not accept the split into commits or the settling of a conflict (`rejected`), when they corrected the scope, a commit description, a settlement or a renumbering (`overridden`), when the synchronisation or one of its steps was done bypassing the skill — a manual pull, merge or rebase (`bypassed`), when the run stopped — the integrity check, a refused fast-forward outside the ways forward, a new red from a verifier, a second rejection of the push, `blad` from the mechanical run (`failed`), when a step had to be worked around (`workaround`), or when a better way turned up (`better_way`):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-sync-git --signal <sygnał> \
  --what "<co zlecono, co zrobił skill, co stało się zamiast tego>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the skill `sa-skill-creator` and decided by a person — the agent that ran the skill does not write the change into this file.
