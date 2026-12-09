---
description: "Full text of step 4 of the skill sa-sync-git (merge with origin in a separate worktree and the integrity check); read before this step."
updated: 2026-11-22
review: when the procedure of the skill sa-sync-git or a tool these steps refer to changes
---

# sa-sync-git — step 4: merge in a separate worktree

Part of the skill [`sa-sync-git`](SKILL.md): the full text of the steps that `SKILL.md` summarises. It binds just as `SKILL.md` does; you read it in full before you carry out a step.

## Contents

- Step 4 — merge in a separate worktree
- Integrity check — before you add anything

## Step 4 — merge in a separate worktree

First check **whether there is anything to pull in at all**:

```bash
git log --oneline HEAD..origin/<gałąź>
```

**Empty → skip step 4 entirely.** We are only ahead, the push will be fast-forward, and the worktree and the merge have nothing to do. Go to step 7.

**Not empty, but we have no unpushed commits** (`git log --oneline origin/<gałąź>..HEAD` empty) → there is nothing to merge, and a merge commit would be empty. You do not set up a worktree: `sync.py run --operator` fast-forwards the branch, and on a refusal it hands the matter over as step 8 does; after it the lint (step 7) and the report; there is no push, because nothing of ours is waiting.

Not empty → **the merge happens in a separate worktree, and the main working directory is fast-forwarded to the result in one move in step 8. Never through stash.** The main working directory holds other sessions' work in progress: `git stash` takes it away from under the session that is working on it at that moment, and a directory halfway through a merge — conflict markers, a pending merge commit — confuses every chat resumed in that time. The worktree touches no one else's file, and the fast-forward refuses on a collision and changes nothing. Checked on 12.09.2026, still with rebasing: 173 of our commits rebased onto 13 from origin with a session active in the neighbouring repository, whose reports appended meanwhile survived untouched (the rule `sync-rebase-w-osobnym-worktree` in [`rules.yaml`](rules.yaml)).

**Merge, not rebase — for good**, by the operator's decision of 15.10.2026, which ended the trial of 11.10. Rebasing gave our commits new hashes and new committer dates, and the system writes those hashes into tasks and the event log and counts consents by committer date — after a rebase the references pointed at commits that are not on origin (measured on 11.10: 993 references in 262 files). A merge leaves the numbers and dates of our commits as they are and adds one merge commit, so the references in tasks and the log point at commits that are on origin. Local merges in our commits also stay as they are — rebase flattened them and lost their settlements (08.10.2026: five merges, the content of four files), and that was the second reason for the trial.

```bash
TMP=$(mktemp -d "$HOME/sgw.XXXXXX")          # krótko, poza repo, pod katalogiem domowym — NIE scratchpad sesji i NIE `mktemp -d` bez wzorca (na Windows 48 znaków i więcej)
WT="$TMP/wt"                                 # nazwa celowo krótka — każdy znak to zapas pod limit
L=$(git ls-files -z | tr '\0' '\n' | awk 'length > m { m = length } END { print m }')
W=$(cygpath -w "$WT" 2>/dev/null || echo "$WT")      # na Windows liczy się postać C:\…, nie /tmp/…
if command -v cygpath >/dev/null 2>&1; then      # limit 260 znaków dotyczy tylko Windows
  [ $(( ${#W} + 1 + L )) -lt 260 ] || { echo "STOP: $W + najdłuższa ścieżka repo ($L) >= 260 znaków"; exit 1; }
fi
BR=$(git rev-parse --abbrev-ref HEAD)
OLD=$(git rev-parse HEAD); echo "$OLD" > "$TMP/old-head"   # krok 8 sprawdza nim, czy nikt nie przepisał historii
echo "<nazwa tagu z kroku 0.1>" > "$TMP/tag"      # krok 7 bierze z niego baseline lintera
N=$(git rev-list --count --no-merges "origin/$BR..$OLD"); M=$(git rev-list --count "$OLD..origin/$BR")   # liczby do tematu; nasze bez scaleń

[ "$(git config --bool --get extensions.worktreeConfig)" = true ] || git config extensions.worktreeConfig true
mkdir -p "$TMP/no-hooks"                     # pusty katalog haków — niżej dlaczego
git -c core.hooksPath="$TMP/no-hooks" worktree add --detach "$WT" "$OLD"
git -C "$WT" config --worktree core.hooksPath "$TMP/no-hooks"
printf '%s merge=keepgenerated\n' registry/task-index.md > "$TMP/sync-attributes"
git -C "$WT" config --worktree merge.keepgenerated.driver true   # „zostaw jak jest", regen na końcu
git -C "$WT" config --worktree core.attributesFile "$TMP/sync-attributes"
git -C "$WT" config --worktree rerere.enabled false
git -C "$WT" merge --no-ff --no-edit -m "chore(repo): scalenie z originem — $N naszych i $M cudzych commitów, numery bez zmian" "origin/$BR"
```

- **`--detach`**, because the branch is checked out in the main working directory and git will not give it to a second worktree. A merge on a detached HEAD works the same; only step 8 moves the branch.
- **The subject of the merge commit has one pattern, the one above** — the mechanical run keeps it in the script (`MERGE_SUBJECT` in `tools/sync-mechanical/sync.py`, [description](../../tools/sync-mechanical/README.md)); a change of the pattern goes there and here together. `N` counts our commits without merge commits (`--no-merges`), as the script does: an unpushed merge from an earlier run, e.g. after a rejected push, is not our commit. You merge origin into our line, so the old HEAD stays the first parent. On a conflict git sets the subject aside, and the commit that finishes the merge (step 5) takes it from there.
- **The worktree outside the repo.** Inside the repo directory every `find` and `grep -r` of other sessions would see it — just as checkouts under `.claude/worktrees/` are visible today.
- **The worktree under a short path.** Windows without long paths enabled does not show Python a file whose full path has 260 characters or more. Git checks such a file out without an error, so the merge looks healthy, and the problem shows only in step 7. So it was on 27.09.2026: the session's temporary directory has 130 characters, the longest repo path 197, so 101 files were invisible. The lint in the worktree gave 10 ERRORs of dead links, in the main working directory on the same tree 0, and the identifier verifier crashed on a missing file. `mktemp -d` gives 48 characters on Windows, and with `/wt` 51, which with the longest path of 197 leaves 11 characters of margin. The `STOP` line aborts the command; then choose a shorter directory and start the step again. The test applies only to Windows with long paths disabled: on macOS it is moot, and with `LongPathsEnabled=1` Python opens such paths (12.10: a path of 263 characters, the linter result identical to the baseline), so STOP is false there — you read the value from the registry (`MSYS_NO_PATHCONV=1 reg query "HKLM\SYSTEM\CurrentControlSet\Control\FileSystem" /v LongPathsEnabled`), and with `0x1` you skip the test. The directory `$HOME/sgw.XXXXXX` is about 25 characters on Windows instead of 48.
- **Shell variables do not survive between tool calls.** In later steps read `OLD` from `$TMP/old-head`, and write `TMP`, `WT` and `BR` as literal values.
- **No repository hooks in the worktree** — just as in the mechanical run (`open_worktree` in `tools/sync-mechanical/sync.py`): an empty directory as `core.hooksPath` already at `worktree add`, because the checkout runs a hook, and in the worktree's configuration for every commit in it. The hooks attribute a commit to the calling session (its event log) and recreate the station's files, so in the worktree they put the session's bookkeeping into the synchronisation's commits, raced for `index.lock` (07.10 and 09.10) and left links because of which `git worktree remove` refused (09.10). You recalculate the generated files in it yourself (steps 5b and 5c).
- **The driver and the attributes only in this worktree's configuration** (`config --worktree`). The shared `.git/config` and `.git/info/attributes` stay untouched, and `git worktree remove` cleans up the configuration together with the directory — there is nothing to forget to take off. Without the extension `extensions.worktreeConfig` git refuses `--worktree` loudly; the line before `worktree add` switches it on when needed.

`registry/task-index.md` is rewritten by nearly every commit touching tasks, on both sides, so without the driver it conflicts at every merge — and the resolution would be overwritten by the regen anyway. The driver turns that stop into zero. `rerere` is switched off, as in the mechanical run: a remembered settlement from another merge, replayed silently, is not a decision taken at this conflict, and after a rejected push (step 8) the settlements of the first merge are already in our line, so the same conflict does not come back.

**From now until step 7 inclusive you work in `$WT`** — conflicts, `resolve.py`, `task_ids.py`, regen, commits, lint: with `$WT` as the working directory or through `git -C "$WT"`. The main working directory does not change until step 8.

**A conflict is not settled by taking one side wholesale** — no `-X ours`, `-X theirs` or `-s ours`. Each of them takes one side without reading and loses the other side's content without a trace, and the merge commit then looks in the log the same as a settled one. A conflict is resolved, not skipped.

### Integrity check — before you add anything

Right after the merge commit — straight after a `merge` without a conflict, and with a conflict after settling it in step 5 — before the renumbering (5c) and the regen:

```bash
git -C "$WT" merge-base --is-ancestor "$OLD" HEAD || echo "STOP: nasz stary HEAD poza wynikiem"
git -C "$WT" merge-base --is-ancestor "origin/$BR" HEAD || echo "STOP: origin poza wynikiem"
[ "$(git -C "$WT" rev-parse HEAD^1)" = "$OLD" ] || echo "STOP: pierwszy rodzic commita scalającego to nie nasz stary HEAD"
MT=$(git -C "$WT" merge-tree --write-tree "$OLD" "origin/$BR" | head -1)
git -C "$WT" diff --name-only "$MT" HEAD
```

- **The old HEAD and `origin/<gałąź>` are ancestors of the result, and the first parent of the merge commit is the old HEAD.** That is the whole guarantee that none of our commits was lost and none changed its number: our line enters the result whole, and the merge went into it, not the other way round. A `STOP` line from any of the tests stops the exchange: the main working directory stays untouched, and the matter goes to the operator (step 6, item 7).
- **The result's tree differs from the plain merge (`merge-tree`) only by the files in which you resolved a conflict and by generated files.** Any other file on this list is content changed along the way without your decision — also item 7 of step 6.
