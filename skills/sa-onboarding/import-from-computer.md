---
description: "The onboarding's step of importing knowledge from the person's computer — a consent for each folder, the secrets left out by a script, the copy into the inbox and the intake into knowledge through /sa-ingest. Open when SKILL.md's Step 4 reaches the import, or /sa-onboarding import is called with a folder."
updated: 2026-11-15
review: "after the first runs at a station of each system (Windows, macOS) — what the person had to do by hand, which files the secret rules left out wrongly or let through"
---

# Knowledge from the person's computer — the import step

What a company knows often lives in folders on the computer of the person going through onboarding: offers, notes, process descriptions, the folder of an agent system they used before. Left as "drop it into the inbox later", it stays where it is, and the system starts without it. So the onboarding offers to bring it in, in the same run, and does the mechanical part itself — but only from the folders the person names, one consent for each, with the secrets left out by a script before anything is copied, and through the one way in the repository has for raw material: `inbox/` and the intake into knowledge (`sa-ingest`).

[`SKILL.md`](SKILL.md) says when this step comes (Step 4, *After the blocks*); this file says how it goes.

## 1 · Which folders — the person names them, one consent for each

Ask in plain words whether the computer holds folders with the company's knowledge or with their own work knowledge — offers, notes, descriptions of how things are done, material about customers, the folder of an earlier agent system — and which of them the system may look through. The person names them: a path, or the folder added to the session or dragged into the conversation. **Do not look for candidates yourself** — no listing of the home folder, no search of the disk: a folder the person did not name is not the system's to see, its names included.

**Each folder gets its own consent, in the person's words, before anything in it is read** — the script's listing included. Say plainly, once, what the consent covers, because it is more than "you may look":

- what is in the folder will pass through the AI model of this conversation — its provider sees what the agent reads, as with everything said here;
- what is copied lands in the repository's inbox, on this computer, outside version control;
- what is kept after the intake goes into the repository — notes, and the originals kept as references — and **everyone who works in the repository sees it once the changes reach the team**; something private is left out now, or later from the plan of the intake;
- the person may let the system process what the folder holds — for data about people outside the organisation, the consents of block 4 apply (SKILL.md, Step 4, *Consents come before data about third parties*): say what is missing, propose how to get there and the task for it, and go on.

A subfolder or a file the person leaves out ("all of it except `Prywatne`") is left out by the script, not by your care (`--skip`, below). Record each consent at once in the run's notebook (SKILL.md, *State*): the folder's name — not its full path, which carries the name of the account — the day, and the person's words as written. A folder with no consent is not read; a "no" ends the step, with one notebook line, and no task: not importing is an answer.

This consent is not the yes of *How to run the conversation*, point 5: that point is about acts of class 4 and 5. This is the person's permission to read their files, asked for each folder, because nothing outside the repository is the system's to read.

## 2 · What would come in — the script answers, not the agent

```bash
tools/py tools/inbox/copy_in.py scan "<folder>" [--skip "<subfolder or file>" …]
```

It walks the folder and sorts every file: **to copy**, or **left out**, each left-out one with its class and, for a secret, the rule that matched — a secret by its name (`.env`, keys, password stores, credentials, tokens), a folder of secrets (`.ssh`, `.aws`, a password manager's), a small text file whose content looks like a key or a token; technical folders and files (version control, dependencies, caches, placeholders of a file being written); this repository, when it lies inside the folder; hidden files; links, not followed; files above the inbox's size threshold, named only; what the person left out. It reads names and sizes, and the content of small text files only to look for a secret, here on the computer; it prints names, never what a file says. The full sorting, the rules and the exit codes: [`tools/inbox/README.md`](../../tools/inbox/README.md) → *A folder of the person's computer*.

**Open nothing of the folder in this step** — the script decides what may come in, and a file it left out as a secret is never opened, not even to check whether the script was right.

Tell the person in their words what the script found, its numbers copied as printed: how many files would come in and how large they are, by the top folders; which files stay out as secrets, by name, so they see their keys and passwords stay where they are; the large files by name. A large file the person wants is brought in on its own later (`sa-ingest`, a file pointed at). A file left out as a secret that the person says is none stays out all the same: the person may copy it into the inbox themselves, once they have checked it holds no secret — the agent does not.

## 3 · The copy into the inbox

```bash
tools/py tools/inbox/copy_in.py copy "<folder>" --into <name> [--skip …] [--note "<where it comes from, in the person's words>"]
tools/py tools/inbox/copy_in.py copy "<folder>" --into <name> [--skip …] [--note "…"] --write
```

The first prints the plan, the second copies: the files to copy go to `inbox/<name>/` with their folders, and each copy is taken in at once as pointed at (`zrodlo: wskazany`), with the note as its description. The script **creates `inbox/` when it is missing**, **refuses when git does not ignore it** (a copy would show as changes to commit and reach the team), never overwrites another file under the same name, and on a second run copies only what is not there yet. The originals stay where they are; nothing in the person's folder changes. `<name>` is one plain folder name — the folder's own, in lower-case letters without accents, is usually right.

Run it right after the scan, with no further question: the folder's consent covers it, and the copy stays on this computer, outside version control. Say in one sentence what was copied, the numbers as printed.

## 4 · Into knowledge — `sa-ingest`, the person approves its plan

Run the intake into knowledge on the copy: [`sa-ingest`](../sa-ingest/SKILL.md), with the folder's name as the hint. Its own steps hold — the person chooses how they approve, the plan before any write, the originals settled by the inbox tool — and three things this step adds:

- **Other files waiting in the inbox** — the list of the inbox tool shows files outside `inbox/<name>/`: say that they wait for a run of their own, and take only the copy's files into the plan; what the person does not approve stays in the inbox untouched (`sa-ingest`, *Edge cases*).
- **A large copy is read in sections.** Above about forty text files or two megabytes of text, divide the copy into sections — a subfolder, or a group of small ones, within those bounds — and give each to a subagent, at most four at a time, with the section's files, the placement rule set's homes and the format of its report: what the section is, what each file or group is (kind, date, value for the system, whether it holds data about third parties or private matters) and where it would go. The main agent reads the reports, not the files, and builds the plan from **packages** — one kind from one place to one home — which the person approves package by package. The map and the reports are working notes: they go to the scratch folder at the repository root (`scratch/`) under `import/<name>/`, after `git check-ignore` has confirmed it lies outside git; a scratch folder git does not ignore stops this point until the person decides where the notes go.
- **The configuration of an earlier agent system** — its rule files, skills, agents, commands, hooks and settings — is not knowledge to copy as it is: describe what it did as processes, to be rebuilt later in this system (point 5); its settings and hooks are not copied anywhere.

Before the person's yes to the plan, say once who will see what it keeps (point 1): the notes and the kept originals go into the repository, and the team sees them after the exchange of changes.

## 5 · The person and their processes — homes from the placement rule set

From what came in, draft two things the system uses from the first day:

- **a sketch of the person** — what they do, for whom, how they like to work with the agent — the context a later session needs about the person it works with;
- **a sketch of the processes** the material shows — what is done, in what order, with which tools, who takes part — including what an earlier agent system did (point 4).

Their homes come from the placement rule set, as every home in onboarding does (SKILL.md, Step 4): `tools/py tools/placement/placement.py where <path>` before the first write, and where no kind fits, the nearest kind and its row written in the same change. The person's own fields — the role, the channels, the departments — are written into the people registry only from the person's answer (SKILL.md, Step 3), never from a file: a file read is no answer. Each note names its originals under `zrodla`, carries no `verified` field — it is a draft made by an agent — and the person is told they can read it and confirm it (`/potwierdzam <file>`); the agent never writes the confirmation itself (the core's *Trust*).

## 6 · What the step leaves

- **One line in the run's notebook** per folder: its name, the day, the consent's words, the numbers of the copy as printed, and whether the intake is done or waits.
- **An intake that waits** — the person stops before the plan is through — is a task at once (SKILL.md, *How to run the conversation*, point 9): "take into knowledge the files copied from the folder <name>", owner the person; the copies wait in the inbox, taken in, so the next run starts from them.
- **The commit** of what the intake wrote — by its paths, one per scope — once the intake is through; the push only on the person's word, because the push is what lets the team see it (point 1).

## Edge cases

**Handled**

- *The person names no folder, or says no.* One notebook line; no task, no second offer in this run.
- *The person wants all of a folder except a part of it.* `--skip` for each part; the scan lists it as left out at the person's word.
- *This repository lies inside the folder.* The script leaves it out whole; a folder inside the repository is refused — it is no import.
- *A folder on a cloud drive with files kept only online* (OneDrive, iCloud Drive, Google Drive). Reading them makes the computer download them: say so before the scan, and the person decides.
- *macOS refuses the reading* ("Operation not permitted") for a folder under Desktop, Documents or Downloads — the scan names it as unreadable, and nothing in it is copied. Giving the terminal or the app access to files and folders in the system's privacy settings is the person's act: say where it is, wait for their word, scan again.
- *A secret rule that leaves out a file the person needs.* It stays out; the person may copy it in themselves after checking it (point 2).
- *The import is interrupted.* A second `copy --write` copies only what is missing; the copies already taken in wait in the inbox, and the intake's own records say what was settled.
- *A session in the cloud, a role or a subagent.* No step: the person's disk is not there, and nobody gives the consent.

**Deliberately not handled**

- *Searching the disk for folders worth importing.* The person names them: a folder they did not name is not the system's to see.
- *Copying by any other way* — `cp` into `data/`, a file read and rewritten by the agent. The inbox is the one way in, and the script is what leaves the secrets out.
- *Changing, moving or deleting anything in the person's folder.* The originals are theirs.

**Unresolved — stop and ask**

- The person gives a login, a key or a live connection instead of a folder — the same as SKILL.md: ask whether it can be exported to files.
- The script fails, or prints something that looks wrong — show its output as it is, and copy nothing by hand.
