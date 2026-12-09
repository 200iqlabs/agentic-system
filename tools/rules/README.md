# tools/rules — rule homes: one store per home, one validator, one view

**Last updated:** 2026-11-21
**Review cycle:** when the rule schema changes

The rules this system obeys — the ones somebody wrote on purpose and the ones it learns
from corrections — get a place to collect and one shape to be written in, so that a rule
can be found, scoped, argued with and refused exactly like any other. This directory is
the first instance of component 18 of the 1.0 specification.

Decisions it carries out, by their meaning (ids from the architecture decision registry):

| Decision | What it fixes here |
|---|---|
| one typed store per rule home, one validator, one light view for all stores; the refusal trace is a state value | the whole directory |
| one store per rule home — rules collect where they have effect, a parent rule lies above what it covers (rule R11) | where a store lies |
| the shape of a rule: content, scope, anti-scope, exception path, source signal, home (D5) | the record |
| the first instance is a test of the light presentation — content and exception path on top, the rest folded | `view.py` |
| four regulating fields with no dates or history; the source keeps the first and the latest occurrence; a change of a rule is an edit or a withdrawal, never a deletion, and the counter goes to the successor | the record, *States*, *Changing a rule*, *The archive*, `change.py`, `counter.py` |
| script over model: validation and the view are scripts, no model tidies a store (rules R7 and R16) | both scripts |

## Where a store lies

A store is a file named **`rules.yaml`** in the directory whose work its rules govern. A
rule that covers several places lies in the **lowest directory above all of them** — a rule
about every commit lies at the root, a rule about one entity in that entity's folder.

- The repository root is the home **`foundation`** — the foundation: the core of this repository without the departments' boxes and without the company (`fundament` until 23.10.2026, the fourth round of English names; `repozytorium` until 06.10.2026).
- Any other directory is named by its trailing path components: `EXAMPLE_SALES` for
  `departments/EXAMPLE_SALES/`, or `EXAMPLE_SALES/data/copy` when a shorter name would be
  ambiguous. The validator checks that the name matches the directory.
- **One store per home.** Two stores naming the same home are an error.
- **The archive beside a store is not a store.** `rules.archive.yaml` — or `<name>.archive.yaml` beside a store named otherwise — holds the home's rules that bind no more; discovery never takes it for a second store of its home (*The archive*).
- **A role is a home too** (06.10, the company layer): a rule about how a role behaves in every one of its skills lies in the role's dossier, `<entity>/data/roles/<role>/rules.yaml`, with the role's name as its home — the directory's last component, so nothing above changes. A rule of one step of one skill stays in that skill's lesson bank. The store is created with the role's dossier or with its first rule; an empty one costs nothing (below, "How the stores reach a session").
- A store **outside its home** — because the home does not exist yet — may carry another
  file name. It must then declare the signature in its first lines and say in
  `target_home` where it is going and who moves it. Example: the client good-practice store
  lies under a name of its own in `registry/` at the repository root.

`tools/py tools/rules/validate.py` lists every store it finds; this README deliberately does
not, because a list here would drift from the tree.

## The store

```yaml
schema: rule-store/1            # signature — how the validator knows the file is a store
home: EXAMPLE_SALES             # the home; must match the directory (root: foundation)
covering_role: CEO / GTM         # the role that covers this home's rules — see "Approving a doctrine change"
last_updated: 2026-09-23
description: >-                 # optional: one sentence on what the home covers
  …
target_home: >-                 # required only for a store outside its home
  …
rules:                          # the records; an empty list is a valid, working store
  - id: …
```

## The record — six fields, plus state and counter

| Field | Meaning | Checked |
|---|---|---|
| `id` | stable identifier, kebab-case; never reused, a refused rule keeps it | kebab-case, unique within the home |
| `content` | **content** — the rule in one sentence, imperative mood | non-empty |
| `scope` | **scope** — where it applies: paths, situations, roles | non-empty; `unsettled` warns |
| `anti_scope` | **anti-scope** — where it does not apply, although it looks as if it should | non-empty; `unsettled` warns |
| `exception_path` | **exception path** — what the agent does with a case the rule does not know: the agent first, then the user, then the people who built the system; an unknown case leads first to a proposed change of this rule (*Changing a rule*), and to a new rule only when the case lies outside this rule's scope | non-empty |
| `source_signal` | **source signal** — what produced the rule: `kind`, `source` — the first occurrence (where, with a date) — and, once the signal came back, `last` — the latest occurrence, which `counter.py` replaces with every repeat | kind from the list below; `last` non-empty text when present |
| `home` | **home** — the home of the store the record lies in | equal to the header's `home` |
| `state` | **state** — `proposed` · `accepted` · `refused` · `withdrawn` | closed list |
| `counter` | **counter** — how many times the source signal has occurred | whole number ≥ 1 |
| `on_top` | *optional* — **raised by hand**: `true` puts the rule at the top of every view, above the counter's order (below, *The order of a view*) | `true` or `false` when present |
| `withdrawn_on` | *only on a withdrawn rule* — the day it stopped binding | ISO date, required with `withdrawn` |
| `replaced_by` | *only on a withdrawn rule* — the ids of its successors in this store; `[]` when nothing takes its place | list of ids, required with `withdrawn`; each names a rule of this store whose `replaces` names this one back |
| `withdrawn_reason` | *only on a withdrawn rule nothing replaces* — one sentence why it stopped binding; with successors it is not written, because they say what holds now | non-empty text, required when `replaced_by` is `[]`, refused otherwise |
| `replaces` | *only on a successor* — the ids of the withdrawn rules it replaces | non-empty list of ids; each names a withdrawn rule of this store whose `replaced_by` names this one back |

**The four regulating fields** — `content`, `scope`, `anti_scope`, `exception_path` — say only what the rule governs: no dates, no story of the incident, no history of the rule's changes. What happened to a rule lives in git (`git log -p -- <store>`) and in its source signal, which keeps two occurrences, the first and the latest, never a growing list. A record in the shape before 18.11.2026 — a `source` that grew with every repeat, no `last` — still passes the validator; rewriting the records is the migration's (task `example-department-1750`), not this tool's.

**A record of a foundation store ships with the foundation.** The foundation's stores go into every repository built from it, so a record's texts describe the rule and nothing of the deployment that wrote it — no names of clients or other outside parties, no contact details, no amounts or prices, no content of conversations — and its source is cited by a task, a decision or an event entry, not by a client.

Source signal kinds: `rules-core` (copied from the rules core — `FOUNDATION.md` or
`company/RULES.md`, before 28.09 `template/CLAUDE.md` or `CLAUDE.md`) · `decision` (a row in a decision registry) · `operator-correction` (the
person corrected or instructed the agent) · `incident` (an event in the work; the lesson is
the agent's) · `measurement` (a measurement) · `element-catalogue` (the "when not to use" field of
an element catalogue entry) · `audit-method` (a check of the perspective audit method).

The names are English since 22.10.2026 (the third round of English names; before it the
signature was `schemat: magazyn-regul/1` and the keys and values Polish). A file still in that shape is found
like any store and fails validation with the reason, instead of vanishing from every view.

**The root home** was called `fundament` until 23.10.2026 (the fourth round of English names).
A root `rules.yaml` that still says `home: fundament` is a store in the old shape — a station on
the old code writes it again after every merge. It is never read as if it were new and never passed over: `validate.py`
fails on it ("old shape — home fundament (now foundation); migrate it: <command>"), and `view.py`, `collect.py`,
`autoload.py` and `counter.py` print the same sentence on stderr, give no view and exit 2, because an empty view reads as
"no rules". Asking for the old name on a migrated store (`view.py --home fundament`, a stale hook) is refused the same
way, with the new name. The migration is the licensor's migration `migruj_dom_regul.py . --write`
(a path of this repository only — the tools print the command, no link leads there; it also renames the keys of the
transcript review's station state, and a store naming both homes is refused, with its lines).

**Three more names changed on the same day**. The marker of a field nobody has settled
was `nieustalone` and is `unsettled`; the home of the store of good practices was `tworzenie-nowych-elementow` and is
`element-building`;
the id of the rule about a meeting's decision shown without objection was `decyzja-ze-spotkania-pokazana-bez-sprzeciwu-jest-przyjeta` (for a few hours `…-jest-accepted`) and is `meeting-decision-shown-without-objection-is-accepted`. A store
that still has the old marker as the whole value of `covering_role`, `scope`, `anti_scope`, `exception_path` or `content`
(a word inside a sentence is text and stays), or still names the old home, is in the old shape in the same way as above:
`validate.py` fails on it with the command, and for the old home `view.py`, `collect.py`, `autoload.py` and `counter.py` refuse
too (asking for `--home tworzenie-nowych-elementow` on a migrated store is refused with the new name). A store with the old
marker is still shown by `view.py`, with the line that points at the validator. The migration is
the licensor's migration `migruj_reguly.py . --write` — it migrates every
store, moves the file, renames the rule id and the keys of the transcript review's station state. **No tool keeps a map of old
rule ids**: a reader of history (an old record that names a rule by id) matches the new id only.

Unknown keys are errors in both the header and the record: a field added "for completeness"
is how a schema drifts without anyone deciding it.

## States — what binds

| State | Means | Binds the agent |
|---|---|---|
| `proposed` | proposed, not explicitly accepted | yes, once it has been **shown to the person in the chat with a visible request to accept** — silence is not refusal (evaluation and learning with capture on the fly); the number of proposals per store is the register of rules that entered without explicit acceptance |
| `accepted` | accepted by the person, or taken from a decision registry or the rules core | yes |
| `refused` | refused by the person | never — the record stays as the **trace of the refusal**, so the same proposal cannot come back unopposed; it lies in the archive beside the store (*The archive*) |
| `withdrawn` | accepted once, and stopped binding — changed in what it makes the agent do, split, merged with another, or ended | never — the record stays with `withdrawn_on` and its successors (`replaced_by`), so a reader of history finds what holds now; it lies in the archive beside the store, and no view of a home shows it — `--id` finds it there |

Allowed moves: `proposed` → `accepted` or `refused`; `accepted` → `withdrawn` (*Changing a rule*). Within `proposed` and `accepted` a rule may be **edited** — its four regulating fields, nothing else. **A record is never deleted** — not on the word „usuń” either, not a copy, not a proposal nobody wanted: a refusal is `refused`, an end is `withdrawn`, and both move the record into the archive beside the store, where its id still resolves (*The archive*). History of every move is git (`git log -p -- <store>`), not a second journal.

In a store that serves as the reason a deployment may **refuse** something to its user
(the client good-practice store, rule R19: the box refuses only for a bad practice from that
file), only `accepted` justifies a refusal; a `proposed` one may be raised as a warning.

Copies of core rules (`kind: rules-core`) do not replace the core: the core is the source and a copy is its view — on a discrepancy the core prevails and the copy is edited to match (core rules gain only an exception path).

## Adding a rule

1. **Find the home** — the lowest directory above everything the rule governs; the root when
   it spans the repository.
   **In a client's repository the root store is the foundation's** — the one that takes foundation updates from the vendor's repository of releases (`tools/template-update/synced.json` is there). The update replaces that store with each release and keeps only the counters raised in it, so a client's rule never goes there: a rule spanning the client's whole repository goes to its company store, `company/rules.yaml`. A correction of a foundation rule is not written into the foundation store either: write it down as the client's rule in the company store, and report it to the vendor's support — the vendor takes it into the foundation and it comes back with an update.
2. **Look for the rule first.** `tools/py tools/rules/view.py --full` and search the stores — and the archives beside them
   (`rules.archive.yaml`), where the refused and withdrawn rules lie; `view.py --id <id>` shows a rule from either.
   The same rule already there → raise its `counter` and make this occurrence its latest, do not add a
   second record. The same rule there as `refused` → raise its counter and tell the person
   it was refused before, instead of proposing it as new. The same rule there as `withdrawn` → it binds no more:
   raise the counter of its successors (`replaced_by`), or, with none, treat the signal as new. Raise the counter with `tools/py tools/rules/counter.py --home <home> --id <id> --source "<where, with a date>"` — it changes only `counter`, the latest occurrence (`source_signal.last`, written or replaced; the first occurrence in `source` stays) and the header's `last_updated`, in the store or, for a refused rule it does not hold, in the archive beside it; it refuses a withdrawn record with the names of its successors, and refuses anything else.
3. **No store in that home** → create `rules.yaml` with the header and `rules: []`, and add a
   line for it to the entity's `catalog.md`.
4. **Check that it is not a change of a rule already there.** A correction about something a stored rule governs —
   the rule is too narrow, too broad, or worded so that the agent did the wrong thing by it — changes that rule by an
   edit or a withdrawal (*Changing a rule*), never by a second record beside it. Only a rule no stored rule governs is
   **appended**. A learned rule enters as `proposed`, with `counter` equal to the
   number of repeats. A rule copied from a decision or from the core enters as `accepted`.
   A field you cannot fill from the sources is written `unsettled` — never guessed.
5. `tools/py tools/rules/validate.py` must end with exit code 0.
6. **Show it** — `tools/py tools/rules/view.py --id <id>` in the chat, with a visible request
   to accept, and say that it has been written and can be withdrawn.

## Changing a rule — edit or withdraw

A rule already in a store changes in one of two ways, and `tools/rules/change.py` is the only tool that writes either
. No new rule is appended beside an old one it changes, and no record is deleted.

**The test.** An **edit** is enough when nothing done by the old text would be done differently today — a clearer
sentence, a scope named more exactly, an exception path that says what the agent already did. Anything else — the rule
now makes the agent act otherwise, it splits in two, two rules merge into one, it stops holding — is a **withdrawal**.
In doubt, withdraw: a withdrawal keeps the old text readable by its id, in the archive, an edit leaves it only in git.

- **Edit** — `tools/py tools/rules/change.py edit --home <home> --id <id> --set content="…" [--set scope="…" …]` changes
  only the four regulating fields of a `proposed` or `accepted` rule. Its id, counter, state, home and source stay; any
  other field is refused with the tool that owns it — the counter and the source are `counter.py`'s, the state moves by
  a withdrawal or by the person's acceptance or refusal, `on_top` is raised by hand, and an id or a home never changes
  (a rule under another id, or in another home, is a successor).
- **Withdraw** — `tools/py tools/rules/change.py withdraw --home <home> --id <id> [--id <id> …] --successors <file>`
  moves one or more `accepted` rules to `withdrawn`, with `withdrawn_on` (today, or `--on`) and `replaced_by`, and
  writes the successors from the file — a YAML or JSON list of records with `id` and the four regulating fields, and
  optionally `source_signal` and `on_top` — as new records with `replaces`, where the last rule they replace stood; the
  withdrawn rules move, in the same write, to the end of the archive beside the store, which is created with its
  header when the home has none (*The archive*).
  **The successors together cover the whole former scope**: what the old rule governed and no successor governs stops
  being governed without anybody deciding it — so the person checks the coverage, the tool does not. **The counter is
  inherited**: a successor gets the sum of the counters of the rules it replaces, so a rule split in two gives each the
  whole counter and two rules merged into one give it their sum. A successor inherits the source signal of a single
  predecessor (a merge needs one in the file), and `on_top: true` when a predecessor was raised by hand, unless the file
  says `on_top: false`. It enters as `proposed`, unless `--state accepted` says the person accepted its text in the chat.
- **End with nothing in its place** — `withdraw … --reason "<one sentence>"` instead of a file: `replaced_by: []`, and
  the sentence in `withdrawn_reason` (the field exists only there; with successors they say what holds now).
- **Refuse a proposal** — `tools/py tools/rules/change.py refuse --home <home> --id <id>` moves a `proposed` rule the person did not accept to `refused` and into the archive, as it stood. A refused proposal that was a successor leaves its predecessor withdrawn with nothing binding in its place: the script says so, and the person decides whether another successor is needed. Accepting a proposal is still an edit of its `state` by hand.

All three write the store and its archive as text, as `counter.py` does — comments, folded scalars and the order of the file stay — parse them again, compare them with the files before and validate them as one home; anything else is refused with the reason and nothing is written (exit 1; exit 2 for a store or home that does not exist). The archive is written first, then the store, so a record is never in neither file. A rule already in the archive is never changed: `edit`, `withdraw` and `refuse` refuse it, and a successor's id is checked against both files. `--dry-run` says what would change. None of them commits, judges which of the moves a change is, or shows the change to the person.

**A change of an accepted rule is a doctrine change**: show the old and the new text in the chat with the covering role
named (*Approving a doctrine change*) before writing it. A repeat of the signal of a withdrawn rule raises the counter
of its successors, not its own (*Adding a rule*, step 2). Tests: `tools/py -m unittest tools/rules/test_change.py`.

## The archive — rules that bind no more

A rule that stopped binding — `withdrawn`, or `refused` by the person — leaves the store for the **archive beside it**: `rules.archive.yaml` in the same directory, or `<name>.archive.yaml` beside a store named otherwise. A record is still never deleted: it moves as it stood, so the ids cited across the repository keep resolving, while what the session-start hooks read shrinks to what binds.

```yaml
schema: rule-archive/1          # signature — never a store's
home: foundation                # the home of the store it lies beside
last_updated: 2026-11-21
description: >-                 # optional
  …
rules:                          # records in the store's shape — refused and withdrawn ones only
  - id: …
```

- **Not a store.** Discovery finds an archive by its name (`rules.archive.yaml`) or, under any other name, by its signature, and never takes it for a second store of its home, so the one-store-per-home check does not see it. An archive with no store beside it under the name it is named after is an error.
- **One home, two files.** An id is unique across the store and its archive, and never used again; `replaced_by` and `replaces` name each other both ways across the two files — a withdrawn rule in the archive, its successors in the store. The archive holds only `refused` and `withdrawn` records; a binding one there is an error. A refused or withdrawn record still in the store is a warning until the stores are migrated (task example-department-1750 moves today's records and says when the warning becomes an error).
- **How a record gets there.** `change.py withdraw` and `change.py refuse` move it in the same write that ends it (*Changing a rule*); `counter.py` raises the counter of a refused one there. Nothing else writes an archive.

**Who reads it** — by id, when something asks:

| Reader | What for |
|---|---|
| `view.py --id <id>` (outside `--compact`) | a rule the store does not hold is looked up in its archive and shown below the store's own, saying that it binds no more — withdrawn, with the day and its successors, or refused |
| `counter.py` | a repeat of a refused rule raises its counter in the archive — the trace that keeps a refused idea from coming back as new; a withdrawn one is refused with the names of its successors |
| `change.py` | the ids taken in the home, the archive it appends to, and refusing to change an archived rule |
| `validate.py` | the checks under *Validation* |

**Who never reads it**: the session-start hooks and everything that builds what they hand over — `view.py --home` and every other view without `--id`, `--compact`, `--session` and `--stats` (so the linter's hook-channel check counts the same with an archive and without one), `collect.py`, `autoload.py`, and `store.load` and `store.load_all`, which all of them use. Their tests check that the output is the same with an archive beside the store and without it. Taking the foundation's archive to clients with a release (`tools/template-update/update.py`) is the migration task's, in its company part.

## Approving a doctrine change — the covering role

Anyone may approve a doctrine change, but the agent watches. When the agent
presents a change of rules for approval — a proposal to accept, a rule to change or to
withdraw — it:

1. reads `covering_role` from the header of the store of the rule's home;
2. says, next to the request for approval: *"This changes the rules of home X. It should be
   answered by the role Y. You decide at your own responsibility and may ask that person."*
   — with `unsettled`, it says that no role covers this home yet;
3. records the answer it gets, whoever gave it, and does not block, re-route or wait for the
   named role.

The value of `covering_role` is a **role** (`role`) from the people registry (`company/people.yaml`, read through `tools/people/people_registry.py` — never parsed here), or `unsettled`. The validator checks it: a role nobody holds is an error, because the agent would name nobody; `unsettled` is a warning. The view resolves it to the people who hold it — `CTO / Product (alice)` — above each store in the full view and in the header of the compact one, so the agent copies who should answer instead of working it out. Which role covers which home was settled from the responsibilities in `company/team.md`.

**It is a behaviour, not only a contract.** The foundation store carries the rule `zglaszaj-role-obejmujaca-przy-zmianie-regul`, so the session-start hooks put it, and the covering roles of the foundation and company stores, into every session.

## Validation

`tools/py tools/rules/validate.py [--root ROOT] [--staged | FILE ...]` — exit code 1 on any error.

- **Discovery** by name and by signature, never by a list: every `rules.yaml`, plus any other
  `.yaml` / `.yml` whose first lines say `schema: rule-store/1`. Skipped directories:
  hidden ones (`.git`, `.claude` and its worktrees), `template/`, `archive/`, `output/`,
  `communication/`, `_archive/`, `node_modules/`.
- **The same name, another contract.** A finance tool's `company/data/<topic>/rules.yaml` may hold
  classification rules, a list under its own `rules` key. A `rules.yaml` with neither the
  signature nor both `rules` and `home` is listed as skipped, with the reason; one with `rules`
  and `home` and no signature is an error — it looks like a store and cannot be read as one. A
  file in the shape before 22.10.2026 (`schemat: magazyn-regul/1`) is an error too, with the reason.
- **The archive** beside a store (*The archive*) is found the same way — by its name (`rules.archive.yaml`) or, under any other name, by its signature (`schema: rule-archive/1`) — and judged with its store: its header, records in the store's shape and in `refused` or `withdrawn` only, its home equal to the store's, an id in one of the two files only, and the links between them. An archive with no store beside it is an error; a refused or withdrawn record left in the store is a warning.
- **Warnings** do not change the exit code: a text field reading `unsettled` is honest and
  incomplete.
- **The covering role** must be a role somebody holds in the people registry, or `unsettled` (above). A repository without the registry gets a warning that the role was not checked.
- **`--staged`** validates the stores and archives the commit stages, as staged, and says nothing when the commit stages none — a staged store with its archive and a staged archive with its store, the partner as the index holds it. Block 9 of `tools/hooks/pre-commit` runs it on every commit and halts the commit on an error — a store that cannot be read as one drops its rules from every session without a word (rule R16: a regular need goes on a hook). Another session's unstaged edit of any store cannot halt somebody else's commit: only staged content is judged, and the stores not staged take part only in the one-store-per-home check.

Tests: `tools/py -m unittest tools/rules/test_validate.py` (a throwaway git repository per test).

## View

`tools/py tools/rules/view.py` prints the light view of every store in Markdown: per rule, its
state icon, its content and its exception path. `--full` unfolds scope, anti-scope, source
and counter; `--compact` folds the other way — one line per rule, no exception path — and
`--max-chars N` keeps it under N characters (the session-start hook's form); `--stats` added to a compact view prints, instead of it, one JSON line saying what that view does at its limit — rules selected, shown and cut, characters, and about how many more would fit — which is what the linter's hook-channel check (`tools/context-lint/rules_hook_channel.py`) reads, so it counts exactly as the hook cuts. Filters:
`--home`, `--state`, `--id` (each repeatable). `--id` outside `--compact` also finds a rule in the archive beside its
store, when the store does not hold it, and says that it binds no more (*The archive*); no other form of the view opens
an archive. The view is generated and never written to a
file by hand. A view asking only for `foundation` and `company` — the session-start hooks' form — reads those two stores at their fixed paths instead of discovering every store, and falls back to discovery when a fixed path is missing or holds another home: the walk over the repository took most of the hook's time and ran past its limit when many sessions started at once (08.10). Tests: `tools/py -m unittest tools/rules/test_view.py`.

**`--index`** (with `--compact --max-chars`) names every rule whose content does not fit: one closing line with their ids (a 💡 before a proposal), each one `--id` away from its content, and the rules shown with their content stop where that line still fits; `--stats` counts them as `indexed`, and they stay in `cut`, because their content did not reach the session. A store whose ids alone exceed the limit falls back to the plain cut. On 15.11 the foundation view in 9 500 characters showed 26 of 93 rules with their content and left 67 as a count; with the index it shows 17 with their content and names the other 76 (item 3 — the rules core as an index of rules).

**`--session`** (with `--compact`) is the session-start hooks' form: on a **resume** it prints only what changed since the view this conversation was last shown — new and changed rules with their content, the ids of rules that no longer bind — and nothing when nothing changed; on a start, a `/clear` and a compaction it prints the whole view (item 6). The reason: a resume adds a hook's output again whenever its text differs from the one added last, and the view's text changes with every new rule and every counter that moves the order, so a resume used to paste the whole view next to the one already in the conversation. What a conversation was shown is kept per session and per store in `tools/rules/.state/<session>--<home>.json` (ignored by git, written whole by a rename, untouched files removed after a week) — the digest of every selected rule's line, which rules went in with their content and which by name, and the digest of every output it counts on. That state is trusted only when the transcript proves it: walked back from its newest entry through `parentUuid` up to the last `compact_boundary`, the conversation must hold every one of those outputs as a session-start `hook_success` attachment. No state, a broken one, one kept for another filter or limit, an output the harness never added (a hook cut by its deadline), a compaction the hook did not see, a branch the person rewound away from, a transcript that cannot be read — each gives the whole view, which is never wrong, only longer. A rule that changed while the conversation had only its id is not repeated. The hook's input is read on a thread with a two-second deadline, so a stdin that never ends — the linter's channel check runs the hook's command with one — gives the whole view instead of a hang, and `--stats` beside `--session` reads no input and keeps no state. A fault anywhere in the mode prints the whole view and exits 0. The output goes out with LF line ends, as the transcript keeps it. Checked in the real harness against a stand-in API, no model and no cost — six scenarios (start, resume with nothing changed, resume after a new rule, the next resume, `/compact` then a resume, and a control with the old form pasting the whole view again), 6 of 6 on 15.11 (Claude Code 2.1.322); run it again after an upgrade of the harness.

### The order of a view

Within each store every view — compact, light and full, and the stores `collect.py` prints — shows first the rules raised by hand (`on_top: true`), in the order of the file, then the rest by `counter`, highest first, ties in the order of the file. When the session-start hook's limit cuts a store's view, it cuts from the bottom, so it cuts the rules met least often. The counter measures how often a rule's signal came back, not what breaking it costs: a rule about an irreversible act may have counted 1 and still belong on top — that is what raising by hand is for (04.10, the company layer; the first rule raised: `zgoda-operatora-zdaniem-w-czacie` in the foundation store). Raising a rule changes what reaches every session, so it is a doctrine change like any other: shown to the person with the covering role named (*Approving a doctrine change*).

When a store outgrows its hook anyway, the linter says so, counting exactly as the hook cuts (the view with `--stats`): its check `rules-hook` warns — past 90 % of the limit, and when a rule is cut, a warning and not an error, because rules may go past the limit (04.10). The way out is the cascade settled on 04.10 and 06.10: the order first, then shorter rules, then moving rules to a deeper home — a box, a skill — which loads only with its own work.

## How the stores reach a session

The root rules file, `AGENTS.md`, points to the stores (rule R11) — which is what makes them
reach a session in every tool, not only in Claude Code (`AGENTS.md` as the
main rules file):

- **two stores bind in every session** — the **foundation store** (`rules.yaml` at the root, home `foundation`) and the **company store** (`company/rules.yaml`, home `company`: the bag of rules that fit neither the core nor any box, so it rides along with every conversation, the company layer). Their paths are `ALWAYS_BINDING` in `store.py`, which `collect.py` and `autoload.py` read. `AGENTS.md` tells the agent to run the view of each (`view.py --home foundation …` and `view.py --home company …`, both with `--state accepted --state proposed`) before the first answer, and in Claude Code two `SessionStart` hooks in `.claude/settings.json` inject their compact forms by themselves — one hook per store, so each has a character budget of its own, and the agent gets two blocks headed alike and told apart by their `Magazyn:` line. The hooks are an addition to the pointer, never a replacement, because they work in one tool only. Each prints `--compact --max-chars 9500 --index --session`: Claude Code keeps at most 10 000 characters of a hook's output and turns anything longer into a 2 000-character preview, which cut the light view of the root store (about 13 000 characters) after its third rule. The compact form drops the exception paths (one `--id` away), names by id the rules whose content does not fit (`--index`), and on a resume gives only what changed since the conversation's last view (`--session`, under *View*);
- an **entity store** binds while working in that entity and is read together with its
  `status.md`;
- a **store waiting outside its home** binds where its home's name says.

**After a compaction the two views come back; after a resume they stay from the start they came with, and since 15.11 a resume adds only what changed** (`--session`, under *View*; before it a resume after any change of a store pasted the whole view again). Claude Code runs the `SessionStart` hooks at every start of a session — `startup`, `resume`, `clear` and `compact` — but on a resume it adds to the context only the outputs whose content changed since they were last added, and skips an identical one: on a resume the views stay in the context from the earlier start, which is why a resume does not always show them (the cloud-session hooks trial). On a compaction, manual `/compact` and automatic alike, it adds every output again, identical or not, after the summary — and what follows the compaction boundary is what the model is sent from then on. Checked in this station's transcripts on 08.10: each of five manual compactions in three sessions of 07.10 (Claude Code 2.1.289) is followed by both views as `hook_success` entries named `SessionStart:compact`, the company view with exactly the content it had at the resume before; the session-register line, identical at every start, is there after each compaction and at no resume; and a resume after a compaction skips the view it already added there. The one automatic compaction in forty days of transcripts (11.09, Claude Code 2.1.266) came before the rules hooks existed, but the graft hook's output, identical to the one added after a manual compaction that morning, was added after it again. For the automatic case the evidence is therefore indirect, and it is accepted as it stands: the operator took the result on 08.10 knowing that nothing has yet shown the rules views themselves after an automatic compaction. So the views need no varying element to come back. Not seen yet: a compaction at which a rules hook failed, and whether a later resume would then skip the view as unchanged. Should a harness update change any of this, the check is the same: in the transcript, the entries after a `compact_boundary` line.

## Station memory — phased out

The harness keeps a memory of its own on every station, outside git (in Claude Code `~/.claude/projects/<repository>/memory/`, an index `MEMORY.md` loaded into every session plus one file per note). Rules written there bind one station and nobody can see, validate or refuse them, so the file is phased out and nothing new is written to it (root store rule `reguly-pracy-do-magazynu-nie-do-pamieci-stacji`). Each note goes where it belongs:

| The note is | It goes to |
|---|---|
| a rule of work — a correction, a lesson from an incident — true on every station | a record in the store of its home; one already there → raise its `counter`, a refused one stays refused |
| a lesson that belongs to one skill, tool or doctrine | that skill's, tool's or doctrine's own file, if it is not there yet |
| a fact of this machine, or about the person using it | the station file `CLAUDE.local.md` in the root — ignored by git, loaded by Claude Code into every session, and meant for the person's own notes besides the `person:` line |
| a trace — its rule already has a record, or was refused | nothing |

Procedure, on the station whose memory it is:

1. List the notes and the records that already name each of them in `source` — a short script over the memory directory and the stores (the 29.09 run on one station found 34 of 45 covered).
2. Decide every note by the table above, and write the destination next to it in the task that runs the migration — that table is the trace of where each note went.
3. Write the records (new rules from notes are `proposed`, shown with a request to accept), the lessons and the station file; `validate.py` exits 0.
4. Move the note files to `_wygaszone/` inside the memory directory — never delete: the memory is not in git, so a move is the only undo — and replace `MEMORY.md` with one line saying that the memory is phased out, where rules and station facts live now, and not to write new notes.

## Collecting every rule at once

`tools/py tools/rules/collect.py [PATH] [--print]` gathers everything that applies in one
directory, in loading order: the root rules files with every file they import (`@path`, as
Claude Code expands them), the rules files of the directories on the way down to PATH, and the
stores that bind there — the foundation and company stores for every PATH, then those whose home contains it; stores waiting outside their home listed apart. Without
`--print` it lists the files; with it, it writes their text and the binding rules of each
store. It writes nothing to disk: rules are never merged into one file (the
core is overwritten, the company part and department files are written by hand), so this is a
view for the moment an agent needs all of them — a subagent's brief, a tool that did not load
them. Tests: `tools/py -m unittest tools/rules/test_collect.py`.

## Files through which every tool loads the rules

`AGENTS.md` imports the template core and the company part with `@path` lines, which only
Claude Code expands. Every other tool has its own "always on" mechanism, and
`tools/py tools/rules/autoload.py` sets those files up and keeps them in step with their
sources. The
imported files are read from `AGENTS.md` on every run, never listed in the script — and followed depth-first, so a file the core imports itself (the identity file, `IDENTITY.md`, imported by `FOUNDATION.md`) reaches every tool as well.

| Tool | File | In git | What it carries |
|---|---|---|---|
| Cursor | `.cursor/rules/regula-rdzen-i-czesc-firmowa.mdc` | yes | `alwaysApply: true` and one `@path` line per imported file |
| Copilot in VS Code | `.github/instructions/regula-rdzen-i-czesc-firmowa.instructions.md` | yes | `applyTo: "**"` and a Markdown link per imported file |
| Copilot in VS Code | `.github/instructions/regula-dzialu-<dept>.instructions.md` | yes | `applyTo: "<dept>/**"` and a link to the department's `AGENTS.md` |
| Copilot in VS Code | `.vscode/settings.json` → `chat.includeReferencedInstructions: true` | no — the folder holds station settings | without it VS Code ignores the links (default `false`) |
| Antigravity | `.agents/rules/regula-<name>.md`, one per imported file | yes | `trigger: always_on` and `@[label](path)`, which the tool pastes — **only when the pasted file fits the per-file limit** |
| Codex | `AGENTS.override.md` in the root | no — ignored | a **copy**: `collect.py --print` of the root; Codex reads it instead of `AGENTS.md` — **only when it fits the chain limit** |
| Claude Code | `<dept>/CLAUDE.md` with `@AGENTS.md` | yes | only where it is missing: in our mode Claude Code does not read a nested `AGENTS.md` by itself |

**What is in git and what is local.** Files that carry references are in git: a fresh clone
works in Cursor and Copilot before anybody runs anything, and a reference cannot drift from
its source. The one file that carries a copy of the rules' text — the Codex override — is
local to each station, and the script refuses to write it while git does not ignore it. The
VS Code setting is local because `.vscode/` holds station settings; the script only sets its
one key, keeps the others, and leaves a file with comments alone (it says what to add).

**Limits.** Antigravity and Codex get a file only when it fits their limit, read from the
linter configuration — `rules_size.limits.antigravity_rule_file.max` (bytes of one rule file
after pasting) and `rules_size.limits.codex_chain.max` (bytes of the chain) in
`tools/context-lint/config.yaml`, owned by the task on rules file length limits.
The script keeps no copy of them: while they are missing it says the thresholds are
undecided; while a file does not fit it says by how many bytes. A file of its own that stops
fitting is removed, so a tool never silently cuts the rules.

**What triggers an update.**

| Moment | What runs | What it does |
|---|---|---|
| a commit that stages a source (`AGENTS.md`, a file it imports, a department's `AGENTS.md`, `CLAUDE.md` or `box.yaml`, the layout contract, the linter configuration, the script) | block 8 of `tools/hooks/pre-commit` (`autoload.py --hook`) | composes the files in git from the sources as the commit holds them (the git index) and stages them into that commit itself, so they are never stale in git; the working tree's copies are composed for the eye and nothing of them is staged — another session's unstaged change to another source never rides along |
| any other commit | the same block | refreshes the local files only — a commit never carries a file regenerated from somebody else's unstaged edit |
| a fresh station, a moved department, new skills | `tools/sync-skills.sh` at the end — on Windows after its PowerShell part, which only links | everything, like the first run |
| on demand, e.g. at session close or from the linter | `autoload.py --check` | changes nothing; exit 1 when a file is missing, stale, to be removed or in the way |

After a pull the files in git arrive already regenerated by the commit that changed their
source. The local Codex copy catches up at the station's next commit or `sync-skills` run —
the hook does not recompose it while none of its sources is newer than the copy.

**Ownership.** Every file the script composes starts with the header "Generowany przez
tools/rules/autoload.py — nie edytuj", and the script rewrites or removes only files with
that header. A hand-written file where it would write — a department `CLAUDE.md` carrying rules
of its own, a hand-made Cursor rule of the same name — is a conflict: reported, kept, exit
code 1. A department `CLAUDE.md` that holds nothing but `@AGENTS.md` counts as done.

**The read instruction stays.** `AGENTS.md` still tells an agent without the content to read
both files: Copilot in the cloud has no include mechanism, and a station where the script
has not run has no files. The generated files say that the content is in context, so a tool
that loaded it does not read it again.

Tests: `tools/py -m unittest tools/rules/test_autoload.py` (a throwaway repository per test:
every tool's syntax, limits, ownership, `--check`, `--hook`, a second run changing nothing).

## Migrating a store to the new shape

`tools/py tools/rules/migrate_shape.py [--home <home> …] [--decisions <file>] [--write] [--report <file.md>] [--json <file>] [--proposal <file.yaml>]` rewrites the stores written before 18.11.2026 into the current record shape — once, by a script. Without `--write` it only lists, per store, what it would change.

- **The source keeps the first and the latest occurrence.** The occurrences of an old `source` are told apart by `git blame`: the first is every line up to the last one the oldest commit wrote, each later commit that appended lines is one more (a line starting mid-sentence belongs to the one before; a new sentence after a long line is another occurrence of the same commit). `source` keeps the first as it stands, `last` gets the latest. Untouched: a rule with `counter: 1`, a block git sees as one occurrence, and a `last` already written. A trailing note that a person accepted the rule is not an occurrence.
- **The exception path loses the formula that ends it with a new rule** — only the endings on the script's closed list (`WHOLE_SENTENCES`, `LAST_CLAUSES` and `JOINED` in the script: a whole sentence about "a case this rule does not know", a last clause `…; zapisz jako nową regułę`, an action joined to it `… zgłoś … i zapisz jako nową regułę`, which keeps the action). Any other ending that still speaks of a new rule is listed for a person, who changes it with `change.py edit`. Only the tail lines of the value change.
- **Dated asides in `scope` and `anti_scope` are listed**, never changed.
- **Refused and withdrawn records move to the archive** through `change.py`'s own mover. Which refused records were refused and which bound once and stopped is the person's: `--proposal` writes what the history suggests — withdrawn when the record was ever `accepted` in any store's history, with the day of the move, refused when it never was — and the person confirms it into the `--decisions` file (`home`, `id`, `as: refused | withdrawn`, and for a withdrawn one `withdrawn_on`, `replaced_by` and, with no successor, a `reason` that is no longer marked as a proposal). A store with a refused record the file does not decide is not written.

The second run of `--write` writes nothing. It is not a migration of the update's channel (`tools/template-update/migrations/`): it reads git history and a person's decisions, which a client's update has neither of; how the new shape and the archive reach clients is the company part of the same task. Tests: `tools/py -m unittest tools/rules/test_migrate_shape.py`.

## Known limits

- **Only the foundation and company stores enter a session by themselves.** An entity store enters when the agent
  follows the pointer while working in the entity. Per-path rules loaded when a matching file
  is read (`.claude/rules/`) are the candidate mechanism for doing that without
  the agent; they work in Claude Code only, and are catalogued
  (element catalogue).
- **Only Claude Code sees the covering role without asking.** Other tools get the rule from `AGENTS.md`'s pointer and read the role with `view.py`.
- **Retrieval past a few dozen records per store** is unsolved (component 18, the case against
  one store); the view's filters are the only help today.
- **The view on a resume trusts the newest entry of the transcript as the conversation's leaf.** A resume
  that continues from an older branch would be judged by the newest one; the proof then usually fails and
  gives the whole view, but a branch holding the same outputs would pass. Two windows on one session write
  one transcript and one state; the state is written whole, and a proof that fails gives the whole view.
- **Home names are declared by the stores**, not drawn from placement rules kept as data
  (placement rules and home coverage) — whichever ships first sets the list.
- **A successor lies in its predecessor's store.** `replaced_by` and `replaces` name rules of the same store only, so a
  rule that moves to another home is withdrawn here with a reason naming the new home, and recorded there as new.
- **The foundation store's merge at a client does not know the latest occurrence yet.** `tools/template-update/update.py`
  keeps a client's raised counters by setting aside `counter` and `source` only, so a rule whose `last` was written by a
  client's counter reads as edited there and the client's `last` is lost at the next update — the client-side merge is
  its own task.

## Long files and rules loaded by path

Moved here from the rules core (`FOUNDATION.md` → *Long Files — Read With a Script*, first stage of the core's budget): the core keeps the rule in short form, with its reason; this section holds the rest.


Some files are long by design, because they grow with every event, run or task instead of
being written once: append-only logs and run records (an event log, `*.jsonl`, a session
register), state files, transcripts, and the indexes and registers that grow with the
whole repository — the task registry's `_index.md`, a decision register, the catalog of a
large entity. **Never read one in full. Read it with a script**: a filter (`grep` for the
id or the row you need), a tail for the newest entries, or the generator or projection
that already answers the question (`/today`; the `ID → path` row found with `grep`).

What you need from such a file is almost always one row, and what reading it costs is the
whole file — tens of thousands of tokens for one line, paid again in every subagent that
repeats the read. `status.md` is not one of them: it is read in full, first (see `Status
Protocol`), and the linter keeps it short enough for that.

**Not sure whether a file is long? Check its size before you read it** (`wc -c`). Past
100 kB it is long whatever its kind; that threshold lives here.

### How to read a file — the defaults

1. **Size before content.** A file you have not opened this session and whose kind you do not know gets `wc -c` first.
2. **A repository file is read with the file-reading tool, not the shell.** Per-path rules arrive only with that tool (measured, below), so `cat` or `sed` on a file in the repository reads it without the reminder written for it. A slice is `offset`/`limit` on the same tool.
3. **Find first, then read the range.** In a long file, locate the line with a filter (`grep -n`) and read only the lines around it. In a Markdown file you need parts of — sections a skill names, one topic of a long document — the heading tree finds them: `tools/py tools/sections/sections.py tree <file>` lists every section with its first and last line and its size; pick the sections yourself and read their ranges with `offset` and `limit` ([`tools/sections/README.md`](../sections/README.md)).
4. **What a file is, not what it says: the header.** Its front matter answers that in a few lines — the first lines of the file, up to the closing `---`.
5. **Structured data is queried, not read.** YAML, JSON and JSONL go through a short script or `jq` that returns the fields you need.
6. **A generated view before its source.** When a generator or projection answers the question — the task report, a projection of the event log, the link graph — run it instead of reading what it is built from.
7. **Read once.** A file already read in this session is not read again unless it may have changed since — your own edit, another session's commit.
8. **Only the tools you hold.** A default that needs a tool you lack — a filter, a shell, the tree script — gives way to reading the whole file; a tool you do not hold is never called, and its absence is not worked around with another one. Reading too much costs context; reading too little loses what the search would have found, and a call to a missing tool stops the work or ends in improvisation.

*Exception path:* the file-reading tool cannot open the file — it lies outside the repository, it is binary, the harness has none — read it through the shell and apply the long-file rule yourself, since no reminder will come. A small file whose whole content is the point (a status board, a task) is read in one call; the defaults exist to save cost, not to add steps. A whole file the reading tool cuts short — read it in consecutive slices to its end, not up to the first slice that seems to answer. A section a skill names that the tree does not show — read the whole file and say which name led nowhere.

### Per-path rules put the reminder where the file is read

`.claude/rules/` holds rules the harness loads by path. A rule file whose front matter
lists `paths:` (glob patterns from the repository root) enters the context when the agent
reads a matching file; one without `paths:` loads at session start, like the rules file.
`.claude/rules/long-files.md` lists the repository's long files and points back to this
section — which files they are is repository data and lives in its `paths:`, not here.

The subfolder `.claude/rules/company/` carries the deployment's own per-path rules — for the files of the company and its departments, and a `long-files.md` listing the deployment's own long files beside the foundation's kinds — which the harness loads the same way (it discovers `.claude/rules/` recursively) and which building a client's repository does not copy, so a file directly in `.claude/rules/` is the foundation's.

What it does was measured (Claude Code 2.1.283): the rule arrives **together with the result of reading** a matching file with the file-reading tool — in the main agent, in a general subagent and in the built-in Explore and Plan agents — and it does **not** arrive when the same file is read through the shell (`cat`) or searched (Grep). It comes with the first read, never before it. So the per-path rule is a reminder at the moment of contact, and this section is the defence: the rule that stops the first full read is the one loaded at every start. Two gaps remain. The built-in Explore and Plan load neither this core nor rules without `paths:`, so for them the per-path rule is the only reminder there is — both only read, and pay for a long read in their own window. Other harnesses do not read `.claude/rules/` at all; for them this section is the whole rule.

*Exception path:* the question needs more than a filter or a tail can give — the whole
history of one entity, say — so find the script or generator that answers it; none exists
→ read the file in slices (`offset`/`limit`) and name the missing script to the user as a
gap. A kind of long file this section does not list goes into `paths:` of
`.claude/rules/long-files.md` in the same change.

## How the rule stores and the core reach a session

Przeniesione z głównego pliku reguł (`AGENTS.md`, pierwszy etap budżetu rdzenia): główny plik niesie wskaźniki, a tutaj leży reszta — jak narzędzia wczytują rdzeń i część firmową oraz jak magazyny reguł docierają do sesji.

### Wczytanie rdzenia i części firmowej — w całości


**Claude Code** rozwija dwie linie niżej przy starcie sesji — treść obu plików jest już
w kontekście, więc nie czytasz ich drugi raz:

@FOUNDATION.md
@company/RULES.md

**Każde inne narzędzie** tych linii nie rozwija, ale część z nich wczytuje oba pliki sama —
przez pliki „zawsze włączone”, które zakłada i aktualizuje skrypt `tools/rules/autoload.py`
([opis](README.md)): Cursor i Copilot w VS Code już dziś, Antigravity i Codex
dopiero wtedy, gdy oba pliki zmieszczą się w ich limitach długości. Masz treść obu plików
w kontekście — nie czytasz ich drugi raz.

**Nie masz jej** (Copilot w chmurze GitHuba, narzędzie bez takiego pliku, stacja, na której
skrypt jeszcze nie działał) — zanim zrobisz cokolwiek innego, przeczytaj je w całości —
najpierw [`FOUNDATION.md`](../../FOUNDATION.md), potem
[`company/RULES.md`](../../company/RULES.md) — i stosuj tak, jakby stały w tym miejscu. Oba są
długie: gdy narzędzie ucina odczyt, czytaj je kolejnymi fragmentami, ale do końca. To
polecenie jest drogą zapasową i zostaje.

Treści obu plików nie wkleja się ręcznie tutaj ani do plików reguł poszczególnych narzędzi —
pliki narzędzi niosą same odwołania. Kopia rozjeżdża się z oryginałem przy pierwszej zmianie;
jedyną, lokalną kopię dla Codeksa składa skrypt i nie trafia ona do gita.

### Magazyny reguł — w całości


Reguły spisane z decyzji i z poprawek operatora leżą rekord po rekordzie w magazynach
`rules.yaml` — każdy w katalogu, którego pracy dotyczy. Wiążą tak samo jak ten plik: reguły
przyjęte i propozycje; odrzucone zostają w magazynie tylko jako ślad odmowy. Co dokładnie
znaczy każdy stan i jak dopisuje się regułę: [`tools/rules/README.md`](README.md).

- **Magazyn fundamentu** (`rules.yaml` w korzeniu, dom `foundation`) i **magazyn Firmy** (`company/rules.yaml`, dom `company` — reguły, które nie pasują ani do rdzenia, ani do żadnego pudełka) obowiązują w każdej sesji. W Claude Code ich zwięzłe widoki — treść każdej reguły, bez ścieżki wyjątku — wchodzą do kontekstu same, dwoma hookami startu sesji z `.claude/settings.json`: to dwa bloki zaczynające się od „# Reguły — widok zwięzły”, rozróżniane linią „Magazyn: foundation” i „Magazyn: company”. Nie masz ich w kontekście (inne narzędzie albo hook nie zadziałał) — uruchom przed pierwszą odpowiedzią oba polecenia: `tools/py tools/rules/view.py --home foundation --state accepted --state proposed` i `tools/py tools/rules/view.py --home company --state accepted --state proposed`. Ścieżkę wyjątku reguły, gdy przypadek do niej nie pasuje, pokazuje `tools/py tools/rules/view.py --id <id>`.
- **Magazyn encji** (`<ENTITY>/rules.yaml`) obowiązuje przy pracy w tej encji: czytasz go
  razem z jej `status.md` —
  `tools/py tools/rules/view.py --home <NAZWA_ENCJI> --state accepted --state proposed`.
- **Magazyn, który czeka poza swoim domem** (w nagłówku ma `target_home`), obowiązuje
  tam, gdzie mówi nazwa jego domu — np. dom `element-building` przy tworzeniu
  nowego elementu systemu: skilla, narzędzia, hooka, magazynu, pliku reguł.
- Które magazyny istnieją i jakie mają domy — `tools/py tools/rules/validate.py`. Ten plik
  ich nie wylicza, bo lista rozjechałaby się z drzewem.
- **Wszystkie reguły naraz**, które obowiązują w danym katalogu — rdzeń, część firmowa,
  pliki reguł katalogów po drodze i magazyny (fundamentu i Firmy zawsze) — zbiera
  `tools/py tools/rules/collect.py <ścieżka>` (lista plików; z `--print` ich treść). Sięgasz
  po niego, gdy reguły trzeba komuś przekazać, np. subagentowi, albo gdy narzędzie nie
  wczytało ich samo.
