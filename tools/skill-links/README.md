# skill-links — skills, roles and tools where the harnesses look for them

A skill lies in the folder of the layer it belongs to — the foundation's in `skills/`, a
department's in `<department>/skills/`, the whole company's in `company/skills/` — but an agent
harness looks for skills in one flat folder of its own: `.claude/skills/` for Claude Code,
`.github/skills/` for GitHub Copilot, `.cursor/skills/` for Cursor, `.agents/skills/` for
Antigravity. Nothing reaches the agent until it is linked there. This tool does the linking,
for every layer at once, and keeps git out of the links.

```bash
bash tools/skill-links/link.sh                 # link everything, report what it did
bash tools/skill-links/test_link.sh            # the tool's own tests, in throwaway fixtures
```

Run it after adding, moving or removing a skill, a role or a department, and after
`git submodule update` when a source is a submodule. It is not wired to a hook. `--root` names the
repository when it is not the current one; an entry point of the repository's own usually passes it,
with `--config`.

## Where the skills come from

Not from this tool. The skill validator (`skills/sa-skill-creator/scripts/validate.py`) resolves
every source of skills — the foundation (its own folder), the sources a repository declares in
`tools/skills/config.yaml`, the company's skills in `company/skills/`, and the `skills/` of every
department the entity layout finds over the task contract (`tools/tasks/schema.yaml`).
`sources.py` imports the validator and asks; the shell scripts follow what it prints. One list,
so the linking and the validator cannot disagree about where a skill comes from, and a new
department needs no line here.

The order is this tool's: on a name clash the earlier source keeps the name, both are reported
and the run ends with exit 1 after linking everything else.

| Order | Source | Missing source |
|---|---|---|
| 1 | the foundation — `skills/` | warned |
| 2 | the repository's sources of kind `local` | warned |
| 3 | `company/skills/` | ordinary, not reported |
| 4 | `<department>/skills/`, departments in the layout's order | ordinary, not reported |
| 5 | the repository's sources of kind `external` (a submodule) | warned |

A skill is a folder holding `SKILL.md`; a folder without one, and a working folder whose name
matches the validator's `skip_pattern`, is skipped. One department name under two department
roots is a department mid-move: the root listed first keeps it, the other copy is reported and
left out whole.

## What goes where

| From | To |
|---|---|
| `<source>/<skill>/` | `<editor>/skills/<skill>` in every editor |
| `<foundation roles>/<role>.md` | `<editor>/agents/<role>.md` in every editor, before the company's and the departments' roles |
| `<company>/agents/<role>.md` | `<editor>/agents/<role>.md` in every editor, before the departments' roles |
| `<department>/agents/<role>.md` | `<editor>/agents/<role>.md` in every editor |
| `<department>/tools/<slug>/` | `tools/<slug>` — the address every caller already uses; a `__pycache__` folder is no tool and is never linked, and a link an earlier run made for it is removed |
| a command namespace folder's subfolders | `.claude/commands/<namespace>` (Claude Code only) |
| a command folder's loose `.md` files | `.claude/commands/<file>` (Claude Code only) |

The editors are the folders the validator's `editor_dirs` name. The foundation's roles folder is
`foundation_roles_dir` in the role tool's configuration — the file the role validator reads. The
company's roles folder lies beside the company's skills (the folder of the validator's `company`
source), under the name a department's has — `agents_dir` of the same configuration, `agents`
without it; the plan lists it only when it is there, since a company without roles is the
ordinary state.

- **A link only ever replaces a link.** A real file or folder at the target — a tracked skill,
  role or tool, somebody's work — is left alone and reported; for a skill, role or tool that is
  a conflict (exit 1), for a command a warning. One exception: a **plain copy of a role** — an
  untracked file byte for byte the same as the role — is replaced by a link, since nothing is
  lost. A checkout made by copying another one's ignored files leaves exactly that, every file
  link turned into a file (a worktree a desktop app makes, say).
- **A dead link is removed** from every folder the tool links into, so a removed source leaves
  no entry behind that looks alive.
- **Linking flattens.** An editor sees the skill's folder name, never where it came from, which
  is why every layer's skills carry the layer's prefix in their names.

## Git

The links are never committed; the sources are. The tool keeps three blocks in the root
`.gitignore`, each between `# BEGIN <block>` and `# END <block>`, sorted in byte order:

| Block | Entries |
|---|---|
| `synced-skills` | `*/skills/<skill>` — then `!company/skills/<skill>` for each company skill |
| `synced-agents` | `.*/agents/<role>.md` — the editor folders only, never a roles source |
| `synced-tools` | `/tools/<slug>` |

`*/skills/<skill>` matches the link in every editor folder — and any other path one folder above
a `skills/` folder, so it would also hide `company/skills/<skill>`, the company's own source.
The block therefore re-includes each skill of the repository's own sources that lie one folder
under the root, after its other entries: in `.gitignore` the later pattern wins. The
`synced-skills` block is rewritten only when something was linked; the other two are appended
only when they have entries, and once there are rewritten on every run.

**A missing source keeps its entries.** When a source whose absence is warned about is missing —
the foundation, a local source, an external one such as a submodule not checked out — the run
cannot tell which entries of `synced-skills` that source provides, so every entry the block holds
stays beside the entries of the run, and a line says so, naming the source. The same holds for the
namespace entries of `.claude/commands/.gitignore` when a folder of command namespaces is missing.
Without it a clone without a submodule — a session in the cloud — would change both tracked files,
and a changed tracked file stops a merge at the start of the session. An entry of a skill removed
from a source that is there stays until the first run with every source present: a pattern for a
path that no longer exists, which misleads nobody.

**A conflict keeps its entry.** A role a real file blocks is not linked, but when `synced-agents`
already held its name the entry stays, so the files in the way do not show up in git. A name the
block did not hold is not added: `link.ps1` takes a file whose name the block holds for its own
copy and would overwrite it.

**The commit is checked.** The blocks change only on a station that runs the tool, so a commit can
add a skill, a role or a department tool and leave its line out — then every checkout that links
shows the new links to git. `check_staged.py` beside this file reads what the commit holds (the
git index) and names each line the `.gitignore` there lacks for a skill, role or department tool
there; it writes nothing (exit 0 — nothing missing, 1 — lines missing, 2 — nothing was checked). A
repository's pre-commit hook may run it as a warning.

## Configuration

`tools/skill-links/config.yaml` under the root, or the file `--config` names. Every key is
optional; the file the template ships holds the values used for a key left out.

| Key | What it does | Left out |
|---|---|---|
| `roles_config` | the file that may name the roles folders (`foundation_roles_dir`, `agents_dir`) | `tools/skill-links/config.yaml` |
| `command_namespaces` | folders whose subfolders are command namespaces | none |
| `command_files` | folders whose loose `.md` files are commands | none |
| `after_link` | Python scripts run after the linking, each that exists, with `--root <root>`; one that fails makes the run end with exit 1 | none |
| `block_header` | the text after the block name on each `# BEGIN` line | names this tool |
| `commands_header` | the first line of `.claude/commands/.gitignore` | names this tool |

With no command folders configured, nothing is written into `.claude/commands/`: in a repository
made from the template that folder holds the template's commands, copied by the update.

## Windows

On Git Bash, MSYS, Cygwin and WSL `link.sh` hands the linking to `link.ps1`, preferring
PowerShell 7 (`pwsh`), and runs the after-link scripts itself once it returns — unless it
returns 2: then nothing was linked and the run ends with 2, as on any other system. The two
scripts leave the same state, except where Windows forces a difference: folders are linked as
junctions, which need no administrator rights, and files — roles, loose commands — are symbolic
links, which the station may create without administrator rights only with Developer Mode on
(or from an elevated shell) and only under PowerShell 7. **Where it cannot, `link.ps1` stops
before it links anything — exit 2 and a sentence saying what to turn on (Windows Settings →
System → For developers → Developer Mode, or `ms-settings:developers`; under Windows PowerShell
5.1, to install PowerShell 7) and to run again — and never copies.** The link matters to whoever
follows it: the role policy hook and the role's signals find a role's home folder through it, and
see `.` in a copy, so roles and departments would go unrecognised without a word. Whether the
station can is found by trying, in a throwaway folder in the system's temp folder, the very call
that links, never by reading the registry; the question is asked only when there is a role or a
loose command to link. A station that turns Developer Mode on gets the copies an earlier version
left replaced by links on the next run. A copy counts as the tool's only when its name stands in
the block the tool wrote (`synced-agents`, `.claude/commands/.gitignore`) or when it is a plain
copy of a role (above); any other file is a real one. `link.ps1` gets the plan by starting `tools/py` through Git for Windows' `sh`.

`test_link.sh` runs on Windows too, against the real `link.ps1`. There it checks the state the
two scripts share — a junction leading to the same folder, a file link to the same content, a
message equal once the marks of both scripts are read as one — and everywhere else exactly what
`link.sh` writes. On a Windows station that cannot create file links only case 13 runs (the stop
itself); on one that can, case 13 asks `link.ps1` to answer "cannot" with the variable
`SKILL_LINKS_NO_FILE_LINKS=developer-mode` (or `=powershell`), a switch for tests and for
rehearsing the stop, not for use.

## Exit codes

`0` — linked; `1` — a conflict (a name from two sources, a real path in the way, a failed
after-link script), with everything else linked; `2` — nothing was linked, because the plan could
not be read (no Python, no validator, a configuration the tool or the validator refuses) or, on
Windows, because the station cannot create file links.
