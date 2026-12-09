---
description: "Full text of step 5 of the sa-sync-git skill (5a–5e: order, lists and tables, identifier collisions, what chronology does not settle, what to show) and of step 5.5; read before settling conflicts."
updated: 2026-11-23
review: when the procedure of the sa-sync-git skill changes, or a tool these steps refer to
---

# sa-sync-git — steps 5 and 5.5: chronology settles conflicts

Part of the skill [`sa-sync-git`](SKILL.md): the full text of the steps that `SKILL.md` summarises. It binds exactly as `SKILL.md` does; you read it in full before you carry out the step.

## Contents

- Step 5 — conflicts: chronology settles them
- 5a. Order of commits
- 5b. Content conflict in a list or table
- 5c. Identifier collision — tasks, decisions, linter checks
- 5d. What chronology does NOT settle
- 5e. Settled by a rule, but worth showing
- Step 5.5 — hashes of our commits written into files

## Step 5 — conflicts: chronology settles them

The conflicts stand in `$WT` from step 4 — the merge is in progress there, and you run every command of this step there.

**In a merge our side is `HEAD`, stage 2 of the index (`--ours`, `:2:<plik>`), and origin is stage 3 (`--theirs`, `:3:<plik>`)** — the reverse of a rebase, which put origin's side on `HEAD`; when you read a conflict or a record from before the merge trial, check which operation it was about. `resolve.py auto` recognises a merge by itself. You add settled files with `git -C "$WT" add <pliki>`, and when nothing is left, `git -C "$WT" commit --no-edit --cleanup=strip` records the merge commit with the subject from step 4 (`--cleanup=strip` removes the list of conflicts that git appends to the message as a comment). Aborting is `git -C "$WT" merge --abort`: the worktree goes back to the old HEAD, and the main working directory is untouched anyway.

**A task file added on both sides (add/add) is usually a reservation copy — merge it onto the content of the copy before you settle anything.** Reserving a number (`tools/task-reserve/`) pushes the file in a separate commit, and the branch gets a commit with the same patch; when the file was changed before the synchronisation, the common ancestor of the merge does not know it, so git compares both versions against an empty base and every changed line conflicts. A rebase dropped the copy as a patch already on origin and replayed the edit cleanly; in a merge the true common ancestor is the content of the copy. You recognise it by content: the file has only stages 2 and 3 in the index, without 1, and its content on our side equals the reservation on origin (`git show origin/<gałąź>:<plik>`). `git cherry` alone does not settle it — a commit that also carried event log entries from a hook gives a plus despite being a copy. This is one task: merge onto the content of the copy or remove the duplicate, do not renumber. The mechanical run does this itself (`settle_reservation_copies` in `tools/sync-mechanical/sync.py`); by hand:

```bash
git -C "$WT" ls-files -u -- <plik>                                        # etapy 2 i 3, bez 1
git -C "$WT" cherry "origin/$BR" "$(cat "$TMP/old-head")"                 # „- <sha>” — nasza łatka już na originie
git -C "$WT" log --diff-filter=A --format=%H "origin/$BR..$(cat "$TMP/old-head")" -- <plik>   # ten z minusem to <kopia>
git -C "$WT" show ":2:<plik>" > "$TMP/ours"; git -C "$WT" show "<kopia>:<plik>" > "$TMP/base"; git -C "$WT" show ":3:<plik>" > "$TMP/theirs"
git -C "$WT" merge-file -p -L HEAD -L "kopia rezerwacji" -L "origin/$BR" "$TMP/ours" "$TMP/base" "$TMP/theirs" > "$WT/<plik>"
```

Exit code 0 — the file is merged; what remains is `git -C "$WT" add <plik>`. A number greater than zero — that many conflicts are left, now only in lines changed on both sides: you settle them like any other, by the rules of this step, with `$TMP/base` as the common ancestor. Add/add without a copy marked with a minus is two independent files under one path — you do not apply this recipe.

**The principle is chronology, not ownership.** The fresher goes on top; "ours on top" is
only its usual case — our commits are unpushed, so they *usually* came into being
later. A presumption, not a rule, and it can be false: on 08.09.2026 in the `catalog.md`
of one department the entries from origin carried the date 09-08 and ours 09-07, so
theirs went on top. When the letter and chronology part ways, you follow chronology.

**Freshness is measured by the commit date, not by feel.** When the content alone does not show
which side is newer, ask the history:

```bash
git log -1 --format='%ad %an %s' --date=iso origin/<gałąź> -- <plik>
git log -S'<sporna wartość>' --format='%ad %h %s' --date=iso <ref> -- <plik>
```

This also settles contradictory scalars, which once went to the operator: on 08.09.2026 two
due dates of the same task (`due: 09-30` and `due: 09-11`) differed by five hours of the
same day, and the second won **because its commit is later** — not because
somebody ruled so.

The strategy has **three forms**, depending on what collided.

### 5a. Order of commits

The merge does not touch it: our commits stay in their line, in the order in which they were made, and the merge commit joins it with origin's line (step 4). You do nothing more.

### 5b. Content conflict in a list or table

The `Zamknięte` table in `status.md`, the file lists in `catalog.md`, the rows of
`_index.md` — both sides added a new element in the same place.

**Keep both, the fresher on top.** Never pick a side — both are right, they only
wrote it in parallel. Boards and catalogues in this repo go "newest on top", so the order
comes from the **date of the entry**, not from whose it is. Usually this yields "ours higher";
when it does not, the date wins.

```bash
tools/py tools/sync-git/resolve.py pick <plik> "<kotwica>" union-rows-bydate
```

Exception: **a scalar that by nature has one value** — recognise it by its **shape**,
not by a list of names: the same key on both sides, the value is a date. Besides `Last updated`
you meet `updated:` with an ISO timestamp and `due:` in a task header; a list by
enumeration will always be one case too short. Take the newer value, and when the
value alone does not show it — the commit date (the recipe in the opening of step 5).

**Resolve generated files by regeneration, not by merging.** `registry/task-index.md`,
the sections between `<!-- AUTO:START -->` and `<!-- AUTO:END -->`:

```bash
tools/py tools/sync-git/resolve.py auto <plik>     # hunki w AUTO bierze ze strony originu
tools/py tools/tasks/regen.py --schema tools/tasks/schema.yaml
```

Merging a generated file by hand fixes in place a state that the generator will not confirm anyway —
this is how it was settled at the task number collision of 20.08.2026.

**Our side only repointed links after archiving tasks, and origin rebuilt the file** (e.g. `tasks/X.md` → `tasks/_archive/X.md` in `outputs/` files): take the file from origin and reapply only the repointings from the diff of our commit. When our side also changed content, this is not that case — it is a substantive contradiction from step 5d.

### 5c. Identifier collision — tasks, decisions, linter checks

Two stations computed the next free number on their own trees and gave the same number to different things. This concerns every counter that both stations keep separately — not only tasks. A task collision is also detected by the linter (check #14, `task-id`) and the generator (`check_id_uniqueness`); a collision of the other counters — by a duplicate number in the register (`counters.py verify`).

| Counter | Number | Tool | Who gives way |
|---|---|---|---|
| tasks | `REPO-N` in the `id:` field — or `<prefiks encji>-NNNN`, which gets a new draw in the same prefix, not the next number | `task_ids.py` | three criteria below |
| decisions and rules of the decision register | `DN`, `RN` in a register row — or `<prefiks encji>-DNNNN`, which gets a new draw in the same prefix, not the next number | `counters.py` | always ours — the number from origin stays |
| linter checks | `N` in the table of the linter README, `#N` in text | `counters.py` | always ours — the number from origin stays |

The registers and reference forms of the `counters.py` counters are in [`tools/sync-git/config.yaml`](../../tools/sync-git/config.yaml), not in the skill.

**A reservation copy moved on one side is not a collision.** A task reserved by number, then closed and moved to the archive on one side before the synchronisation, stands after the merge under two paths with one number (11.10.2026). `task_ids.py collisions --against` lists it as „jedno zadanie, nie kolizja” (one task, not a collision), and `plan` after the merge says to remove the copy instead of giving a new number — `rewrite --apply` removes it itself (`git rm`) when the copy is as the reservation laid it down; a changed one you carry into the task file yourself and remove the copy. The mechanical run does the same in the merge commit ([README](../../tools/sync-mechanical/README.md), „Kopia rezerwacji przeniesiona po jednej stronie” (a reservation copy moved on one side)).

**This is an action, not a decision — you settle it yourself, to the end.** Numbers, references,
order: none of it goes to a person. The tool does it, plus your reading where
the content is ambiguous.

**Decisions and linter checks — the number from origin stays.** Our numbers given without knowledge of origin give way: from the first collided one upward they get the next free numbers after the highest taken, in the same order. Numbers given after seeing origin's maximum stay in place, even when they lie further in the tail (for example: D3–D5 collided, and D7 and higher were given after seeing D6 — three numbers were renumbered, not the whole tail D3–D9). A tail given entirely without knowledge of origin you renumber entirely: the decision register and the table of checks are read in order, and a number torn out of the order breaks it. The criterion "fewer references" does not apply here — the number from origin is published and the other station already works on it. 29.09.2026: 27 of our decisions shifted by five numbers (74 rows in 30 files), checks `rules-size` 25 → 26 and `dead-code-path` 26 → 27. A drawn decision (`<prefiks encji>-DNNNN`) has no order: only the collided identifier gives way, by a new draw in the same prefix, the same in `plan` and `rewrite --apply`.

**Which side each occurrence belongs to is settled by `git blame` on the merged tree**, and `counters.py` does this itself: a line from our commit carries our number, because our commits were made without knowledge of origin's numbers; a line outside the range `origin..HEAD` — someone else's or shared. Two cases the tool hands to you instead of guessing:

- **mixed line** — a line from the range `origin..HEAD` that is not in our tree from before the merge, because it was made while resolving a conflict (blame assigns it to the merge commit); it may carry numbers of both sides at once (29.09: a line of the linter specification with "#25" of the other station and two of ours). The plan lists every occurrence with a snippet and a hint in which tree the fragment around the number stands. Read it and rewrite ours yourself — this is reading, not a question to the operator;
- **uncertain occurrence** — a line changed in the working directory and uncommitted, which blame will not assign. That is why `counters.py` goes **first**, on a clean tree right after the merge commit, before `task_ids.py`.

Session event logs (`events/**.jsonl`) are not rewritten by `counters.py`: a log is append-only and an entry is not corrected (the operator's decision of 07.10), so `events/*` stands in the `exclude` of its configuration, and the plan lists such logs among the skipped, with the number of references — for the report (step 9, point 4).

**Tasks — who gives way** — three criteria, in order:

1. **whether the number has left this station** — a number standing on `origin` is published and may
   have been cited from outside this repository (other tasks, outgoing messages, sessions
   in other repos returning with a report under that number — `FOUNDATION.md` → *Task Registry*).
   No grep will fix that, so the other one gives way. A number that went out in a message or in a brief before it stood on origin is not published — citing it before the reservation is pushed breaks the reservation rule; you renumber it like any other, and the report (step 9) gives `stary → nowy`, so that the operator sends a correction;
2. **fewer references to rewrite** — when both sides are published or neither is;
3. **the newer `created:` gives way** — chronology as the last resort.

Precedents: the task number collisions of 20.08 and 22.08.2026 (one number and two) were settled by the first criterion.

```bash
tools/py tools/sync-git/counters.py plan    --upstream "origin/$BR" --old "$(cat "$TMP/old-head")"
tools/py tools/sync-git/counters.py rewrite --upstream "origin/$BR" --old "$(cat "$TMP/old-head")" --apply
# ⟵ tutaj przepisz sam wystąpienia nasze w wierszach mieszanych (lista w planie) i przeczytaj zdania o samej kolizji (akapit pod blokiem)
tools/py tools/sync-git/task_ids.py plan                 # kto, na co i dlaczego
tools/py tools/sync-git/task_ids.py rewrite --apply      # `id:` + odwołania linkowe
# ⟵ tutaj przeczytaj i przepisz odwołania, których narzędzie nie dowiodło
tools/py tools/tasks/regen.py --schema tools/tasks/schema.yaml
tools/py tools/decisions/decisions.py view --all         # widoki rejestrów decyzji: przenumerowany plik wraca pod nowym numerem
tools/py tools/sync-git/counters.py verify               # kontrola końcowa: numery w rejestrach
tools/py tools/sync-git/task_ids.py verify               # kontrola końcowa: zadania i odwołania
```

Run this after the merge commit and the integrity check (step 4) — new numbers are counted from the highest taken on the **merged** tree. The renumbering commits are made in `$WT` on top of the result, one per scope, like every fix after the merge; our commits from before the merge and the merge commit itself stay untouched.

**Sentences about the collision itself.** `counters.py rewrite --apply` rewrites the number in every occurrence, also in a sentence that talks about the collision — in a plan, in a note about the synchronisation, in a description of the renumbering — and the plan does not mark it as mixed, because it is an ordinary line from our commit (a sentence of a plan that describes the collision itself). After the rewrite, read such documents and restore in the sentences about the collision the numbers from before the rewrite; the fix goes in a separate commit with the file's scope. Register rows and references that the tool rewrote correctly stay.

⚠️ **References to a collided number are ambiguous by definition**, and a `sed` on the number
will rewrite other people's too. The same number is then carried by two tasks. On 08.09.2026 both sat
in **the same entity**, and references to the collided numbers from one data file pointed at
tasks of another department — a global replacement would have broken them without a word. Therefore:

- **the path proves, the entity does not.** `[REPO-N](ścieżka)` is settled by the tool. A bare number
  in prose you read and settle yourself by its content. The heuristic "the same entity directory"
  was tested on this data and **gets it wrong**;
- **do not classify from a truncated printout.** On the same day a `grep` cut to 190 characters
  hid one of those references in the middle of a long line, and it stayed unrewritten —
  it then pointed at someone else's task. `task_ids.py` prints a snippet **centred on the
  match** for exactly that reason;
- **you do not touch references in `AUTO` sections and in `_index.md`** — regen will rewrite them, and the decision register view — `decisions.py view --all` (renumbering changes the `id` in the decision file and does not touch the view's rows; the old row leads to the same file, so the view recomputes without refusal).

### 5d. What chronology does NOT settle

What remains is only where **two sides claim different things about the same thing** and
a later date does not make that claim truer:

- **deletion versus edit** — one side deleted a file, the other changed it. "Higher"
  means nothing here.
- **binary file** — there is nothing to merge.
- **substantive contradiction** — two different findings about the same thing: an amount, a scope, a verdict,
  whose side the ball is on. Chronology says what was written later, not what is settled.
- **conflict in `openspec/specs/`** — a spec is a contract, not a board; adding the sides together
  can produce a requirement nobody adopted.

**A substantive contradiction is settled by reasoning, and the date is only a hint.**
The newer version usually prevails, but check whether the newer change knowingly replaces the older one —
knows it, refers to it, follows a later decision — or whether the older one was made independently,
for example by a person with more knowledge of the subject or from a decision the other side did not know,
and should hold. You are certain — you settle it and show it through 5e, with the cost of
reversal. You are not — it is a question of step 6. With the non-blocking dispute switched on
(`nonblocking_dispute` in `tools/sync-episode/config.yaml`)
the text or table of a Markdown file then stays as both versions in a „do uzgodnienia” (to be settled) block
(format: the rules core → *The Exchange of Changes*; in the run `episode.py resolve --mode
keep-both-marked`), and a structured field — as the version that reasoning finds
more probable, with the other in the question; code, tools, rules, settings, skills and roles
stay a question before the push.

Contradictory scalars with a date (`due`, `Last updated`, `closed`) **are no longer here** — they are settled
by the commit date according to the recipe in the opening of step 5.

### 5e. Settled by a rule, but worth showing

A third bucket, between "you do it yourself" and "you ask". A rule settled it, so **you do not
stop** — but the settlement concerned somebody's decision, so it goes into the report
separately, with the **cost of reversal**: what exactly to change to make it come out the other way.

These go here: a scalar settled by the commit date when both values come from **deliberate
and different decisions** (08.09.2026: the `due` of one task — two decisions of two people
on the same day, the one later by five hours won, the cost of reversal is one line),
and the renumbering of an identifier that was cited outside the register.

This is the difference between the **fast** path and the **silent** one. The fast one does not ask; the silent one does not tell.

## Step 5.5 — hashes of our commits written into files

In a merge the hashes of our commits do not change, so references to them in files stay true, and this step is no longer part of the procedure. The tool that rewrote them after a rebase (`commit_refs.py`) was retired on 21.10, and the outstanding references from before merging were fixed once (decision of 21.10.2026).
