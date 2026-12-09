# tools/inbox — one way in for raw material, taken in by a script

**Last updated:** 2026-12-05
**Review cycle:** when a command, a field of the register or a kind of material changes, and when the schedule of kinds of material takes over the kind list

A person drops files — whole folders too — into `inbox/` at the repository root, without knowing the repository's structure. Which entity the material belongs to is decided later, by the intake into knowledge, from what the material says. This tool is the deterministic half of that: it sees what came and when, counts a checksum, writes one line in the register of intakes, counts what waits for the heartbeat, and — after a person accepted the plan — moves the original to the one place the rules give it. It never reads what a file says.

Built in the task on the inbox at the repository root from the openspec change `inbox-w-korzeniu-repozytorium` (design points 1–8 and 10, specifications `root-inbox` and `event-log`), on the operator's decisions of 2026-10-09.

| Decision, by its meaning | What it fixes here |
|---|---|
| raw material in the inbox is outside git; the register of intakes is in git (decision 1 of 09.10) | the inbox's content is never staged; the register is the events ledger |
| the register is a pair of types of the events ledger, one file per session (decision 2) | `przyjecie` and `rozliczenie_przyjecia`, written only here, through `tools/events/append.py` |
| intake at session start in the background, on demand and as the first step of the intake into knowledge; no reminders — `signal` counts what waits (decision 4) | `intake --hook`, `intake`, `signal` |
| the original is kept as a reference; only duplicates of a kept file and technical copies go (decision 7) | `settle`, the kind list, `technical_copy_kind` in the events contract |
| pasted text goes through the inbox, its provenance in the intake (decision 8) | `paste` |
| a model names the kind, a script derives the rest | `settle --kind`, the threshold, `large_file`, the Git LFS rules |
| large files go where the placement rule set puts them — Git LFS first (12.10) | `settle` into the repository through Git LFS, `track`, `check-staged` in the pre-commit hook |
| a second pull of one meeting is a duplicate, though its export differs byte for byte (05.12.2026, after one meeting was analysed twice) | `spotkanie` on the intake from `paste --meeting`, `duplikat_ref` by meeting, `settle --original` for a transcript kept in the repository by another way |

**The inbox belongs to the checkout it lies in** — in practice the main working tree, which is where a person drops files. A session working in a separate worktree has its own `inbox/`, normally absent: its session-start intake runs nothing and its signal reports the inbox as absent. That is deliberate (decided while building, 2026-10-09): an intake from a worktree would write to that worktree's uncommitted ledger stream, which the main tree does not see, so the same file would be taken in twice, and a settlement there could not find the intake made in the main tree. The store of raw material, by contrast, is one per station (below), because it is found by a checksum, not by a ledger read.

## Commands

```bash
tools/py tools/inbox/inbox.py intake                        # take in what waits; idempotent
tools/py tools/inbox/inbox.py intake --background           # the same in a detached process; returns at once
tools/py tools/inbox/inbox.py intake --hook                 # the SessionStart hook: session id from the payload on stdin
tools/py tools/inbox/inbox.py intake --file inbox/x.ogg --source komunikator --channel whatsapp --sender bob
tools/py tools/inbox/inbox.py signal                        # what waits, as JSON
tools/py tools/inbox/inbox.py list --json                   # the input of the intake into knowledge
tools/py tools/inbox/inbox.py settle "Rozmowa.md" --kind transcript --to departments/EXAMPLE_DEPARTMENT/projects/X/archive/2026-10-09_rozmowa.md --entities departments/EXAMPLE_DEPARTMENT/projects/X --by alice
tools/py tools/inbox/inbox.py settle nagranie.m4a --kind recording --to departments/EXAMPLE_DEPARTMENT/projects/X/archive/2026-10-13_nagranie.m4a --entities departments/EXAMPLE_DEPARTMENT/projects/X --by alice --dry-run
tools/py tools/inbox/inbox.py paste --by alice --source "podsumowanie rozmowy z kontrahentem z poniedziałku" < notatka.txt
tools/py tools/inbox/inbox.py paste --by alice --source "…" --meeting claude-meetings:<meeting-id> < transkrypt.md
tools/py tools/inbox/inbox.py settle "2026-12-04-wklejka-x.md" --kind duplicate --original company/meetings/2026-12-04-x-transkrypt.md --entities company --by alice
tools/py tools/inbox/inbox.py source przyjecie:EV-20261009T101500.000Z-alice-k3x9
tools/py tools/inbox/inbox.py migrate --dry-run
tools/py tools/inbox/inbox.py track data/sedzia/runs/porownanie-01.json   # the Git LFS line for one path
tools/py tools/inbox/inbox.py check-staged                     # the pre-commit hook's check (block 21)
```

`--root` (before or after the command) names another repository root; the default is the one this file lies in.

| Command | Exit codes |
|---|---|
| `intake` | 0 done, nothing new, no `inbox/`, or another intake holds the lock (one sentence); 1 the ledger refused or could not be written; 2 wrong usage |
| `signal`, `list` | 0; 1 only when the configuration cannot be read |
| `settle` | 0 settled (or, with `--dry-run`, would be); 1 refused with a named reason — the file stays — or failed and undone; 2 wrong usage |
| `paste` | 0 written and taken in; 1 refused, with nothing left behind; 2 wrong usage |
| `source` | 0 the original is on this station (its path printed); 1 cannot be resolved; 3 it lies on another station, named, nothing opened |
| `migrate` | 0; 1 a move failed (the rest is reported) |
| `track` | 0 the line written, or the path already goes through Git LFS; 1 refused with a named reason, nothing written |
| `check-staged` | 0 nothing to stop, in silence; 1 a staged file to fix, each named with its fix on stderr; 2 could not judge |

**`intake`** walks `inbox/` with its folders, skipping the `README.md` at its root, hidden files and folders (a leading dot, or the Windows hidden or system attribute) and placeholders of a file still being written (`skip` in `config.yaml`), and leaves a file modified in the last `quiet_seconds` for the next run. For every file whose pair of path and checksum has no unsettled intake on this station it writes one `przyjecie`: `plik`, `suma` (SHA-256 counted in chunks), `bajty`, `wrzucony` (the modification time), `zrodlo: plik`. A file that has not changed since its intake — same path, size and modification time — is not hashed again. A checksum already taken in under another path, or already settled, gives an intake with `duplikat_ref` pointing at the first intake of it; two identical new files in one run make the second point at the first. **A meeting already taken in does the same**: an intake whose provenance names a meeting (`spotkanie`, `<tool>:<meeting id>` — `paste --meeting`, which the transcript script passes) points through `duplikat_ref` at the first intake of that meeting, on any station, settled or not — an intake written before the field counts by the fixed description the transcript script gave it (`<tool> · spotkanie <id> · …`). Two exports of one meeting differ byte for byte, so the checksum alone let the second pull through (the partners' review of 4.12.2026, pulled by one partner after the other had analysed it). The intake never reads the file for this, and never searches the repository: a transcript that came into the repository by another way is named at settlement (`--original`, below). Nothing is opened beyond counting the checksum, nothing is moved or deleted, and a second run on the same state writes nothing. One intake runs at a time per checkout: the lock is a file in the station's state directory, taken over when older than an hour.

**`intake --hook`** is for the SessionStart hook: it reads the hook's payload from stdin for the session id, starts the intake in a detached process when `inbox/` exists, and returns at once with no output and exit 0 whatever happens. The detached process is `pythonw.exe` with `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP` on Windows, and a new session elsewhere; what it starts in turn (`append.py`) runs under the console interpreter with `CREATE_NO_WINDOW`, so no window flashes. It writes into the stream of the session from the payload (`--stream`, and `CLAUDE_CODE_SESSION_ID` for `append.py`'s `sesja`). Its summary goes to `intake.log` in the station's state directory (the last 200 lines). `intake --background` does the same from a terminal, with the session this runs in, if any.

**`intake --file`** takes in one file already lying in the inbox, with its provenance: `--source`, `--channel`, `--sender`. It is the contract of a transport adapter that receives material (the task on receiving material from a messenger): the adapter writes the file into `inbox/` and calls this; a sender outside the people registry is refused by the ledger, and the adapter names the case in its result. It waits up to a minute for a running intake rather than leave the file to one that would record no provenance.

**`signal`** prints what waits as JSON and writes nothing:

```json
{"value": 2,
 "details": {"station": "windows-alice", "not_taken": 1, "oldest_days": 5, "megabytes": 0.4,
             "other_stations_unsettled": 1, "other_stations": "macbook-bob 1", "inbox": "present"},
 "items": [{"name": "stary.md", "days": 5, "taken": true, "megabytes": 0.0}, …]}
```

`value` is the files lying in `inbox/` on this station's disk, by the same skip rules as the intake; `not_taken` those with no intake of this station matched by path and size (no checksum is counted here); `oldest_days` from the modification time; `other_stations_unsettled` the intakes of other stations no settlement points at, by station in `other_stations`. With no `inbox/`, `value` is 0 and `inbox` is `absent`.

**`list --json`** is the first input of the intake into knowledge, which takes its list from here and not from the folder:

```json
{"station": "windows-alice", "inbox": "…/inbox", "present": true, "threshold_mb": 10.0,
 "files": [{"file": "Rozmowa.md", "bytes": 2048, "days": 3, "over_threshold": false,
            "intake": {"id": "EV-…", "plik": "Rozmowa.md", "suma": "sha256:…", "bajty": 2048, "duplikat_ref": null,
                       "pochodzi_z": null, "zrodlo": "plik", "wrzucony": "…", "nadawca": null, "kanal": null,
                       "opis": null, "spotkanie": null, "stacja": "windows-alice", "days": 3}}],
 "gone": [ …this station's unsettled intakes whose file is no longer in the inbox… ],
 "elsewhere": [ …unsettled intakes of other stations, same shape… ],
 "kinds": [ …the kind list, as in config.yaml… ]}
```

A file with `"intake": null` has not been taken in yet — run `intake` first.

**`settle FILE --kind K [--to PATH] --entities E [E …] --by P`** is run after a person accepted the plan — the whole plan or this file, in the mode they chose. The model names the kind; the script derives the rest:

- the kind is deleted (`fate: deleted`) — a technical copy, or a duplicate, which needs `duplikat_ref` on its intake: `usuniety`;
- a duplicate whose intake carries no `duplikat_ref`, of a file kept in the repository that came by another way than this inbox — a transcript another person committed — is deleted only with `--original PATH` naming that file, and only when the script finds that git tracks it and that it holds the same content, or that its header names the meeting the intake records: the front matter's `meeting_source` with `meeting_id` (the analysis of a meeting writes them, `company/meetings/README.md` in this repository) or the line `Źródło: <tool>, spotkanie <id>` the transcript script writes. The settlement records the path as `duplikat_pliku`, and `zrodla:` names it. This is the one place the tool reads a file's words — the header of a file already kept in the repository, never the material in the inbox; the rule holds: only a duplicate of a kept file goes;
- the file is a large one — its kind is large at any size (`large_file` — recordings and video), it carries an extension of such a kind whatever kind the plan named, or it is above `size_threshold_mb` — and Git LFS is switched on (a Git LFS rule in the root `.gitattributes`): `w-repozytorium`, at the free path `--to` names, with its content in Git LFS (*Large files*, below);
- a large file where Git LFS is not switched on: `w-magazynie-stacji`, as `surowiec/<sha256>.<ext>`; content already there is not stored twice;
- otherwise `w-repozytorium`, at the free path `--to` names (relative to the root; not inside `inbox/`, `.git/` or `events/`).

It refuses, and the file stays, for a kind off the list, a taken or missing `--to` where the original is kept in the repository, an `--original` that is missing, untracked, inside `inbox/` or `events/`, or neither the same content nor the same meeting (and `--original` on a kind that is not deleted), a file with no intake on this station, an entity folder that does not exist, anything the ledger would refuse (`--by` off the people registry, say), and the refusals of a large file named under *Large files*. The order is safe: everything is counted and the entry is checked against the ledger first, then the Git LFS line a large file needs is written and checked, then the file moves (a deletion is first moved aside into the hidden `inbox/.rozliczanie/`), then the entry is written — and when a later step fails the earlier ones are undone and said. Folders a dropped folder leaves empty go too. The output ends with `zrodla:` — what the note made from the material carries in its header: the repository path, or `przyjecie:<id>` for the store (for a deleted duplicate, its original's intake). `--to` where the original does not stay in the repository is ignored, and the output says so. `--dry-run` says what would happen; `--json` prints the result as JSON.

**`paste --by P --source "…" [--sender P] [--slug S] [--meeting TOOL:ID]`** writes the text on stdin, byte for byte, as `inbox/<YYYY-MM-DD>-wklejka-<slug>.md` (the slug from `--slug`, else the first line; a number when the name is taken) and takes it in at once with `zrodlo: wklejka`, `opis` from `--source` (one line), `nadawca` from `--sender`, `spotkanie` from `--meeting` (refused unless it has the shape `<tool>:<id>`), and the person who pasted as the entry's writer. The file carries no header: provenance has one home, the intake. A refusal — a description of more than one line, a sender or a `--by` off the people registry, empty input — leaves nothing behind.

**`source REF`** resolves a note's `zrodla`: a repository path, read from the repository root — the way `settle` prints it and `tools/tasks/relink.py --retarget` writes it — whether it exists; `przyjecie:<id>` — settled into the repository: its `dokad`; into this station's store: the file there; into another station's store: that station's name, and nothing is opened; deleted as a duplicate: the original, through `duplikat_ref`, or the file kept in the repository the settlement names (`duplikat_pliku`); not settled: where it waits.

**`migrate [--dry-run]`** moves the entities' own inboxes into the root one. Entities come from the entity layout module (`tools/tasks/layout.py` with `tools/tasks/schema.yaml`); only `<ENTITY>/inbox/` directly under an entity is touched, never `archive/inbox/`. An inbox holding nothing but hidden files (a `.gitkeep`) is removed; from any other, every item moves to `inbox/` at the root — on a name already taken, with the entity's name in front, numbered if that is taken too, never over another file — and the folder is removed. `--dry-run` prints the same list and changes nothing; each line says when what it touches is tracked in git, because then the commit that follows carries the deletion.

## A folder of the person's computer — `copy_in.py`

A folder outside the repository that a person consented to — the onboarding's import of knowledge from their computer ([`skills/sa-onboarding/import-from-computer.md`](../../skills/sa-onboarding/import-from-computer.md)), or a folder pointed at in an intake into knowledge — comes into `inbox/` through a script of its own, which leaves the secrets out before anything is copied:

```bash
tools/py tools/inbox/copy_in.py scan "C:/Users/alice/old system" --skip Private           # what would come in, what stays out
tools/py tools/inbox/copy_in.py copy "C:/Users/alice/old system" --into old-system --skip Private          # the plan
tools/py tools/inbox/copy_in.py copy "C:/Users/alice/old system" --into old-system --skip Private --write  # the copy
```

**`scan FOLDER`** walks the folder, never following a link, and sorts every file. Left out, in this order: what the person left out (`--skip`, a subfolder or a file, repeatable); a link or a Windows junction (told by the entry's reparse tag, so on every Python, and a OneDrive placeholder, which carries another tag, is walked as a folder); this repository — the checkout and its main working tree — when it lies inside the folder; a folder of secrets (`.ssh`, `.gnupg`, `.aws`, `.azure`, `.kube`, `.docker`, the folders of password managers); a technical folder (`.git`, `node_modules`, `__pycache__`, virtual environments, caches); any other hidden folder; then, file by file, a secret by its name (`.env` and its variants, SSH and TLS keys, password stores such as `.kdbx` and `.1pux`, `credentials`, names with `secret`, `password`, `hasło` or `token`, service-account files, Terraform state); a hidden file; a placeholder of a file still being written (the `skip` lists of [`config.yaml`](config.yaml)); a file above `size_threshold_mb`, named only; and a text file whose first 2 MB match a content rule — a private key block, an AWS, AI-provider, GitHub, Slack, Google or Stripe key, or a secret word assigned a long value. A folder the system will not let the script list, a file it cannot stat or open, is named as unreadable and never copied unchecked — `os.walk` alone would skip such a folder in silence, and on macOS it is the usual sign that the app lacks access to files and folders. Everything else is to copy. A binary file (a NUL byte in its first 8 KiB) is not looked into, so a key inside a PDF or an Office file is not caught — the rules lean wide on what they can see, and a false alarm only leaves a file out, which the person can bring in on their own. The output names files, their class and, for a secret, the rule that matched; it never prints what a file holds. A folder that is missing, or lies inside the repository, is refused (exit 1). The rules are constants at the top of the script — a deployment that needs another one changes the code, with a test.

**`copy FOLDER --into NAME`** prints the same sorting and where the copy would go; with `--write` it copies the files to copy into `inbox/NAME/`, keeping their folders and modification times, and takes the copies in at once with `zrodlo: wskazany` and the description `--note` gives (the folder's name by default) — the inbox tool's own intake, under its lock. It **creates `inbox/` when it is missing** and refuses (exit 1, nothing copied, the plan too): when git would not ignore any one of the copies — every path is checked in one `git check-ignore` call, because a rule such as `!*.pdf` lets a single probe pass while a PDF would show as a change to commit; when `inbox/` or `inbox/NAME` is a link or a junction, since a copy would land wherever it points; and a `NAME` that is not one plain folder name. A link met deeper inside `inbox/NAME/` is never written through: the files under it are named as not copied and the rest is copied. It never overwrites: a file already there with the same content is counted as copied by an earlier run, one with other content is named and left (exit 1, the rest copied). The originals are never changed, moved or deleted.

## The register of intakes

Two types of the events ledger, in `tools/events/schema.yaml`; their fields, the rule that an original is kept and the cross-entry checks are in [`tools/events/README.md`](../events/README.md) → *Inbox intakes*. This tool is their only writer, always through `append.py`. A file lying on one station is seen on another as an intake with that station's name (`stacja`, which `append.py` fills from the station's identity file) and is taken into knowledge by the person at the station where it lies.

The stream is the session that ran the tool — the hook's payload, else `$CLAUDE_CODE_SESSION_ID`; with neither, `append.py` gives the run a stream of its own, as for any automaton. A session's stream goes into git with its commit; an automaton's stream is not staged by any hook and stays on the station until somebody commits it.

## The store of raw material

`surowiec/` in the station's state directory (`tools/state/patch.py` → `state_dir`, `$AGENT_STATE_DIR` when set), taken from the **main** working tree (`tools/scheduler/checkout.py`), so every worktree of a session on this station sees one store — as the station's identity file is read from the main tree. A file is named by its checksum and extension, so its intake is enough to find it and a duplicate takes no second place. The store has no backup: it goes with the station's disk; the register keeps that the file was there, its checksum and its station, and the note keeps what was taken out of it.

**A decision of 2026-10-12 changes the earlier rule on large files in this part.** Where recordings, video and files above `size_threshold_mb` go is a setting of the placement rule set, not of this tool: the foundation prefers Git LFS — the file lies in the repository and GitHub keeps its copy — and a company or a department may name another place in its own rule set (the row on large files in [`placement.yaml`](../../placement.yaml)). Git LFS is switched on in this repository since 2026-10-13 (the task on Git LFS and the place of large files), and since then `settle` puts a large file into the repository (*Large files*, below; the task on settling them so). The store keeps what was settled into it before — `source` still finds it — and stays the place of large files in a repository whose root `.gitattributes` holds no Git LFS rule.

## Large files

A large file is a recording or a video at any size, or any file above `size_threshold_mb`. Where Git LFS is switched on, `settle` keeps it in the repository at the path `--to` names — the place its kind's row gives (`miejsce` in [`config.yaml`](config.yaml)), `archive/` of the entity for a recording — and git keeps its content in Git LFS. The row on large files of the placement rule set is prose for a person; what it says is executed by git's own files, so the script asks git rather than read the prose:

- **The Git LFS rules of the root `.gitattributes`.** A recording or a video is covered by its extension's pattern. A file above the threshold has no pattern — size cannot be said by an attribute — so `settle` writes a line for its path into the Git LFS block, right after the last Git LFS rule and ahead of the lines that take a folder out of Git LFS: the line `git lfs track --filename` would write, its glob characters escaped. It checks with git that the line puts the path into Git LFS, and puts the file back when it does not. The output then says to commit `.gitattributes` (scope `repo`) first and the file after it: a station that checks out a commit holding the file without the line gets the pointer's text, not the file.
- **A folder taken out of Git LFS.** A department that keeps large files elsewhere writes `<folder>/** !filter …` at the end of the block and ignores the files in its folder's `.gitignore`. git answers `unspecified` both for such a path and for a path no rule names, so the script asks with a global attributes file that sets a probe filter on every path at the lowest precedence: the probe comes back only where no rule of the repository touches the path. A target in such a folder, or one git ignores, is refused — the file stays, and the department's row says where it goes.
- **This station.** Without a Git LFS filter git stores the file as a plain blob without a word, so `settle` refuses on a station with no `filter.lfs` or no `git-lfs`, naming the install.

**`track PATH`** writes the same line for one repository path, outside an intake — the fix the pre-commit hook names for a staged file above the threshold. A path already in Git LFS is left as it is; a folder taken out of Git LFS is refused.

**`check-staged`** is the pre-commit hook's check (block 21 of `tools/hooks/pre-commit`, in the list of checks that may halt a commit). It reads what the commit holds — the staged blobs and the index's `.gitattributes` — and stops the commit on a staged file whose content should go through Git LFS and does not: a plain blob above the threshold, a plain blob under a Git LFS rule (a station with no Git LFS filter), or a Git LFS pointer no rule of the commit covers. Each file comes with its fix: `track` and `git add --renormalize`; installing git-lfs; committing `.gitattributes`; or, in a folder taken out of Git LFS, `git rm --cached`. A file renamed with its content unchanged passes — its blob is in the history already — and nothing stops while the commit holds no Git LFS rule. A check that cannot judge (exit 2) is a warning; the commit proceeds.

## The kind list

`kinds` in [`config.yaml`](config.yaml): an id (kebab-case), a name, a hint for recognising it, the usual extensions, `fate` (`kept` or `deleted`), `large_file` for recordings and video (until 2026-10-13 `zawsze_magazyn`, which `load_config` now refuses by name), `duplicate` for the duplicate, and the place a kept original goes — as a pointer to the rule that already says where (the raw-material step of the intake skill, the meeting notes' convention, the core's *Communication Files*), never as a new home of "where what lies". There is no default kind: material no row fits goes to the person as a question about what should happen to it. The list is a transitional home: when the task on placement rules and coverage analysis builds the schedule of kinds of material as data, `fate` and the place become its fields and this list goes.

The kind deleted with no duplicate behind it is not named here but in the events contract (`technical_copy_kind`), so the rule that originals are kept stays with the ledger when the list moves; `load_config` refuses a list in which any other kind is deleted, `duplicate` is set on a kept kind, or `large_file` on a deleted one.

**The ids are English since 23.10.2026** (the fourth round of English names): `transcript`, `message`, `external-document`, `recording`, `data-export`, `image-input`, `image-info`, `note`, `topic-drop`, `technical-copy` and `duplicate` — before: `transkrypt`, `wiadomosc`, `dokument-zewnetrzny`, `nagranie`, `eksport-danych`, `obraz-wsad`, `obraz-informacja`, `notatka`, `wrzutka-tematu`, `kopia-techniczna`, `duplikat`. The tool, `technical_copy_kind` and the kind lists read and write the new ids alone, and nothing maps the old ones: `--kind transkrypt` is a kind off the list. The ledger is not rewritten — the settlements written before (`rodzaj: transkrypt` in five of them) keep the old value, which `source REF` prints as it stands ("deleted as …" shows it for a deleted original, and no settlement of an old technical copy or duplicate is on record); a list of kinds a repository kept in the old ids is moved by `migruj_rytmy_inbox.py` (a migration of the licensor's repository).

## What the tool does not do

- **It never reads what a file says** — only its bytes for the checksum. Which entity, what facts, which kind: that is the intake into knowledge, with a person's accept. The meeting a transcript records comes with the provenance (`--meeting`), not from the file; the one exception is the header of a file already kept in the repository that `settle --original` names.
- **No reminders.** What waits is counted by `signal`; when it came is the file's modification time. Whether a rhythm is needed is the measurement's question, two weeks after `inbox/` opens (the change's *Pomiar*).
- **No moving without a settlement.** An intake moves and deletes nothing; a file leaves the inbox only through `settle`, after a person's accept.
- **It does not set up `inbox/`** — its README and the `.gitignore` entry are the last step of the change; `paste`, `migrate` and `copy_in.py copy --write` create the bare folder only when they have a file to put there. And it backs up nothing.
- **It does not receive from a messenger or transcribe** — that is the adapter's task; `intake --file` is the contract it calls.

## Tests

```bash
tools/py -m unittest discover -s tools/inbox/tests -v
```

77 cases, each in a throwaway repository root of its own (git, a station identity file, a task contract, its own `events/`, `inbox/` and `$AGENT_STATE_DIR`) — nothing reaches the real ledger, inbox or store: names with spaces and Polish letters and a folder dropped whole; what is skipped; idempotence, also after a changed modification time; a duplicate by checksum, in one run and after a settlement; no `inbox/`; one intake at a time and a stale lock; a file still being written; a messenger adapter's file with its provenance and a sender off the registry; the background run and the hook's session; the transcript kept in the repository; where Git LFS is not switched on, a recording and a file above the threshold in the store, content stored once; where it is (a Git LFS filter of the sandbox's own), a recording into the repository through its pattern, a file above the threshold with a line for its path — glob characters escaped, the line ends of the file kept — and the refusals of a missing target, a folder taken out of Git LFS, an ignored target and a station without git-lfs, a failed write taking the line back, the dry run naming the line; `track`; `check-staged` on a plain blob above the threshold (and the fix it names, run), a plain blob under a rule from a station without git-lfs, a pointer whose rule the commit lacks, a folder taken out of Git LFS, a rename with the content unchanged, a repository before Git LFS and a commit with no parent; every refusal of `settle` (no intake, a kind off the list, a taken or missing or outside target, a person off the registry, a duplicate that is none) leaving the file and the ledger as they were; a failed write undone; `--dry-run`; the signal on an empty inbox and with a file waiting on another station; the list; `source` for a path, this station's store, another station and a deleted duplicate; `paste` verbatim with its provenance and its refusals; `migrate --dry-run` and a migration that never overwrites; the shipped kind list, and the old name of the large-file flag refused; a second pull of one meeting (2026-12-05): a duplicate of the first intake of the meeting, an older intake known by the transcript script's description, a transcript kept in the repository by another way named with `--original` — by its front matter or by the transcript script's `Źródło:` line — and settled as `duplikat_pliku`, which `source` follows, the refusals of an original that is missing, untracked, inside the inbox, outside the repository or of another meeting, `--original` on a kind that is not deleted, a kept file with the same content and no meeting, and a malformed `--meeting` leaving nothing behind.

`test_copy_in.py` (14 cases) builds the same sandbox and, beside it, a made-up folder of a person's old files — offers, notes, a password store, keys, `.env` files, dependencies, a repository inside: what is copied and what stays out, by class and rule; a secret named by its rule and never by its content; a large file; what the person left out; a folder that cannot be listed and a file that cannot be opened, named and not copied; a folder inside the repository refused and the repository inside the folder left out; the plan writing nothing; the copy creating `inbox/`, copying only knowledge and taking it in as pointed at; a second copy bringing nothing twice; another file under the same name never overwritten; an inbox git does not ignore refused; a name inside the inbox that is not one plain folder refused.

`test_copy_in_links.py` (4 cases) adds the edges: a linked folder inside the person's folder (a junction on Windows, a symlink elsewhere) left out and told as a junction without `Path.is_junction`; a link at `inbox/NAME` refused with nothing written where it points; a link deeper in the target never written through while the rest is copied; and a `.gitignore` that ignores the probe but not one of the copies refusing the whole copy, in the plan and with `--write`.

## Where raw material lands, the scratch folder and the `zrodla` link

Moved here from the rules core (`FOUNDATION.md` → *Entity Context Management*, first stage of the core's budget); the core keeps one line on each.

**Material enters through one place: `inbox/` at the repository root.** A person drops a file there — a whole folder too — without knowing where it belongs, and its contents stay outside git. A script takes each file in (`tools/inbox/`): what came, when, its checksum, one entry in the events ledger; the heartbeat counts what waits. Taking it into an entity's knowledge (the `sa-ingest` skill) routes it by what it says, on the person's approval of a plan, and settles the original as a reference — in the entity's `archive/` or `communication/`, or, for a recording or a file above the size threshold, in the station's store of raw material outside the repository. Only a duplicate of a kept file and a technical copy are removed. No entity keeps an `inbox/` of its own.

**A person drafts in one place too: the scratch folder at the repository root** — `scratch/` unless the deployment gives it a name in its own language (`scratch.dir` in the configuration). Its contents stay outside git, like the inbox's, and it has no gates: the person and the agent both write there, and nobody asks. The agent does not read a file there until the person points at it — volume control, not a ban — and learns what is new there by name only, on demand and when the person returns after a break. A finished file goes to `inbox/`, or the person names it to the agent; the folder keeps no history, so what has to last leaves it.

**One way in without being asked: the `zrodla` link.** A `data/` file made from raw material names its originals in its front matter, under `zrodla` — a repository path, or `przyjecie:<id>` for an original kept in the station's store (`tools/py tools/inbox/inbox.py source <link>` says where that one lies, and on which station). When the note does not answer the question, open the original that link names, and say in your answer that the answer came from the original. That is following one reference, not browsing: the folder stays unread.
