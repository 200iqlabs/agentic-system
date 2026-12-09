---
name: sa-relink
description: "Repairs dead links in order: check with tools/tasks/relink.py, let the script fix what a move explains, decide the rest by size (yourself or a subagent), verify, commit per scope. Use after archiving tasks, on lint check #19 or \"fix broken links\"."
metadata:
  contract: "1"
  area: session-hygiene
  gates: "write-to-our-repository zmiana-skilla"
license: PolyForm-Noncommercial-1.0.0
---

# relink — dead links, repaired in a fixed order

Two roles. The **orchestrating agent** runs the order, makes the decisions, verifies,
commits and improves this file. A **repair subagent** repairs one batch it was handed and
reports — it reads only `Repair procedure` and `Report`; everything else is for the
orchestrator.

Paths below are the template's (`tools/tasks/relink.py`). A repository keeping the
template in a subdirectory says in its own `AGENTS.md` where the tool sits.

## Why this order

**The tool proves, an agent decides.** `relink.py` writes only what the file system
proves — the link is dead as written and the corrected target exists. Which file an author
meant is judgement, and a script that guesses turns a dead link into a wrong live one. So
judgement stays with an agent, and even then the tool carries the decision out and checks
it again (`--retarget`).

**Every link goes to the cheapest hand that can repair it correctly.** The script costs
nothing. A direct decision costs the orchestrator a few reads. A subagent costs a context
of its own — worth it only when the alternative is the orchestrator reading dozens of files
it will never need again.

**Nothing is lost on the way.** No step changes what a link says, or creates, moves or
deletes a file. A link nobody can resolve stays dead and is handed to the user — unless
its target never entered the repository: nobody ever can resolve that one, so its name
stays as plain text with a note saying why (*When the target is gone for good*).

## Read first

1. The lessons that bind this run — what a person accepted after earlier runs went wrong (paths in the template's layout; a repository that keeps the foundation elsewhere says where in its rules):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-relink
```

## Step 1 — Check

```bash
tools/py tools/tasks/relink.py [PATH...]          # text report, writes nothing
tools/py tools/tasks/relink.py [PATH...] --json   # every field: triage and briefs
```

- `REPAIRABLE` — `archived` (the task sits in `_archive/` next to where the link looks),
  `unarchived` (the reverse), `moved` (the file holding the link went one directory down).
  The script repairs these in Step 2.
- `DEAD` — needs a decision. Each carries a lead: `<target> resolves (one ../ more|fewer)`,
  `the only file named …`, `N files named …`, or `no tracked file named …`.
- Not reported, by design: URLs, `/`-absolute site paths, git-ignored targets, sealed
  material (`archive/`, `communication/`, `output/`, `inbox/`), whose links are part of
  the record, and files `.gitattributes` marks `linguist-generated` — build output, whose
  links are checked in the source it is built from.

## Step 2 — Repair what a move explains

```bash
tools/py tools/tasks/relink.py --apply [--own PATH]   # --own: uncommitted work that is yours
```

A `SKIPPED` line is a file with somebody else's uncommitted changes — the tool never edits
those. Leave it and mention it; it will be repairable once they commit. Then Step 5.

## Step 3 — Triage the dead links

Group first, then hand each group out. A group shares a target, a kind of lead, or a
directory — the JSON sorted by `target`, then by `hint`, shows them at once.

| Group | Who | How |
|---|---|---|
| a pattern whose meaning fits one sentence ("every prompt's `_index.md` means its experiment's index, one level up") | you | open 2–3 of the candidates and confirm they are what the link text promises, then one `--retarget OLD NEW` over the group's paths |
| one or two unrelated links | you | the same check, then `--retarget` on that file or one direct edit |
| links in build output nobody has marked yet (a release copy, an export — its README names the build) | you | one line in `.gitattributes`: `<pattern> linguist-generated=true`, with a comment naming the build; from then on its source is what gets checked |
| anything larger | a subagent on a mid-tier model | the brief below, one batch per set of disjoint files |
| no candidate at all, even after the subagent | the user | one list, grouped by the decision it needs — never invent a target, and drop a link only as *When the target is gone for good* says |

"One or two commands" is the limit for doing it yourself. Past it, your context pays for
reading files a subagent could have read instead. The smallest model tier is not relied on
for this: telling "the only file with that name" from "the file the author meant" is the
whole job.

### The brief

- Load this skill with the Skill tool (`sa-relink`) and work from its sections `Repair procedure` and
  `Report`, nothing else of the conversation. Loaded that way, the lessons that bind the run reach the
  subagent through the harness's hook after the call (tested 02.10 in Claude Code); a harness without
  hooks, or a subagent without the Skill tool, gets instead `<absolute path to this file>` to read and,
  pasted into the brief, the output of `tools/py skills/sa-skill-creator/scripts/lesson_bank.py view skills/sa-relink`.
- The repository root, and your batch: the JSON records (`path`, `line`, `target`,
  `hint`) — about 40 links at most, in files no other batch touches.
- Do not commit. Do not touch files outside the batch.

Batches with disjoint files run in parallel.

## Repair procedure (for the subagent)

For each link in the batch:

1. **Read the line and a few around it.** What does the link promise — a task id, a file
   name, a section, a document described in the sentence? The text may already say the
   target was removed on purpose — orders and prompts are often deleted once carried out.
   Then skip the search and go straight to *When the target is gone for good* below.
2. **Find candidates, cheapest first**, and stop at the first that settles it:
   1. the lead from the report — open the candidate, confirm it keeps the promise;
   2. an id in the link text (`<PREFIX>-<number>`):
      `git grep -l -E '^id: <ID>$' -- '*/tasks/*.md'` (archived tasks included);
   3. the target's history — find the commit that removed it, then read that whole commit,
      because a history narrowed to one path shows a bare deletion and hides both a rename
      destination and content that landed in another file of the same commit:
      `git log --format='%h %ad %s' --date=short --diff-filter=DR -- '<repo path of the target>'`,
      then `git show --stat -M <commit>`;
   4. the file name anywhere: `git ls-files '*<name>*'`;
   5. distinctive words from the link text: `git grep -l -F '<words>'`.
3. **Decide.** Exactly one candidate that keeps the promise → repair. Several, or none that
   keeps it → leave the link as it is and report it unresolved, with what you tried. A
   target the history shows deleted, or never shows at all, is decided by *When the target
   is gone for good* below.
   **Confirm identity by the target's own identifier** — the id, run id or date in its
   header — never by a word that merely occurs in it. Records get renumbered, and two
   records can share a short id: an id plus a matching keyword once pointed at a
   different, earlier record than the one the link meant. The converse holds as well: a
   matching id settles it even when the target's title no longer resembles the link text —
   titles drift under a stable id, so a title mismatch alone is no reason to keep looking.
   **Two documents naming different successors have usually split the deleted file's
   roles** — one took its text, the other a summary or a map of it. The link's promise
   picks one; a sentence of the old version (`git show <deleting commit>^:<path>`) found
   with `git grep -F` shows which file holds the text.
4. **Repair the target only** — the part inside `( )`. Prefer the tool, which rewrites only
   dead links and checks the new target exists:
   ```bash
   tools/py tools/tasks/relink.py <file> --retarget '<old target>' '<new target>'
   ```
   The new target is written relative to the linking file, or as a repository path, which
   the tool converts, or as a file's address at a commit, which the tool checks against
   the local history. Edit by hand only what `--retarget` cannot express — the same old
   target meaning two different files inside one file, or a file in another repository.
   **Pass `--own <each file of your batch>` on every run**, and put every decision about
   one file into a single run (`--retarget` repeats). The tool never edits a file with
   uncommitted changes it was not told are yours — and after your first run, your own
   edits are exactly that.
   **Leave generated files alone.** A directory whose README says its files are built from
   somewhere else (a release copy, an export for another repository) is rebuilt over any
   repair, and its links may be meant for the destination. Report such a link unresolved
   with `options: generated — mark it linguist-generated, the source is checked instead`.
5. **Never**: create, move, rename or delete a file, edit sealed material, touch a file
   outside the batch, commit, or guess — and never change link text or prose or remove a
   link, except as the last row of the table below says.
6. **Check your batch** — `tools/py tools/tasks/relink.py <your files>`: every link you
   report as repaired is gone from the output.

### When the target is gone for good

The history shows the target deleted, or never shows it at all. What takes its place
depends on why — read the deleting commit's message, or the decision it cites. A deletion
whose reason nobody recorded is unresolved.

| The target | What takes its place | How |
|---|---|---|
| lives in another repository | the file's page on that repository's code host, on its default branch — a relative path into a sibling checkout breaks wherever that directory is named differently | a direct edit of the target, once you have seen the file on that branch |
| was deleted once carried out (an order, a prompt), and nothing took its content over | its last version: the file's page on the code host at the commit before the deletion — the link text stays true, and the address never dies | `--retarget '<old>' '<address>'`, which checks that the commit holds the file. On GitHub the address is `https://github.com/<owner>/<repo>/blob/<commit>/<path>`, from `git remote get-url origin` and `git rev-parse <deleting commit>^` |
| was deleted because it was wrong, or was superseded | its live successor, here or in another repository — never its old version, which is exactly what the deletion withdrew | as any repair; no successor → unresolved |
| never entered the repository: `git log --all --diff-filter=A -- '*<name>*'` finds nothing | nothing can: keep the name as plain text, remove only the link, and add a short note in parentheses where it was — that there is no link, and why, when the history or the user says | a direct edit. Many such links in one file each get the short note, and the top of the file gets one sentence explaining it |

The link text stays as written in the first three rows. The last row is the only place a
link is removed — nothing is lost there, because that link could never lead anywhere.

## Report

Return exactly this, and no other prose. Evidence that quotes the target is copied
verbatim — the orchestrator searches for it, and a paraphrase that fails the search costs
it the time you saved:

```
REPAIRED
<path>:<line>  <old target> -> <new target | unlinked>  evidence: <lead | id | rename <commit> | name | words | deleted <commit>: <reason> | never added>
UNRESOLVED
<path>:<line>  <target>  tried: <1-5>  options: <what a person could choose between>
PROBLEMS
<what got in the way: a tool error, an unclear step, a layout the procedure did not expect>
SKILL
<one or two concrete changes to this procedure that would have saved a step or a mistake —
generic, no real names or paths>
```

## Step 4 — Hand out, then Step 5 — verify, commit, learn

1. **Verify each batch** — `tools/py tools/tasks/relink.py <batch files>`: the repaired links
   are gone. `git diff --word-diff -U0 -- <batch files>`: every change sits inside `( )`,
   except where the report says `unlinked` — there the brackets go and a short note comes in.
2. **Spot-check three repairs** per batch by opening the new target.
3. **Commit per scope**, naming the effect ("links from the research notes reach the
   recipe at its new place"), with explicit paths — never `git add -A`.
4. **Unresolved → the user**, one list, grouped by the decision it needs.
5. **Learn.** Read `PROBLEMS` and `SKILL` in every report. A point that would have prevented
   a wrong repair or a wasted step is recorded as a case in this skill's lesson bank (*After the
   run*). What should change in the procedure is proposed through the `sa-skill-creator` skill
   and enters this file only after a person approves it.

## Out of scope

- **Moves between entities.** The tool proves archive moves only; a task moved to another
  entity shows up as `DEAD` with the lead "the only file named …" — a decision, Step 3.
  If such moves become common, teach the tool git's rename record instead.
- **Sealed material.** Links in `archive/`, `communication/`, `output/` and `inbox/` are
  part of the record and are never repaired.

## Output contract

| Who | Result | How it is checked |
|---|---|---|
| the orchestrating agent | dead links repaired in place — only the target inside `( )` changes, except a link whose target never entered the repository, which becomes plain text with a short note (*When the target is gone for good*); a `.gitattributes` line for build output nobody had marked; one commit per scope naming the effect, with explicit paths | `tools/py tools/tasks/relink.py <files>` no longer lists any link reported as repaired; `git diff --word-diff -U0` shows every change inside `( )`, except where a report says `unlinked`; three repairs per batch opened by hand (Step 5) |
| the orchestrating agent, to the person | one list of the links nobody could resolve, grouped by the decision each needs; the `SKIPPED` files named | the person reads it; no script checks it |
| the repair subagent, to the orchestrator | a reply in the shape of *Report* — its four headings in that order and no other prose, with evidence that quotes a target copied verbatim | the subagent's own check (*Repair procedure*, point 6), then the orchestrator's verification (Step 5, points 1–2); no script reads the reply — it is material in between, and the run's result, the repaired links, is what `relink.py` checks (first row) |

The run is finished when `relink.py` over the touched files lists none of the links reported as repaired, every batch has passed Step 5, the commits are made, and the unresolved links are with the person.

## Gates

| Act or rule | Where the run stops | Who judges | Registry row |
|---|---|---|---|
| repairs written into files, a `.gitattributes` line, one commit per scope | it does not stop for the write: a write to our own repository is traced by git | no gate, by design; `relink.py` writes only what the file system proves, checks that a new target exists, and never edits a file with somebody else's uncommitted changes | `write-to-our-repository` |
| which file a dead link meant | Step 3 and *Repair procedure*, point 3: exactly one candidate that keeps the promise is repaired, anything else stays dead | the orchestrator or the subagent, by the procedure; the person, for what neither resolves (Step 5, point 4) | — a judgement before a write, held by the procedure |
| removing a link | only in the last row of *When the target is gone for good* — the history shows the target never entered the repository | `git log --all --diff-filter=A` finding nothing, read by the agent that repairs | — held by the procedure |
| a change to this skill's text — a point from a report moved into the procedure, or any other edit | before anything is written into this file: a point from a report goes to the lesson bank first (Step 5, point 5) | a person, on the content; `skills/sa-skill-creator/scripts/validate.py` on the shape | `zmiana-skilla` |

The rules of the repair procedure — never create, move or delete a file, never edit sealed material, never touch a file outside the batch, never guess — are held by the procedure and by the tool, not by a gate: they guard no act beyond a write to our own repository.

## Edge cases

**Handled**

- *A `SKIPPED` line — a file with somebody else's uncommitted changes.* Leave it and mention it; it becomes repairable once they commit (Step 2).
- *A group whose meaning fits one sentence, or one or two unrelated links.* Repair it yourself — confirm two or three candidates, then `--retarget` or one direct edit (Step 3).
- *Links in build output nobody has marked.* One `.gitattributes` line naming the build (Step 3).
- *More than one or two commands' worth of decisions.* Batches in disjoint files to subagents on a mid-tier model, in parallel (Step 3, *The brief*).
- *The link text says the target was removed on purpose.* Skip the search and go to *When the target is gone for good* (*Repair procedure*, point 1).
- *Several candidates, or none that keeps the promise.* Leave the link and report it unresolved, with what was tried (*Repair procedure*, point 3).
- *A candidate that matches by a keyword, or by its id under a title that drifted.* Identity is settled by the target's own identifier, never by a word in it (*Repair procedure*, point 3).
- *Two documents naming different successors of one deleted file.* The link's promise picks one; a sentence of the old version shows which holds the text (*Repair procedure*, point 3).
- *A link inside a generated directory.* Leave it, and report it unresolved with the `generated` option (*Repair procedure*, point 4).
- *A target gone for good* — in another repository, deleted once carried out, deleted as wrong or superseded, never entered. The table in *When the target is gone for good*; a deletion whose reason nobody recorded is unresolved.
- *A task moved to another entity.* It shows as `DEAD` with a lead, and is a decision of Step 3 (*Out of scope*).
- *No candidate at all, even after the subagent.* One list to the person, grouped by the decision it needs (Step 3; Step 5, point 4).

**Deliberately not handled**

- *Proving moves between entities.* The tool proves archive moves only; if such moves become common, the tool is taught git's rename record rather than this procedure (*Out of scope*).
- *Links in sealed material.* They are part of the record (*Out of scope*; Step 1).
- *Links in files marked `linguist-generated`.* They are checked in the source the files are built from (Step 1).
- *URLs, `/`-absolute site paths, git-ignored targets.* Not reported by the tool, because the repository cannot know the answer — the tool's own header says why for each (Step 1).
- *Repairs on the smallest model tier.* Telling the only file with that name from the file the author meant is the whole job (Step 3).

**Unresolved — stop and ask**

- An accepted lesson in the bank concerns the *Repair procedure*, and a subagent repairs the batch — the subagent reads only *Repair procedure* and *Report*, so it never sees the bank. Ask whether to pass the lesson in the brief.

A case that is on none of these lists is unresolved: stop and ask. Carrying on is not an option this skill has.

## After the run

This skill keeps a lesson bank, `lessons/sa-relink.yaml` at the repository root — a foundation skill's bank lies outside its folder, whose files every update from the template overwrites. The subagents' `PROBLEMS` and `SKILL` lines are the raw material of cases. Record a case there when the person reverted a repair (`rejected`) or put another target in its place (`overridden`); when a batch was committed without the verification of Step 5, or a link was repaired without exactly one candidate that keeps the promise (`bypassed`); when the tool or the verification stopped a batch (`failed`); when a step had to be worked around — a `PROBLEMS` line about an unclear step or a layout the procedure did not expect (`workaround`); or when a report's `SKILL` line, or your own run, showed a change that would have saved a step or a mistake (`better_way`):

```bash
tools/py skills/sa-skill-creator/scripts/lesson_bank.py case skills/sa-relink --signal <signal> \
  --what "<what was asked, what the skill did, what happened instead>" --evidence session:<id>
```

A run that went through is not recorded. What should change in this skill is proposed through the `sa-skill-creator` skill and decided by a person — never edited into this file by the agent that ran it.
