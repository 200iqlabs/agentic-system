---
description: "Full text of steps 6–9 of the sa-sync-git skill (questions to the operator, lint, carrying the result to the main working directory and push, report); read before each of these steps."
updated: 2026-11-22
review: when the procedure of the sa-sync-git skill changes, or a tool these steps refer to
---

# sa-sync-git — steps 6–9: questions to the operator, lint, result and push, report

Part of the skill [`sa-sync-git`](SKILL.md): the full text of the steps that `SKILL.md` summarises. It binds exactly as `SKILL.md` does; you read it in full before you carry out the step.

## Contents

- Step 6 — questions to the operator
- Step 7 — lint
- Step 8 — result to the main working directory and push
- The branch moved meanwhile — merge the new commits
- What `land` clears out of the way itself
- Every other halt is a stop
- A successful push by the manual path stays in the log
- Step 9 — report

## Step 6 — questions to the operator

Collect **all** disputed items and ask them **at once, in one batch**, before you move on.
Do not interleave questions with work — the operator is to make the decisions once, not be woken four times.

The closed list of what is a question:

1. a substantive contradiction or another case from 5d — a contradiction in the text or table
   of a Markdown file with the non-blocking dispute switched on does not hold up the push: it stays in a
   „do uzgodnienia” (to be settled) block (5d), and you ask the question after the push, to the person and to the author of the other version,
2. a file that looks half-edited (step 1),
3. a commit whose effect cannot be named from the diff (step 2),
4. a linter ERROR in our scope that cannot be removed mechanically (step 7),
5. a divergence that requires `--force` on push (step 8),
6. an inverted task window (`start` later than `due`) or another structural break of the
   registry,
7. an integrity check test that fails — the old HEAD or origin outside the result, a first parent of the merge commit other than the old HEAD — or content changed without a decision (step 4), a halt in step 8 not covered by its three ways forward (merging the branch's new commits, regenerating generated files, the tail of the event log).

**What a question is NOT** — these are actions, carry them out: renumbering a task (also one whose number has already gone out), renumbering a decision, a rule of the decision register and a linter check (the number from origin stays), rewriting references to a renumbered number — also in a mixed line, which you read and settle yourself — the order of entries in a board or catalogue, choosing the newer value of a scalar. Each of them has a rule in step 5; if the rule gives an answer, the answer is taken. A thing settled by a rule but worth showing goes to the report through 5e — not to a question.

What the doctrine of step 5 covers and the list does not name, you settle yourself. A question about something the doctrine above covers is an error — it slows the operator down exactly where the command was meant to relieve them. A case covered neither by the doctrine nor by the list you add to the batch of questions.

## Step 7 — lint

The linter — after a merge, in `$WT`:

```bash
tools/py tools/context-lint/lint.py --config tools/context-lint/config.yaml
```

`--config` is mandatory — without it the linter takes the core's default configuration and the result
stops meaning anything (`.claude/commands/lint.md` explains why).

After a merge the linter and the register verifier run in `$WT` — that holds exactly what will go to origin; in the main working directory the result would mix with other people's work in progress. Without a merge — in the main working directory.

- **ERROR in our scope** — fix it before the push. A merge can knock `catalog.md` or the `ID → ścieżka` table out of line, and this is exactly the moment it shows.
- **ERROR outside the scope** — report it, do not fix it. `FOUNDATION.md`
  → *The scope of a correction is the scope the user named* applies.
- **WARN** — does not block the push. In the report list only **new** WARNs, that is lines that are not in the baseline list; repeating a list that stood there before drowns in noise.

**The baseline comes from the tag of step 0.1** — the main working directory still stands on the old HEAD, but
with other people's work in progress, so it will not give a clean comparison. A throwaway worktree costs seconds
and gives a comparison instead of a guess:

```bash
# gdy kroku 4 nie było: TMP=$(mktemp -d "$HOME/sgw.XXXXXX"); echo "<nazwa tagu z kroku 0.1>" > "$TMP/tag"
git worktree add --detach "$TMP/lb" "$(cat "$TMP/tag")"
(cd "$TMP/lb" && tools/py tools/context-lint/lint.py --config tools/context-lint/config.yaml) | grep -E '^(ERROR|WARN)' | sort > /tmp/lint-przed.txt
(cd "$TMP/lb" && tools/py tools/sync-git/task_ids.py verify)   # baseline weryfikatora — niżej
(cd "$TMP/lb" && tools/py tools/sync-git/counters.py verify)   # baseline liczników
git worktree remove --force "$TMP/lb"
```

**Compare lists, not numbers.** Save the result after the synchronisation, from `$WT` or from the main working directory, the same way to `/tmp/lint-po.txt` and set them side by side line by line: `comm -13 /tmp/lint-przed.txt /tmp/lint-po.txt` gives the new lines, which go to the report, and `comm -23` the vanished lines, which also go to the report, with their cause. In the main working directory there will also be lines about files of other people's work in progress; they are not ours, so sift them out by `git status`. A difference of the summaries alone lies both ways. On 15.09.2026 a baseline with false dead links gave "6 ERROR before, 0 after", although origin had not touched those files. A false line in the baseline also masks a real one of the same shape. Line endings need not be aligned: the linter measures a file's size the way git stores it, so a working tree with CRLF and a main working directory with mixed endings give the same lists (checked 08.10.2026).

**The registers are checked separately** — the linter does not see whether references resolve to tasks, or whether a decision or linter check number stands in the register twice, and after a renumbering these are exactly the things that may have broken:

```bash
tools/py tools/sync-git/task_ids.py verify
tools/py tools/sync-git/counters.py verify
```

**Compare a red result with the baseline before you treat it as a block.** Only a duplicate
or a dangling reference that was not there before the sync blocks — this run broke it,
most often by renumbering. What was found already there goes to the report and is not fixed in this run:
on 10.09 and 12.09.2026 all of the verifier's red turned out to be pre-existing.

**An intersection from step 0.5 that covers the files of one tool with tests** (`tools/<narzędzie>/` or `test_*.py`): run its tests in `$WT` before the push — the linter does not replace them (on 10.10, with no text conflict, 6 of 33 tests of the post-commit hook failed). Overlaps of documents, data and generated files only, and tools without tests, are not concerned.

## Step 8 — result to the main working directory and push

A branch without an upstream (`@{upstream}` does not exist) is not pushed — the skill does not create branches, and the report says "branch without an upstream — not pushed". Without a merge, plain `git push origin <gałąź>` is what remains. After a merge the result lies in `$WT`, and one command carries it to the main working directory and to origin:

```bash
tools/py tools/sync-mechanical/sync.py land --worktree "$WT" --scratch "$TMP"
```

**You do not assemble this sequence by hand.** `land` checks that the worktree is clean and that the result contains the branch and origin, fast-forwards the branch, removes the worktree only once the branch has the result, pushes and records the run in the event log; each step goes only after the previous one succeeded. Shell commands written one under another do not give this: `test` or `|| echo "STOP"` prints and goes on. Until 31.10 the skill had such a sequence here, and a trial on test repositories showed that it lost another session's commit, the only copy of the resolved conflicts and someone else's edit of the log. On 30.10 the same kind of error in a manual sequence unstaged five files of three chats.

The main working directory is changed only by `git merge --ff-only --no-autostash`. A fast-forward goes only forward, so a commit that arrived meanwhile cannot disappear; a locally changed file that the result does not touch stays byte for byte, together with its staging; a file in the way stops the whole thing before anything changes. The post-merge hook fires, which repoints the skill links.

| `land` result and sentence | What you do |
|---|---|
| `ok` | Report (step 9). `uwaga:` lines above the sentence go to the report — the log's staging removed, a recount that failed. |
| `konflikt`: „gałąź <gałąź> ma commity, których wynik nie ma” (the branch has commits the result does not have) | The section below, then `land` once more. |
| `konflikt`: „origin ma commity, których wynik nie ma” (origin has commits the result does not have) | Merge `origin/<gałąź>` into `$WT` and go through step 4 from the integrity check, and step 7, then `land` once more. The third time in a row — a question to the operator. |
| `konflikt`: the worktree has „niezacommitowane zmiany albo trwające scalenie” (uncommitted changes or a merge in progress) | Finish that in `$WT` — regen, renumbering, fixes must be committed — and `land` once more. |
| `konflikt`: „`git merge --ff-only` odmówił” (… refused) | Someone else's work lies in the way; the sentence points to `handoff.md` with three versions of each file. This is a stop (section below). |
| `pominiety` | A git operation or another run in progress: wait and retry. |
| `blad`: „Wynik jest w gałęzi”, „push się nie powiódł” (the result is in the branch, the push failed) | Nothing was lost: `sync.py run --operator` will merge origin and push. A second rejection, because origin moves every minute — retry `sync.py run --operator` twice more before you ask the operator; a second rejection for another cause (permission refused, hook, force) — a question to the operator at once. |
| `blad`: another sentence | To the report; the worktree stays. |

### The branch moved meanwhile — merge the new commits

With several active sessions this is an ordinary case: on 30.09.2026, with four tracks in progress, the branch got three commits between preparing the result and carrying it to the main working directory. You merge the new tip of the branch into the result in `$WT` (rule `sync-galaz-ruszona-przepnij-nowe-commity`):

```bash
NEW=$(git rev-parse "refs/heads/$BR")
git merge-base --is-ancestor "$OLD" "$NEW" || { echo "STOP: gałąź nie jest potomkiem OLD — ktoś przepisał historię"; exit 1; }
git -C "$WT" merge --no-edit -m "chore(repo): scalenie commitów, które doszły w trakcie synchronizacji — numery bez zmian" "$NEW" || { echo "STOP: konflikt przy scalaniu nowych commitów"; exit 1; }
echo "$NEW" > "$TMP/old-head-2"                          # od teraz punkt odniesienia kroku 8 to ten
```

Then you check the added commits like the rest, in `$WT`: `task_ids.py collisions --against "origin/$BR"` and `counters.py collisions` (a new commit may have given a number taken on origin — then step 5c), regenerating the registry and committing the result with the scope `tasks` if anything changed (the driver from step 4 leaves the registry index in the version of the result from before this merge), both verifiers and the linter. The branch moves again — you merge once more, and from then on you read `OLD` from `$TMP/old-head-2`; the third time, stop.

After the last such merge repeat the integrity check of step 4 on the new point, always at the end: `$NEW` and `origin/$BR` are ancestors of the result (`git -C "$WT" merge-base --is-ancestor`), and the tree differs from `merge-tree --write-tree "$NEW" "origin/$BR"` only by resolved and generated files; you do not repeat the first-parent test — after such a merge the first parent is the result of the previous one.

New commits of other sessions enter the result with the same commit hashes, so the sessions that made them can go on citing them.

### What `land` clears out of the way itself

Two kinds of files carry nobody's work, so they do not stop the fast-forward (the script clears them together or not at all; when any other file lies beside them, it touches none):

- **A generated file** from the `generated` key in [`config.yaml`](../../tools/sync-mechanical/config.yaml) whose change lies entirely in generated content: restored to `HEAD`, recreated after the fast-forward by the generator from the working directory (rule `sync-odmowa-resetu-na-plikach-generowanych`).
- **A session event log** from the `append_only` key whose change is only lines appended at the end of the version from `HEAD`: the tail is kept and, after the fast-forward, appended to the new version (rule `sync-odmowa-resetu-na-ogonie-dziennika-zdarzen`). A staged version passes only when it too is a beginning of the same appending; the staging then disappears, the content stays, and `land` says so with an `uwaga:` line. The tail is not rewritten: a log is appended to, not rewritten.

### Every other halt is a stop

A refusal because of a hand-written file, a generated file with a change outside the generated content, an event log with a change other than the tail, an untracked file on a path that origin adds, a branch that is not a descendant of the recorded point, merging the branch's new commits with a conflict outside generated files, a third move of the branch — **force nothing**. The worktree with the result stays; describe the state in the report and propose finishing in a new chat — without `reset --hard`, `reset --keep`, a rescue stash, and without pushing the result from the worktree bypassing the branch.

**`--force` and `--force-with-lease` are forbidden.** A merge adds our commits and the merge commit to origin's history and changes nothing in it, so the push must be a fast-forward. A need to force means something other happened than you assume — an item for the operator, not a flag to add.

### A successful push by the manual path stays in the log

`sync.py run` and `sync.py land` record the run in the event log themselves; a plain `git push origin <gałąź>` without a merge you record with the same type:

```bash
BEFORE=$(git rev-parse --short=12 "<origin/gałąź sprzed pusha>"); AFTER=$(git rev-parse --short=12 HEAD)   # skróty liczy git, w tym samym wywołaniu co append.py
tools/py tools/events/append.py <<EOF
typ: przebieg_synchronizacji
encja: .
system: git/origin
wynik: ok
przed: $BEFORE
po: $AFTER
co: "Synchronizacja ręczna skillem sa-sync-git: wypchnięto <ile naszych> naszych commitów, origin nie miał nic nowego."
EOF
```

Without a push (`bez-pusha`, stop) there is no entry: the rest is in the report.

## Step 9 — report

Briefly, in the person's language, in this order:

1. **Scope** — which variant (fresh chat / the session's work), what the argument excluded.
2. **Commits** — a list of `scope: opis`.
3. **Merge** — how many of ours with how many from origin, the number of the merge commit, the name of the restore-point tag.
4. **Conflicts** — a table `plik | co się zderzyło | jak rozstrzygnięte` (file | what collided | how settled). List renumberings of tasks, decisions and linter checks separately, `stary → nowy`, together with the criterion that decided and the number of occurrences rewritten; mixed lines — how many and how you settled them. **A renumbering creates a duty to notify**: the other station works on those numbers and will not find out by itself. Add to the report a note ready to copy — what was renumbered, what was left untouched and what the next free number is in each counter. Give the references to counter numbers skipped in session event logs with the count per log: they stay at the old numbers, because a log is appended to, not rewritten. Things from 5e — settled by a rule but concerning somebody's decision — list separately, each with the **cost of reversal**.
5. **Lint** — `N ERROR, M WARN`, new ones only.
6. **Push** — done or not, and why.
7. **For the operator's hand** — what was left open.
