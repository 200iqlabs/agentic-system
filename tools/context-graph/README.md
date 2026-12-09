# context-graph

The explicit link graph of a Markdown knowledge base. It answers the one question none of
the indexes answer.

`_index.md`, `catalog.md`, `status.md` and the task registry all describe **containment** —
what is inside what. A link written in prose describes a **relation**, and nothing reads
those relations back. So an edge dies silently the first time a file moves: on the machine
that wrote it, nothing reports it.

## Commands

Every command refreshes before it answers, so there is no separate build step — with one
exception, `stats --line`, which is drawn on a timer and reads the last published build
instead (see *Cost, and why nothing is committed*).

| Command | Answers |
|---|---|
| `links <path>` | what points at this file, and what it points at — for a code file, the paths it names; for any other file or directory, the code naming it or anything in it; for a path that is gone, the code still naming it |
| `orphans` | files nothing links to, minus the ones exempt by rule |
| `bridges` | edges crossing an entity boundary, grouped by entity pair |
| `map` | nodes, edges, the biggest hubs, entities with no outside link |
| `stats [--line]` | the state of the graph; `--line` is the one-sentence form |
| `report` | writes the Markdown report into the state directory |

```bash
tools/py tools/context-graph/graph.py map --config tools/context-graph/config.yaml
tools/py tools/context-graph/graph.py links departments/EXAMPLE_DEPARTMENT/projects/EXAMPLE_PROJECT/status.md --config tools/context-graph/config.yaml
```

`--config` and `--root` work on either side of the command name, because a hook writes
them after it without thinking about it. `--rebuild` ignores the cache; `--limit N` sets
how many rows a list prints.

**Exit code is 0** unless the tool could not answer at all: 2 for a usage error, for a
config that exists and cannot be used, and for a `relink.py` that will not load — without
it there is no definition of a link to build against, and the caller that silences stderr
reads only the code. Orphans and dead links are the content of the answer, never a failure
of the run — a status line that goes red because the knowledge base has a loose end would
be red permanently.

**No config at all is silence, and that is a different thing from a broken one.** A
repository that never configured this tool gets empty output and 0: the status line is
global and runs in repositories that have never heard of the graph, and PyYAML is not even
imported there, so a machine without it is not told to install anything it does not need.
A config file that exists and will not parse is the opposite case — somebody configured
one and it is broken — and is reported on stderr with exit 2. Answering that with silence
would have the pre-commit block read success and leave a stale graph behind without a word.

## Wiring it in — both places, both optional

Nothing below has to be installed for the tool to be correct. Every command refreshes
before it answers, so a fresh clone is one question away from a current graph and stays
that way with no hook at all. What these two add is *when* the work happens — and both are
lines in files this template deliberately does not write for you: a hook is a decision
about your own commits, and agent settings are a decision about your own environment.

**A refresh per commit**, so the local report describes the tree being committed. Add it to
the pre-commit hook after the other generators, guarded the same way they are — a warning
and exit 0, never a blocked commit — and with **no path filter**: a link resolves against
the whole tree, so a commit adding a data file revives the link that pointed at it, and a
change to the ignore rules moves what counts as a link source at all. It stages nothing;
the state directory is ignored.

```bash
tools/py tools/context-graph/graph.py report --detach --config tools/context-graph/config.yaml \
  >/dev/null 2>&1 || echo "⚠ Pre-commit: the link graph may be stale" >&2
```

`--detach` starts the build in a process nobody waits for, under the build lock described
in *Cost, and why nothing is committed*, and returns: a commit does not wait seconds for a
report nothing in it reads. While a build is already running none is started. Before it
starts anything it still fails with exit 2 on a config that will not parse and on a
`relink.py` or `code_paths.py` that will not load — what the hook says to the committer —
while a build that fails later, in the background, says nothing and leaves its lock to go
stale. Without `--detach`, `report` builds and writes in the calling process.

**The one-line form beside the prompt.** `stats --line` is written to be drawn on a timer:
one sentence, no walk of the base, and **empty output in a repository that has no config**
— which is what makes it safe to set globally. Wire it as your agent's status-line command,
as a session-start hook, or both; it is the same call, and both read the same published
build, so two places cannot show two numbers.

```bash
tools/py tools/context-graph/graph.py stats --line --config tools/context-graph/config.yaml
```

## What counts as a link

**This tool does not decide that.** The definition of a link, and of where a link
resolves, is read from `../tasks/relink.py` — the tool that repairs what this one reports.
One definition, three readers: relink, the linter's dead-link check, and this.

That matters because the dead-link count is shown in two places at once — the session line
and the linter — and two implementations would eventually print two numbers for one fact.
It also means the graph inherits the parts that are easy to get wrong: fenced blocks and
inline code spans are masked (a `[x](y)` shown as an example is not an edge), `<...>`
targets and reference definitions are understood, `<name>`/`{id}` placeholders are not
paths, and `_template*` files are skipped because their links only resolve once copied.
One header key is part of the definition too: each entry of `zrodla`, the originals a note made from raw material points at, is a link target — an edge into the original kept, a dead link when it moved — and `przyjecie:<id>` is not a path, so it is no edge.

A target is resolved **against the file's own directory first, then against the repository
root**; the first hit wins. A link carrying a `#section` anchor is an edge to the file —
headings are not separate nodes, because in a base of this size they were 12 links in
11 345. External `http`/`https` targets are not edges and are never reported.

Every edge carries a **type**. It was spelled out from the first day, when `link` was the
only one, so that a second source of edges would be an addition instead of a rewrite of
everything that reads the graph — and the second one is `path-reference`, below.

**Material put down carries no edges.** A file under a sealed directory (`archive/`,
`communication/`, `output/`, `inbox/`), an archived task and an aged-out `status_archive.md`
are read for dead links — that is what the repair tool scans, and the two counts stand side
by side — but their links do not make a target reachable. Nobody reads those files by
default, so a mention there is not a way anybody gets anywhere; left as an edge it would
answer "something points here" about a file last named in an export from a year ago, which
is exactly the orphan worth surfacing. One rule for all of it: an archived task is unread
by the same reading rule as a sealed directory, and drawing the line at sealed alone let
archived tasks go on hiding their targets.

## Paths written in code — the second kind of edge

A link is read back by relink. A path written into a script — `open("context/finances/rules.yaml")`,
`ROOT / "context" / "tasks"`, `Join-Path $RepoRoot 'context\tasks'` — was read back by
nothing, and it is the stronger dependency of the two: a dead link misleads whoever follows
it, a dead path in code **stops the tool** the next time it runs. So the graph reads those
paths too, as edges of type `path-reference`, from every `.py`, `.sh`, `.mjs` and `.ps1`
file git can see.

**This tool does not decide what a path is either.** The definition lives in
[`code_paths.py`](code_paths.py), beside the graph, the way the definition of a link lives
in relink — and the linter's check #27 reads the graph rather than a copy of it. In short:

- **a literal, never a comment** — and in Python never a docstring. Both describe the code;
  neither is something it opens;
- **in Python, a literal that *is* the path** — an error message naming the file to fix, a
  prompt, a regular expression matched against old transcripts are prose. Measured when this
  landed: 46 of 139 Python candidates were such prose, and the one among them that did not
  resolve was a sentence recording where a file used to live. In the other languages the
  word is the unit the language gives, and a word that is a path is a path;
- **never the prefix of a path the code builds** — a literal running into an f-string field,
  `%s`, `{}`, a shell variable, a `+` operand or a glob character. `state/pool-review/_review-`
  is not a file anybody meant to exist;
- **a path spelled from constant parts counts** — `a / "b" / "c"`, `os.path.join(x, "b", "c")`,
  `Path("b", "c")`. These are exactly the paths a search-and-replace over a move misses;
- **never the bare name of a root, never a hidden entry** — every script runs inside
  `context/`, and `.graph` or `.env` is where tooling keeps state;
- **never a test file.** A fixture builds a synthetic tree in a temporary directory, so its
  paths describe that tree: 368 of the candidates on this repository came from tests, and
  almost all of them named files that exist nowhere;
- **`context-graph: ignore` on a line takes it out** — the honest way out for a literal that
  only looks like a path, leaving a trace in the code instead of an exception in a config.

A path **resolves from the repository root first, then from each directory above the
script, nearest first** — the second half because that is how a script spells a base it is
not run from: `Path(__file__).parents[3] / "departments" / "_template.md"` names a file in
the tree the script ships in, which in a repository carrying a template in a subdirectory
is not the root. The target may be a **file of any kind or a directory**: most of what code
opens is YAML, CSV and JSON, and a script walking `departments/EXAMPLE_SALES/data` depends on the directory.

A path that does not resolve is a **dead path in code**, unless git ignores it — output the
script writes, a key file kept on one station. Code put down carries no edges and reports
nothing, like Markdown put down.

Three things follow, and each was a decision:

- **A file a script reads is not an orphan.** It is in use; calling it unreachable invites
  somebody to delete what a tool depends on.
- **`edges`, hubs and bridges stay about links.** Paths in code are counted beside them
  (`stats`, `map`, `report`), so the number beside the prompt means what it meant yesterday,
  and a script inside an entity reading its own data does not read as entanglement.
- **The session line names dead code paths only when there are some** — it is drawn every
  turn, so a zero would be width spent on nothing, and a dead path in code is the one count
  in it that means a tool will fail.

**Before a move, ask `links` about what is moving** — a directory answers with every
script naming it or anything inside it. After the move, the same question about the old
path answers with the scripts still naming it, and `lint` fails on them (check #27). What
reading cannot see is a path computed from data at run time (`root / name / "status.md"`
with `name` from a loop): `grep` for the parent directory's name is still the tool there.

## Nodes and sources are two different sets

A **node** is a knowledge file: something the graph answers about, and something that can
be reported as unreachable. Nodes come from `scan_roots`.

**Departments come from the layout, not from this config.** When the linter's config names
a task contract, the graph asks `tools/tasks/layout.py` — the module the linter expands its
own scopes with — where the entities are. The top-level directories holding departments
join `scan_roots`, and every department root, department `projects/` and folder-shaped
collection joins the entity scopes. Without that, a base that moved its knowledge into
`departments/` would find the graph still walking `context/` alone, and every moved file
would stop being a node with nothing reporting it. A file inside a project matches two
scopes, the department root and the department's `projects/`, and **the most specific one
names the entity**: a file in `departments/SALES/projects/ONBOARDING/` belongs to
`ONBOARDING`, not to `SALES`. A department's `_index.md` is exempt as an orphan the way a
scope's index is — it is the index of that department's projects.

**The company is one entity, not a scope.** When the task contract names `company`, its
directory joins `scan_roots` the same way and becomes an entity root of its own
(`entities`): a file anywhere in it belongs to the company, and its `status.md` and
`catalog.md` are exempt as anchors exactly like any entity's. Its projects and collections
are entities of their own, found through the layout the way a department's are — a file in
`company/projects/X` belongs to `X`, and the `_index.md` that lists them is exempt as an
orphan like a department's — while the company itself has no `_index.md` row to exempt.

A **source** is anything whose links count as a way of reaching a node, without being
knowledge itself — a rules file, a skill, a tooling document. A file reachable only from a
skill is reachable; calling it an orphan would simply be false.

**Sources are not configured.** They are exactly what relink scans, read git's way rather
than the index's: every `.md` git can see — tracked, or untracked and not ignored —
outside sealed material, minus templates and build output. A configured list of roots was
tried for one round and is the wrong shape — any such list is a guess at where links live,
and on a real base a carefully written one still missed 189 files relink reads: generated
analyses, editor configuration, presentation sources. Every gap in it is a place a dead
link hides from the graph while the linter reports it, which is the disagreement the
shared definition exists to rule out.

Nodes are found differently, because they answer a different question. The node list is
the **working tree** under `scan_roots`, not `git ls-files`: the index would make the
answer depend on what happens to be staged — a new file appearing the moment it was
staged, a deletion not yet staged keeping a file that is no longer on disk. The linter's
contract is that its result does not depend on the staging area, and a walk is the only
source of truth that honours both that and "the answer describes the working tree".

**Neither set is read from the index alone**, and for the same reason. `git ls-files`
answers about the index, so a file written and not yet added is missing from it and
appears the instant somebody runs `git add` — which would make `git add` the thing that
decides whether a new skill pointing into the base counts as reaching it. The source set
is therefore the union of what git tracks and what git calls *others* (untracked, not
ignored): a new file is in one of the two either way, so staging moves it between them
and changes no answer. Nodes reach the same end from the other side — the walk finds
them, and git is asked only what it ignores, and only about files it does not already
track. Membership in a git listing is not the test there, because it cannot be: 28 files
under a directory with a non-ASCII name came back from `ls-files` spelled in a different
encoding than the walk produced, and a node set defined as "what git listed" lost them
without a word.

The asymmetry that remains is in **reporting**, not in the sets: an untracked file can be
reported as an orphan but never as a dead link. Reachability is this tool's own question,
while the dead-link count is printed beside the linter's, and the linter reads relink,
which scans what git tracks. Two numbers for one fact is the failure being avoided; one
number that ignores a file nobody has committed is merely a narrower question.

## The orphan exemption

A file nothing links to is **not** reported as an orphan when it sits in a subtree that
indexes itself — a directory holding the `self_index_marker` file — and the search upwards
**stops at the entity root**. A scope-level index does not exempt anything: it lists
entities, not their internals.

That boundary is the whole rule. Measured three ways on a live base of 8 212 files:

| Where the index has to be | Exempts | Left to report |
|---|---|---|
| in the file's own directory | 2% | ~6 300 — useless |
| in any ancestor at all | 100% | ~30 — useless the other way |
| **in an ancestor below the entity root** | **~6 300** | **~170** |

Directories the linter already excludes from per-file cataloguing are exempt here too, for
the same reason: they are referenced as a folder, not file by file.

**The anchors are exempt as well** — each scope's own `self_index_marker` file, and the
linter's `structural_files` (`status.md`, `catalog.md`, `project.md`, …) lying **directly
in an entity root**. The Index Protocol reaches them by name, not by link, so a missing
inbound link says nothing about whether anyone can find them. Reported, they made about a
fifth of all orphans on the live base (40 of 184), and the only repair available was a row
of links added to `status.md` — the one file read in full on every entry, paying for a
fact the protocol already guarantees. The boundary is the entity root again: a
`catalog.md` or `README.md` further down is not where the protocol looks, so it still
needs a link from somewhere that is.

The report prints the number exempted next to the number reported, so that somebody
dropping an `_index.md` halfway up an entity — and silently exempting hundreds of files —
shows up as a jump rather than as silence.

## Configuration

Passed at invocation; the copy next to the script is a neutral default.

| Key | Meaning |
|---|---|
| `scan_roots` | where nodes are looked for — the directories the department layout keeps entities in are added to it |
| `state_dir` | where the graph, hash cache and report are written |
| `lint_config` | the linter config to borrow the scope and exemption rules from |
| `self_index_marker`, `exclude_dirs`, `entity_scopes`, `structural_files` | inline fallbacks, used only when `lint_config` cannot be read or does not declare the key |
| `entities` | entity roots that are not a scope's child, written inline; the company the task contract names is added to it from the layout |
| `thresholds.build_seconds` | how long a first build may be waited for |
| `thresholds.line_max_age_seconds` | how old the published graph may be before `stats --line` starts a rebuild behind it |

The exemption rule and the scope boundaries are **borrowed from the linter's config** in a
repository that runs one, rather than restated here — a second copy would drift the first
time somebody adds a directory to one of them, and the linter's orphan check has to report
exactly what `orphans` reports. A value there is read as configured: an explicitly empty
exclusion list means "exclude nothing", not "unset, use the fallback".

## Cost, and why nothing is committed

Measured on a base of 8 212 nodes, 456 further link sources and 10 256 edges:

| | Time |
|---|---|
| cold build (`--rebuild`) | **~8 s** |
| warm call (nothing changed) | **~2.5 s** |
| one file changed | ~2.5 s, one file re-extracted |
| paths in code, on top | cold +2.3 s of CPU (10.5 → 12.7 s), warm +0.4 s (4.6 → 5.0 s) — 394 code files, measured on a loaded station, so CPU time rather than wall clock |
| `stats --line` with a graph on disk | a file read |
| `stats --line` with nothing published | the build, or `build_seconds` — whichever comes first |

Recomputation is keyed on a **content hash**, not a modification time: a checkout can
restore an mtime, and a graph that believes a stale cache reports links that no longer
exist. What is cached per file is what that file alone determines — where each target
points. Whether the target *exists* is resolved fresh every run, because it depends on
other files, which change without changing this one.

The cache also carries a fingerprint of `relink.py`. The targets in it were extracted by
relink's rules, so those rules are part of what the cache depends on: change how a code
span is masked or a target resolved, and every unchanged file would otherwise keep serving
its old answer — a graph quietly disagreeing with the check that shares its definition.
The fingerprint turns that into a single full rebuild.

**`stats --line` never builds in the process that has to print it.** It is the one form on
a render path — a status line is drawn every turn — and the refresh behind every other
command walks and hashes the whole base whether or not anything changed: around three
seconds on eight thousand files, which would be three seconds of every render. So the line
reads what the last build published and hands any rebuilding to a **detached** process.
Every other command still refreshes before it answers, because none of them is drawn on a
timer.

`thresholds.line_max_age_seconds` is the whole of the trade. Inside that window the
published counts are the answer and nothing is started. Outside it the counts still go out
at once, labelled `rebuilding`, and the build runs for whoever asks next. The line is
therefore never older than one window plus one build, and never costs more than a file
read.

**The line never says `fresh`, not even inside the window.** That word is a claim about
the tree — the numbers were checked against the files and match — and only a command that
walked the files may make it. This one walks nothing by design, so it states the one thing
it can prove: when the counts were published (`published 12s ago`, `published 3m ago`).
The distinction is not pedantry. A link written just after a build is already dead in a
base whose line reads seconds old, and under the old wording that line was indistinguishable
from one that had actually checked. `stats` without `--line` still says `fresh`, because it
refreshed first and earned it.

Recency is not enough on its own either. A graph published a moment ago over a cache since
invalidated — by a version bump, by a changed `relink.py`, or by an edited config, whose
`scan_roots` and exemption rule move every count without touching one knowledge file — is
recent and wrong, so those cases are labelled `rebuilding` regardless of age.

`thresholds.build_seconds` is what is left: the budget for a call that finds **nothing**
published. It starts the build detached and waits, up to that number. Under it, the call
answers with real numbers. Over it, the line says the graph is not there yet and returns;
the build carries on, and the next call answers from what it published. A session hook
wired to this command therefore needs a timeout **above** that budget, or it gets killed
before it can print either answer. The wait also ends the moment the build's lock
disappears with nothing published — that is a build that failed, and sleeping out the rest
of the budget for it would turn one failure into a stall on every call until the lock went
stale.

Cold is not the same as empty. A cache thrown away for its version, its `relink.py`
fingerprint or the configuration it was built under leaves the previous `graph.json`
standing, and those counts are worth printing — they are simply known to be out of date,
and the rebuild just launched is the proof of it.
They go out immediately, labelled `rebuilding`, and the next call reads the new ones.
Nothing waits, and nothing claims a freshness it does not have.

Only one build runs at a time. The right to start one is claimed by creating a lock file
with `O_EXCL`, so the claim is atomic and a status line rendering every turn cannot
stampede a cold repository with one full build per render. The lock belongs to the build
that was launched holding it, and only that build releases it: an ordinary `map` or
`orphans` builds without one and must not free a detached build still running. A lock left
behind by a build that died — or by a spawn that never started — is reclaimed once it goes
stale, and a failed spawn drops it immediately rather than leaving every later call to
wait out the budget for nothing.

The file carries a **token** naming the build that holds it, and a release that finds
another token does nothing. Age alone cannot tell a dead build from a slow one, so a build
that outruns the stale threshold has its lock reclaimed from under it; releasing blindly,
it would then delete the lock of the build that replaced it and let a third start.
Checking the token and then unlinking would be two operations with that same reclaim able
to land between them, so the release **renames the file out of the way first** — under a
name carrying its own token, which exactly one caller can do — and reads it only then.
Ours: gone, which is what releasing means. Not ours: put back with `O_EXCL`, which cannot
overwrite whoever holds the lock by that point. The
detached build gives the lock back on **every** way out of its process — an unreadable
config or a `relink.py` that will not load owes it back exactly as much as a build that
finished, and leaving it standing would make every status line until the stale timeout
wait out the full budget for a build that was no longer running.

Not being serialised, two builds can finish in either order, and the slower one must not
lay its older view of the tree over the newer one — the file would then describe a tree
that no longer exists, and go on doing so until something rebuilt it. So every published
graph carries the moment its build **started**, and a publish yields to one that started
later. The hash cache needs no such guard: keyed by content, an entry written by either
build is valid for exactly the file it came from, and the worst an overwrite costs is
re-extracting a file whose entry went missing.

`report` writes the same bytes twice over an unchanged tree: when it was built and how
long that took live in `graph.json` and in `stats`, deliberately not in the report, so two
reports can be diffed against each other. The cache and the graph are written to a
temporary file and renamed over the target, because the waiting call is reading a file
another process is writing: a rename is atomic, and a half-written cache read as complete
would be a wrong answer that sticks.

**The state directory is never committed.** The graph is fully reproducible from files
that *are* in the repository, so history carries the cause rather than the effect — and a
committed state file would be a conflict factory in a repository worked on from several
sessions at once. Add `state_dir` to `.gitignore`; the template ships with it already
there.

The consequence, accepted on purpose: a fresh checkout has no graph until something builds
one, and a base falling apart leaves no trace in `git diff`. What compensates is that the
signal arrives where it matters — in the session line and in the linter's checks, at the
moment somebody is about to act on it.

## Tests

```bash
tools/py -m unittest tools/context-graph/test_graph.py
```

They cover what a run against a real base cannot show you: what the status line is allowed
to claim, who wins when two builds publish at once, and the two places where this tool and
the linter must answer a shared question identically — the orphan exemption and the
dead-link count. Paths in code have their own: one case per shape a real script carries,
and a repository built from nothing in which a file a script reads is moved — the graph has
to name the script before the move and report the dead path after it. Those are the failures that look like successes. A wrong label reads
exactly like a right one; a lost publish looks like a graph that is merely a little behind.

## When the agent reaches for the graph

Moved here from the rules core (`FOUNDATION.md` → *The link graph — what connects to this file*, first stage of the core's budget): the core keeps the rule in short form, with its reason; this section holds the rest.


Every index above answers **containment**: what is inside what. None answers **relation**:
what points at this file, and what it points at. That second question is the one a
cross-cutting task asks first, and until something reads the links back, an edge written
in prose dies silently the first time a file moves — on the machine that wrote it, nothing
reports it.

`tools/context-graph/` reads them back. Reach for it when:

| Question | Command |
|---|---|
| what depends on this file or directory — the scripts that read it included — before moving or rewriting it | `links <path>` |
| what does nothing point at — what is written and unreachable | `orphans` |
| which entities are actually entangled, and how much | `bridges` |
| where the mass sits: hubs, sizes, entities with no outside link | `map` |

Reach for it **before** a move, a rename or an archive pass, not after: the inbound list
is the blast radius, and it is cheap to read while the file is still where the links
expect it.

The graph reads paths written in scripts as well as links, so `links` answers for a YAML, CSV or JSON file and for a directory too; a path in code that no longer resolves stops the script that opens it, so the linter reports it as an ERROR, not a warning.

**The graph is never committed, and rebuilds itself.** Its state directory is ignored,
because the graph is fully reproducible from the files that *are* in the repository:
history then carries the cause and not the effect, and there is no state file for parallel
sessions to conflict over. Every command in the table above refreshes before it answers,
keyed on content hashes, so there is no build step to remember and no stale answer to
distrust — a fresh checkout simply has no graph until the first question is asked.

**The one-line form is the exception, and it says so itself.** A status line is drawn
every turn, and a refresh walks the whole base whether anything changed or not, so
`stats --line` answers from the **last published build** and names its age (`published 3m
ago`) rather than claiming to match the tree; past the age threshold in the config it
hands the rebuild to a background process and says `rebuilding`. Numbers beside the prompt
can therefore trail a file saved a minute ago — that is the price of not paying a full
walk per draw. Anything that has to be current is asked with a command from the table,
`stats` without `--line` included.

Scan scopes, the orphan exemption rule and the time budget are **not repeated here** —
they live in the tool's config, which is passed at invocation, and the exemption rule is
borrowed from the linter's config rather than restated. Commands and rules:
[`tools/context-graph/README.md`](README.md).

*Exception path:* the graph cannot answer — the tool fails, runs out of its time budget,
or the reference is prose it does not parse — before the move, search the repository for
the file's name with a script and treat every hit as inbound; say that the blast radius
came from a search, not from the graph.

## Wywołania grafu w tym repozytorium

Przeniesione z części firmowej reguł (`company/RULES.md`, sekcja *Session Hygiene (`/lint`, `/sa-close-session`)*, pierwszy etap budżetu rdzenia): w pliku wczytywanym zawsze zostaje skrót, a pełna treść leży tutaj.

Graf jawnych powiązań między plikami — czym jest i kiedy agent po niego sięga:
rdzeń (`FOUNDATION.md` → *The link graph*). Kod leży w fundamencie w korzeniu, konfigurację
dostaje naszą, jak linter:

```bash
tools/py tools/context-graph/graph.py map --config tools/context-graph/config.yaml
tools/py tools/context-graph/graph.py links <path> --config tools/context-graph/config.yaml
```

**Grafu się nie commituje i nie trzeba go budować** — `.graph/` w korzeniu repozytorium jest ignorowane,
a każde zapytanie samo dolicza pliki zmienione od ostatniego razu. Zakresy, regułę
zwolnienia sierot i próg czasu niesie konfiguracja, nie ten plik.
