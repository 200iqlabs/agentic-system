# tools/sessions — reading Claude Code transcripts

Claude Code keeps the transcript of every conversation outside the repository, in `<config>/projects/<dir>/<id>.jsonl`, one directory per checkout: `<dir>` is the checkout's absolute path with every character other than a letter, digit or hyphen replaced by a hyphen. Several tools need to know which transcripts belong to this repository; this folder is the one place that knows the rule.

## Files

| File | What it does |
|---|---|
| `transcripts.py` | where a session's transcript is, which transcript directories belong to this checkout (a worktree under `.claude/worktrees/<name>` has a directory of its own), and which earlier session a forked conversation was split from. `CLAUDE_CONFIG_DIR` is honoured, and a station with more than one config folder is read in full |
| `config.yaml` | the length of a pause that counts as a break, read by onboarding's measure of past conversations |

## Who uses it

- **The exchange of changes** (`tools/sync-mechanical/`, key `activity.transcripts_module` of its `config.yaml`): before it sends your work to the team it checks whether another conversation in this repository is still working, by how fresh its transcript is.
- **Onboarding** (`tools/onboarding/`): measures the length of past conversations on this station.
- **Wording** (`tools/wording/measure.py`): counts how often the agent's replies to a person still used git's terms instead of plain words.

The transcripts themselves stay where Claude Code writes them: nothing here copies, uploads or commits them. The absolute path of a transcript contains the station's user name, so it is used to find files and never written into the repository.

