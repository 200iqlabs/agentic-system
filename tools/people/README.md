# tools/people — people registry

One typed file per deployment says who the people around it are: the id the task contract
uses, what each one answers for, which git identities they commit under, how each can be
reached and how each wants to be spoken to. Scripts read it; nothing has to interpret prose
to turn a role into a person or a commit author into an owner.

This is the first instance of the **people registry** component of the 1.0 architecture,
built as decided on 22.09 (a typed file as the source, a generated region in
the team file, and the user's identity kept per station, outside git).

| File | Responsibility |
|---|---|
| `company/people.yaml` | **the registry** — entries belong to the deployment |
| `people_registry.py` | the reader: validation, lookup by id and by git e-mail. Every consumer imports it; nobody parses the YAML on their own |
| `regen_team.py` | rewrites the generated region of `company/team.md` |
| `check.py` | every task owner and every recent commit author has an entry |
| `identity.py` | reads and writes the per-station identity file |
| `register.py` | the one command that writes the registry: adds a person, sets a person's departments and meeting tools — prints the plan, writes only with `--write` |
| `test_people.py` | hermetic tests — temporary registries and git repositories, nothing touches the working tree |

## Schema

```yaml
people:
  - id: alice                  # as in `owners` of tools/tasks/schema.yaml
    first_name: Alicja         # optional: the name a message shows for the person
    role: Engineering          # a function, never a name
    git_identities:            # git author e-mails — the key; display names vary per machine
      - alice@example.com
    channels:
      - channel: telegram      # a channel name
        address: "42"          # only when stable and not a secret
    preferences:               # free-form: language, length, hours — or one sentence
      language: en
    departments: [SALES]       # optional: the departments the person works in, by folder name
  - id: carol
    role: Content
    git_identities: [carol@example.com]
    channels: unsettled
    preferences: unsettled
    left_on: 2026-09-30        # optional: the first day without the company; absent while active
  - id: bob
    role: Sales
    git_identities: unsettled
    channels: unsettled
    preferences: unsettled
```

| Field | Type | Rules |
|---|---|---|
| `id` | text | lowercase letters, digits, `_`, `-`; unique; the shared owner of the task contract is **not a person** and has no entry |
| `first_name` | text | **optional** — the name a message shows (`lukasz` cannot carry „Łukasz”) |
| `role` | text | the function the person performs |
| `git_identities` | list of e-mails | lowercased on read; one address belongs to one person |
| `channels` | list of `{channel, address}` | `address` optional; channel names unique per person; **no other keys** — a token cannot ride in under a new field name. **The order is the priority**: the first channel is the one to write to first and the one the answer comes back by |
| `preferences` | mapping or sentence | loaded on demand (`identity.py`), never pasted into every prompt |
| `departments` | list of department folder names | **optional** — the departments the person works in; `[]` for none, absent or `unsettled` when not established; read as `Person.departments` |
| `left_on` | day, `RRRR-MM-DD` | **optional** — the first day the person no longer works with the company; absent while active, and `unsettled` is refused; read as `Person.left` |
| `meeting_tools` | list of tool ids | **optional** — the tools the person records and transcribes meetings with (`wispr-flow`, `clickup-notetaker`, …), the first one tried first; `[]` for none, absent or `unsettled` when not established; read as `Person.meeting_tools` |

Every entry carries all five fields. **`unsettled` ("not established") is a value, a missing
field is an error**: the explicit unknown tells the truth, the omission is indistinguishable
from a mistake. Field names are English, like every key of a system file (rule
`nazwy-i-struktura-po-angielsku-tresc-w-dowolnym-jezyku`, 21.10); the values are in whatever
language people write them. The names exist only as constants at the top of `people_registry.py`.

**The marker was `nieustalone` until 22.10.2026** (the fourth round of English names, 23.10.2026). A registry that still holds the old word anywhere is in the old shape: `people_registry.load` refuses it with the places and the command that moves it — `old shape — \`nieustalone\` (now \`unsettled\`) in 2 place(s): …; migrate it: the licensor's migration of the fourth round of names: migruj_unsettled.py . --write --paths company/people.yaml` — and so does every tool that resolves a person through it. It is never read as if it were new (the word would pass for a role or an address) and never skipped. A station on the old code that pushes a new person with `nieustalone` leaves such a registry after the merge; the same command repairs it, whole file or `--paths`.

`first_name`, `departments`, `left_on` and `meeting_tools` are the optional fields. `first_name` was added 2026-10-01. It is the name a person is called by, so an entry that is no person need not carry it.

### The person's departments — `departments`

Added 2026-10-07 (the final decisions on role guarding: onboarding asks the person and writes it here). The names are folder names of departments — a folder with the marker file (`box.yaml`) under a department root of the task contract, as the template's entity layout module finds them — never a department's display name. Three values mean three things: a list names the departments, `[]` says the person works in none, and a missing field or `unsettled` says the registry does not establish it. The template knows the attribute, never the field name in this file.

`check.py` refuses a name no department carries and lists the task owners whose departments are not established, as information. The values are the person's to give: onboarding asks, writes them here and runs the station command; an agent does not fill them in from guesses.

### The person's meeting tools — `meeting_tools`

Added 2026-10-13 (the operator's ruling that day: transcripts of meetings are fetched through the connector of the tool the person names at onboarding, and a script comes only after the same call has repeated). The values are ids of tools, lowercase kebab-case, never a product's display name and never a connector's name, which differs from account to account. Three values mean three things: a list names the tools, `[]` says the person records meetings with none, and a missing field or `unsettled` says the registry does not establish it. This module does not know which ids exist.

The values are the person's to give: onboarding asks (the company's extension of the onboarding skill), and an agent does not fill them in from guesses — another person's tool is written by that person.

### Leaving — `left_on`

Added 2026-10-11 (the operator's decision in a review of the company functions: a departure is a day, and the entry stays). The field holds the first day the person no longer works with the company; a person without it is active, and a departure set in the future counts from its day (`Person.active_on(day)`). The entry is never deleted on leaving: past commits and tasks still have to resolve to somebody, so `person_for_email()` and `get()` keep answering for the person.

- **Who reads it.** The reader: `holding()` and `roles()` skip a person who has left, so nothing addressed by role reaches them. `check.py`: a commit authored on or after the day is a failure — access was not taken away, or the day is wrong — and a task owner who has left or leaves on a set day is listed as information, to hand over their live tasks and take them off the owners of the task contract. `regen_team.py`: the row stays in the team table, with the day beside the role.
- **What it does not do yet.** Taking the access away is a person's work — what to take away and where is in the company's access inventory and the procedure for repository access.

## Commands

```bash
tools/py tools/people/regen_team.py            # rewrite the region in company/team.md
tools/py tools/people/regen_team.py --check    # exit 1 when the region is stale; writes nothing
tools/py tools/people/check.py                 # owners + commit authors of the last 30 days
tools/py tools/people/check.py --since 90.days --json
tools/py tools/people/identity.py              # who uses this station, joined with the registry
tools/py tools/people/identity.py --init <id>  # write this station's identity file
tools/py tools/people/identity.py --station <name>  # name this machine, once
tools/py tools/people/register.py add --id <id> --role "<role>" [--name …] [--git …] [--channel …]   # plan; --write applies
tools/py tools/people/register.py set <id> --departments A,B --meeting-tools x,y                     # plan; --write applies
tools/py tools/people/register.py set <id> --add-git <email> --add-channel <channel>=<address>          # plan; --write applies
tools/py tools/people/test_people.py
```

| Script | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| `regen_team.py` | region current or rewritten | `--check`: region stale | registry or markers broken | — |
| `check.py` (`--signal`: 0 whatever it found, the findings in the JSON) | everything resolves | only a check that broke — what Python gives any script that broke | registry, contract or git unreadable | an owner without an entry, an unknown commit author (**new station or missing entry**), an entry for the shared owner, a department no department folder carries, or a commit authored after its author left |
| `identity.py` | identity set and consistent, or `--init` / `--station` written on a station whose git address is not set yet (the gap still listed) | any other gap (below), or `--init` / `--station` refused | registry or git unreadable | — |
| `register.py` | plan printed, change written, or nothing to change | refused, with the reason — nothing written | registry or task contract unreadable | — |

`check.py` reports its findings with 3, a state described, since 16.11.2026 (before, 1): whoever reads the code, a person in a terminal or a script that runs the check, tells "somebody is missing" from "the check did not work".

### The generated region

`team.md` carries the people table between `<!-- PEOPLE:START` and `<!-- PEOPLE:END -->`,
the same shape as the Airtable and Stripe regions: between the markers everything is
generated, outside them nothing is touched. The script never places the markers — where a
section sits on a page is an editorial choice — and refuses with the two lines to add when
they are missing. Output depends on the registry alone, so a second run changes nothing.

### The check

Owners come from `tools/tasks/schema.yaml` (minus `shared_owner`); a deployment without a
task contract skips that half. Authors come from `git log --since=<window> --format=%ae` on
`HEAD`. An address nobody claims is reported as **new station or missing entry** — from the
repository's side both look the same, and both make every tool that attributes a commit
guess. A department a person names (`departments`) has to be a department of the task contract's layout; one that is not counts as missing. A commit whose author day (`%as`, not the commit day a rebase rewrites) falls on or after the day its author left (`left_on`) counts as missing too; task owners who have left are listed as information. Fields set to `unsettled`, and task owners whose departments are not established, are listed as information, not as failures.

## Writing the registry — `register.py`

Onboarding writes a person here (the person's step) with this command, never by an agent editing the YAML. `add` appends a new entry; `set <id>` changes or adds `departments` and `meeting_tools` of an existing one (`""` writes `[]`, "in none"), and with `--add-git` and `--add-channel` (both repeatable) appends a second git identity or another channel to it. Anything else in an entry is still edited by hand.

- **The plan first, `--write` on the person's consent.** Without `--write` the command prints the unified diff it would apply and writes nothing; it is the person's own data, so the person sees the plan before it lands.
- **A textual edit inside one entry.** Comments, blank lines, quoting and the rest of the file stay byte for byte; nothing is re-dumped from YAML. `add` writes the fields in the order the entries keep — `id`, `first_name`, `role`, `departments`, `meeting_tools`, `git_identities`, `channels`, `preferences` — and `unsettled` for a required field it was not given (git identities, channels, preferences), never a guess. `set` puts a missing field under the role, departments before meeting tools. `--add-git` and `--add-channel` append the item at the end of `git_identities` or `channels`, in that list's own indentation (after a comment above it too), and turn `unsettled` into a block list of the new item; a list written in flow style is refused, since rewriting it would touch what was not asked. What the person already has is "no change"; a git address of another person, an address that is not one, and a channel already there with another address are refused — a person has one entry per channel, and changing its address is a hand edit.
- **Validated before the file is opened for writing.** The whole new text goes through `people_registry.py` (no rule is repeated in the command), and every other entry has to read back unchanged; then it is written to a temporary file beside the registry and renamed over it, and only if the file did not change while the plan was made. Refused: an id that exists or does not fit the id shape, the shared owner of the task contract, a git address of another person, a department the task contract's layout does not carry (read the way `check.py` reads it), a meeting tool id that is not kebab-case — which tools exist is the skill's table, so the id is not looked up.
- **After writing** it names what it wrote and the check to run: `tools/py tools/people/check.py` (after `add`, `regen_team.py` first). **Every write dates the header.** When the edit changes the registry, the date on the `Last updated` line of the leading comment block (`# Last updated: YYYY-MM-DD`) becomes today's — in the plan and in the write; only the date changes, the line keeps its form, and no other comment is touched (a `Last updated` inside an entry's comment is not the header's). "No change" changes no date, and a registry without such a line gets none.

## The station identity

The registry travels between machines through git, so it cannot say who sits at *this* one:
a line written there would overwrite the other stations or change the agent's behaviour for
them. The answer is a local file, ignored by git and loaded into the agent's context by the
harness itself — `CLAUDE.local.md` at the root of the main working tree:

```markdown
<!-- Station identity for the people registry — … -->
person: alice
```

One line of data, the id — and, once the machine is named, a second one, its name (below). Everything else about the person is in the registry; a copy here would drift. `identity.py` with no arguments joins the two.

- **Harness.** Claude Code loads `CLAUDE.local.md` from the project root next to `CLAUDE.md`
  (checked in 2.1.233: memory type "Local", loaded while the local settings source is
  enabled). Copilot in VS Code documents it next to `CLAUDE.md`; Cursor, Codex and Antigravity do not read it (documentation read 30.09.2026). The `person:` line does not depend on any of them — scripts read it.
- **Worktrees.** Nested worktrees (`.claude/worktrees/…`) see the main tree's file through
  the harness's upward walk. The script looks in the current tree first and in the main
  tree second, so sibling worktrees resolve too; the harness does not load it there.
- **The user's own notes survive.** The file is the harness's generic personal file. The
  script manages only its `person:` line and the comment above it: it creates the file,
  appends to one without a `person:` line, leaves an identical one alone, and replaces a
  different id only with `--force` — touching that one line.
- **Refusals before writing.** An id without an entry (add the person first), and a file git
  would not ignore (the `.gitignore` line comes first — a station identity one `git add`
  away from every other station is worse than none).
- **Without an id, it asks** — suggesting the person behind `git config user.email`. With
  no terminal it does not guess: it exits 1 and names the known ids and the suggestion.
- **The machine has a name of its own.** A second line, `station: <name>`, written by `--station <name>`: a fixed name given once — lower-case letters, digits, `-` and `_` — not the host name, which on macOS changes with the network. A lesson a skill keeps for one station reaches a run only where the file carries that name (the lesson bank of `sa-skill-creator`, `lesson-bank.md`). A different name is replaced only with `--force`, because lessons for this station carry the old one; no name is not a gap.

### Gaps — what onboarding fills

`identity.py --json` lists gaps as `{code, fix}`; the exit code of a read is 1 while any remain.
Onboarding runs it on every new machine and walks the user through what is listed, nothing
else:

| Code | Meaning | Fix |
|---|---|---|
| `no-identity-file` | this station has not said who uses it | ask the user, offer `git_person` from the output, then `identity.py --init <id>` |
| `unknown-person` | the file names an id with no entry | add the entry with `register.py add` (unknowns as `unsettled`), `regen_team.py`, then rerun |
| `git-email-not-set` | no `git config user.email` here | set it — the gap names the command with the address of the person's entry when it has one — then rerun; `--init` and `--station` write all the same and exit 0, so the address may come before or after them |
| `git-email-unregistered` | this station's git address is in nobody's entry | add it to `git_identities` of the person, `regen_team.py`, `check.py` |
| `git-email-other-person` | the git address belongs to somebody else | fix `git config user.email` here (or `GIT_AUTHOR_EMAIL`, when the gap names it), or the identity with `--init <id> --force` |

The address checked is the one git would sign the next commit with: `GIT_AUTHOR_EMAIL` when the environment sets it, otherwise `git config user.email`. The variable comes first because git reads it before any config file; a session in the cloud sets it, because its global config names the agent (`Claude <noreply@anthropic.com>`) and the variable is what makes its commits carry the person who started it. The output and `--json` (`git_email_from`) say which of the two it was.

## Consumers

Import the reader; never parse `people.yaml` yourself and never keep a copy of what it says.

```python
import sys
sys.path.append(str(REPO_ROOT / "tools" / "people"))   # appended: your own modules win
import people_registry

people = people_registry.load()
people.person_for_email("alice@example.com").id        # -> "alice"
people.get("alice").channel("telegram").address        # -> "42"
[p.id for p in people.holding("Engineering")]          # -> ["alice"] — addressing by role
```

**Addressing by role.** `holding(role)` returns the people who perform a function. The whole role as written wins; only when nobody holds it whole is the name tried against the functions one role joins with `/` (`CTO / Product` answers to `CTO`). Case and spacing do not count, and nothing matches by substring. A role several people hold returns all of them — which one is meant is the caller's question to ask, never this reader's guess.

### An agent's entry — an author, not a person

One entry that is no person is an agent (07.10.2026, the company layer): `claude-sesje-w-chmurze`, the author of commits made in Claude Code sessions in the cloud, whose git address `noreply@anthropic.com` was reported by `check.py` as **new station or missing entry** at every commit. Registering the address under a person was rejected — either partner starts a cloud session, so one's change would travel as the other's — and so was a list of ignored addresses, which would leave the address unknown to every tool that attributes a commit. The entry gives the address an owner that is honest about what it is.

- **No role, and the schema's way to say it is `role: unsettled`.** `Person.role` is then `None`, so the entry is in no list of roles: `holding()` never returns it, a rule store cannot name its role as `covering_role`. The agent approves nothing; the person who started the session answers for the work.
- **No channels, no owner of tasks.** The task contract lists no owner for it. `first_name` carries the name shown for the author.
- **What follows for the tools that resolve a git identity.** The events ledger and the state of a process now resolve a cloud session's address to this id instead of failing to name a writer — truthful, and not the person. A cloud environment that sets the four git identity variables (`GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL`, from the person's `git_identities`) makes its sessions sign as that person instead; this entry then stays for the sessions of an environment without them and for older commits (closed 09.10; how it was set and measured: the vendor's note of 14.10 on OS tasks and cloud sessions).

## What this component does not do

- **Deliver.** The registry names channels and addresses; it sends nothing. Addressing by role reads this registry
  through `people_registry.py`.
- **Halt a commit, or run in one.** Run `check.py` by hand; it left the pre-commit hook on 16.11.2026 because it cost
  each commit about a second. `regen_team.py --check` is not wired into the hook either; its exit codes are made for it.
