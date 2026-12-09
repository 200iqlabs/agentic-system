---
description: Sessions of Claude Code in the cloud for this repository — what to set up on the person's account (the cloud environment with its variables and setup script), the optional hooks that keep a cloud session on the main branch, the check in a first session and what each message means. Open it when a person wants to work in the cloud, or when a cloud session reports something about the main branch or its links.
updated: 2026-12-06
review: when claude.ai changes the window of cloud environments, and at every change of master.py, links.py or deployment.yaml
---

# tools/cloud-session — sessions in the cloud

A session of Claude Code in the cloud (Claude Code on the web at claude.ai/code, the Cloud mode of the desktop app, or `claude --cloud "<prompt>"` in a terminal) works on a fresh clone of the repository from GitHub, in a container, on a branch of its own. A fresh clone has none of what a station got at installation: no linked skills (git ignores the links `tools/sync-skills.sh` makes), no git hooks (nothing ran `tools/hooks/install.sh`) and no idea whose session it is. And after a break the main branch is usually ahead of the session's branch.

Two things fix that, and this folder carries the second:

- **A cloud environment on the person's account** — variables and a setup script that run before Claude Code starts: the links, the git hooks, the person and the commit signature. It is a setting on claude.ai, not a file of the repository; the steps are below.
- **Two scripts for hooks of the session** — `master.py` fetches and merges the main branch at the start of a cloud session and reminds the agent once, at the end of a turn, of commits not yet on the main branch; `links.py` says at the start which required skills are missing, whether the git hooks are installed and who the event log will name as the writer. Both exit at once, silently, on a station (they act only when `CLAUDE_CODE_REMOTE=true`, which the cloud container sets).

Two rules of the foundation's rule store (`rules.yaml` in the root) say what a cloud session does with the main branch: `sesja-w-chmurze-pobiera-master-na-starcie-i-po-wznowieniu` (fetch and merge it at the start and after every resume) and `sesja-w-chmurze-scala-z-master-na-koniec` (merge the session's commits into it before handing the turn back). The hooks only make sure the agent does not forget.

```bash
tools/py tools/cloud-session/master.py start --root .   # start hook; hook input (JSON) on stdin
tools/py tools/cloud-session/master.py stop --root .    # end-of-turn hook
tools/py tools/cloud-session/links.py start --root .    # start hook: links and the report (cloud only)
tools/py tools/cloud-session/links.py check --root .    # the same report without linking, anywhere
tools/py -m unittest discover -s tools/cloud-session/tests
```

## Before you start

| What | Why |
|---|---|
| The repository on GitHub, pushed to its main branch | A cloud session clones from GitHub, not from a disk |
| `.gitignore` with the block of linked skills committed | The first `tools/sync-skills.sh` on a station writes that block into `.gitignore`; until it is committed, the setup script changes a tracked file in every fresh clone and the start hook refuses to merge (*the start hook*, below) |
| The person in the people registry (`company/people.yaml`) with a git address under `git_identities` | The person's id and the commit signature come from there |
| A claude.ai account with Claude Code on the web, and GitHub connected with access to this repository | Environments belong to the account they were made on |
| Pushing to the main branch allowed for that GitHub access | The rule has the session push the main branch; branch protection that applies to it refuses the push, and the work then stays on the session's branch — fine, but nothing is merged by itself |

**Values to fill in** — the person gives them once, the agent puts them in:

| Placeholder | What | Where from |
|---|---|---|
| `<PERSON>` | the person's id | the `id` of their entry in `company/people.yaml`; on their station `tools/py tools/people/identity.py` says the same |
| `<FULL NAME>`, `<GIT ADDRESS>` | the signature of commits made in the cloud | `git config user.name` and `git config user.email` on the person's station; the address must be one of their `git_identities` |

## The cloud environment, step by step

The person does this on their own account; the agent reads the screen with them and never logs in for them. About 15 minutes. The window was described in October 2026: if it looks different, read it together, do not guess.

1. **The window.** claude.ai/code → the cloud icon with the current environment's name (the row above the message field) → "Cloud" → "Add cloud environment"; an existing one is edited with the gear that shows on hover. The desktop app has the same window beside the message field in Cloud mode. A separate environment for this repository is best.
2. **Name and network.** Any name. Network access "Trusted" (the default) is enough: the script downloads nothing.
3. **Environment variables** (`.env` format, one pair per line, no quotes):

   ```text
   STATION_PERSON=<PERSON>
   GIT_AUTHOR_NAME=<FULL NAME>
   GIT_AUTHOR_EMAIL=<GIT ADDRESS>
   GIT_COMMITTER_NAME=<FULL NAME>
   GIT_COMMITTER_EMAIL=<GIT ADDRESS>
   ```

   `STATION_PERSON` is the person of the session for every tool that asks who works — the day report, the confirmation of a file, the event log; without it the tools fall back to `default_owner` of the task contract. The four `GIT_*` variables sign the commits: git reads them before any configuration file, and the container's own git configuration names the agent, so without them every commit from the cloud is signed `Claude`. **Never put a key, password or token here** — everybody who uses the environment sees the values.
4. **Setup script**, in full:

   ```bash
   #!/bin/bash
   # Links of the skills and the git hooks, before Claude Code starts. The person of the session comes from STATION_PERSON.
   # Always exits 0: a failing setup script starts no session at all, and the start hook says what is missing.
   REPO=""
   for d in "$PWD" /home/user/*/; do
     d="${d%/}"
     if [ -f "$d/tools/sync-skills.sh" ]; then REPO="$d"; break; fi
   done
   [ -n "$REPO" ] || { echo "setup: no clone of the repository found (no tools/sync-skills.sh in $PWD or /home/user/*) — skipping"; exit 0; }
   cd "$REPO" || exit 0
   bash tools/sync-skills.sh && bash tools/hooks/install.sh || echo "setup: links or git hooks were not made"
   exit 0
   ```

   The script finds the clone by `tools/sync-skills.sh`, first where it runs, then under `/home/user/*` — where cloud sessions were measured to put it; the vendor's documentation promises neither the folder nor that the clone exists when the script runs. If the first session says the skills or hooks are missing, run `pwd` in it and add that folder to the `for` list. The script installs nothing: the YAML library the tools need ships in `tools/_vendor/`.
5. **Save**, then start a cloud session with this environment and this repository.

## Hooks in the repository — optional

Without them the two rules still bind the agent; with them the start merge happens before the first word, and the end-of-turn reminder comes by itself. To turn them on, add these groups to `.claude/settings.json` **after** the generated groups of the same events (a hook of your own goes after the generated block: [`../settings/README.md`](../settings/README.md)), commit the file, and start a new session — a change of hooks takes effect from the next one. On a station each hook ends in the shell, before Python starts.

```json
{
  "hooks": {
    "SessionStart": [
      {"hooks": [{"type": "command", "timeout": 75, "command": "[ \"${CLAUDE_CODE_REMOTE:-}\" = true ] || { cat >/dev/null; exit 0; }; TOOLS_PY_REMEMBER=1 \"${CLAUDE_PROJECT_DIR:-.}/tools/py\" \"${CLAUDE_PROJECT_DIR:-.}/tools/cloud-session/master.py\" start --root \"${CLAUDE_PROJECT_DIR:-.}\""}]},
      {"hooks": [{"type": "command", "timeout": 60, "command": "[ \"${CLAUDE_CODE_REMOTE:-}\" = true ] || { cat >/dev/null; exit 0; }; TOOLS_PY_REMEMBER=1 \"${CLAUDE_PROJECT_DIR:-.}/tools/py\" \"${CLAUDE_PROJECT_DIR:-.}/tools/cloud-session/links.py\" start --root \"${CLAUDE_PROJECT_DIR:-.}\""}]}
    ],
    "Stop": [
      {"hooks": [{"type": "command", "timeout": 10, "command": "[ \"${CLAUDE_CODE_REMOTE:-}\" = true ] || { cat >/dev/null; exit 0; }; \"${CLAUDE_PROJECT_DIR:-.}/tools/py\" \"${CLAUDE_PROJECT_DIR:-.}/tools/cloud-session/master.py\" stop --root \"${CLAUDE_PROJECT_DIR:-.}\""}]}
    ]
  }
}
```

**The start hook** (`master.py start`, at `startup`, `resume` and `clear`, silent at `compact`) fetches the main branch and merges it into the session's branch when the tracked files are clean; untracked files and the session's own files (paths carrying its session id) do not count. It does nothing when HEAD is detached or a merge or rebase is in progress, names up to five changed tracked files instead of merging, aborts a conflicting merge and names the files, and says when the fetch failed (retried within the time budget of `deployment.yaml`). It never pushes. Its line ends with the time of the run, so a resumed session sees it again.

**The end-of-turn hook** (`master.py stop`) blocks the turn once per state of the branch when the session has commits not on the main branch (by the last fetch, merges not counted) and gives the agent the commands of the rule: fetch, merge, push the session's branch, `git branch -f <main> HEAD` (moves only the local name; not a forced push), `git push origin <main>`. It reminds, it does not merge: a commit that waits for a person's consent stays on the session's branch, and the agent says so. Whether the push of the main branch runs without a question depends on the session's permission mode — in auto mode the classifier decides; the repository's settings give no consent in advance to any push.

**Role and skill links („Dowiązania ról i skilli”)** — `links.py start` runs `tools/sync-skills.sh` when the session starts and compares what is linked before and after with `required_skills` and `required_roles` in [`deployment.yaml`](deployment.yaml). A skill linked only by the hook loads in that same session. This version has no agent roles, so `required_roles` is a blank value. If the linking script changes `.gitignore`, the hook restores it from HEAD when it was clean before (`links_restore_tracked`).

## Check in a first session

Start a cloud session with this environment and ask it to run and show:

```bash
tools/py tools/cloud-session/links.py check --root .
tools/py tools/people/identity.py
ls -l .git/hooks/pre-commit
git var GIT_AUTHOR_IDENT
```

| Check | Expected |
|---|---|
| `links.py check` | the required skills „są”, „Haki gita: zainstalowane”, and the writer of the event log is `<PERSON>` |
| `identity.py` | `Station identity: <PERSON> (from $STATION_PERSON)` |
| `ls -l .git/hooks/pre-commit` | a link to `../../tools/hooks/pre-commit` |
| `git var GIT_AUTHOR_IDENT` | the person's name and address, not `Claude` |

| What you see | What it means | What to do |
|---|---|---|
| a required skill is missing, or „Haki gita: brak” | the setup script did not run, or ran in another folder | check the folder of the clone (step 4); a session started from a terminal with `claude --cloud` shows the script's output |
| „piszący nieustalony” or `Station identity: not set` | `STATION_PERSON` did not arrive: a typo, or the session was started before the environment was saved | fix the variable, save, start a new session |
| `Claude`, or quotes in the name | the `GIT_*` variables did not arrive or carry quotes | fix them in the environment |
| the start hook says it does not merge because of `.gitignore` | the block of linked skills is not committed | run `tools/sync-skills.sh` on a station and commit `.gitignore` |

After the first good setup the cloud keeps a snapshot of the file system and later sessions start from it without the script; the script runs again after it changes, after a change of network access, or after about 7 days. Whether the snapshot carries the links, the documentation does not say — **repeat the check in a second session**; two equal results settle it.

## Who does what, cost, removal

The **person** makes the environment on their own account, types the variables and runs the first check; nobody else has access to it. The **agent** gives the values from the people registry, assembles the variables and the script with every value filled in, reads the screen with the person and reads the result of the check with them; it never types a key, a password or a token and never logs in for the person. Each person who works in the cloud has an environment of their own — they are not shared.

A cloud session uses the person's subscription like any session. An environment costs nothing by itself; remove it in the same window. The hooks are removed by taking their groups out of `.claude/settings.json`.

## Files

| File | What it holds |
|---|---|
| `master.py` | both main-branch hooks (`start`, `stop`) |
| `links.py` | the links hook (`start`) and the same report on request (`check`) |
| `deployment.yaml` | the remote, the time budget, the event-log script, the linking script and its time, the required roles and skills, the git hooks installer, the tracked files restored after linking — shared by every station; on the update's `keep` list. The main branch comes from `main_branch` in [`../deployment/deployment.yaml`](../deployment/deployment.yaml) (default `main`) |
| `tests/test_master.py`, `tests/test_links.py` | the hooks on throwaway repositories, with a stand-in linking script |
