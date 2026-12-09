#!/usr/bin/env bash
# skill-links — link the skills of every source, the roles of the foundation and the company, and
# the roles and tools of every department, to where the agent harnesses look for them.
#
#   bash tools/skill-links/link.sh [--root DIR] [--config FILE]
#
# --root is the repository (default: the git work tree this file lies in — never "two folders
# up": the tool lies at tools/skill-links/ in a repository made from the template and at
# template/tools/skill-links/ in the repository that builds the template). --config is this
# tool's configuration (default: tools/skill-links/config.yaml under the root; every key is
# optional — README.md beside this file says what each one does).
#
# Where the skills come from is not decided here. The skill validator
# (skills/sa-skill-creator/scripts/validate.py) resolves every source, and sources.py, next to
# this file, asks it and prints the plan this script follows. Skill sources, in precedence
# order (on a name clash the first one keeps the name):
#   the foundation          the template's skills — skills/ in a repository made from it
#   local sources           a repository's own sources of kind `local` (tools/skills/config.yaml)
#   company/skills          the skills of the whole company that no department runs
#   <department>/skills     the skills of one department, departments in the entity layout's order
#   external sources        sources of kind `external` — kept in another repository, a submodule
# A missing company/skills, like a department without skills/, is an ordinary state and is not
# reported; a missing foundation, local or external source is, with a warning — and then the
# .gitignore block of skills keeps the entries it holds, since nothing here knows which of them the
# missing source provides (a clone without a submodule — a session in the cloud — would otherwise
# change a tracked file). The same holds for a missing folder of command namespaces.
#
# A department is what the entity layout calls one: a folder holding the marker file directly
# under one of the department roots the task contract declares. Departments are found by the
# marker, never by a list of names. One name under two roots is a department mid-move: the root
# searched first keeps it, the other copy is reported and left out whole.
#
# What goes where — the editors are the folders the validator's `editor_dirs` name (by default
# .claude/ for Claude Code, .github/ for GitHub Copilot, .cursor/ for Cursor, .agents/ for Antigravity):
#   <source>/<skill>/SKILL.md       → <editor>/skills/<skill>       in every editor
#   <foundation roles>/<role>.md    → <editor>/agents/<role>.md     in every editor
#   <company>/agents/<role>.md      → <editor>/agents/<role>.md     in every editor
#   <department>/agents/<role>.md   → <editor>/agents/<role>.md     in every editor
#   <department>/tools/<slug>/      → tools/<slug>                  (never a __pycache__ folder)
# The foundation's roles folder is `foundation_roles_dir` in the role tool's configuration — the
# file the role validator reads, so the two cannot disagree on where the roles are. Its roles are
# linked first, the company's next — the folder beside the company's skills, named as a
# department's — then the departments' ones, in the order the skills are. No harness discovers tools
# in an editor directory, so a department's tool is linked at the address everything already
# calls tools by — tools/<slug>/ — and keeps it after the tool moves into its department.
#
# Linking flattens: an editor sees the skill's folder name and never the path it came from. That
# is why a department skill keeps its prefix in the name, and a company skill the company's.
#
# A link only ever replaces a link. A real path already at the target (a tracked skill, role or
# tool, or somebody's work) is left alone and reported. One exception, for roles: a plain copy of
# the role — an untracked file byte for byte the same as its source — is replaced by a link, since
# nothing is lost. A checkout made by copying another one's ignored files leaves exactly that: every
# file link turned into a file (a worktree a desktop app makes, say). A role a real file still
# blocks keeps its .gitignore entry when the block held it before, so a conflict never makes git
# see the files in the way. A name provided by two sources is a configuration error: the first
# source keeps it, both are reported, and the script exits 1 once everything else is linked.
#
# Commands: the configuration may name folders of command namespaces and folders of loose
# command files; both are linked into .claude/commands/, for Claude Code only. At the end the
# scripts the configuration lists under `after_link` run, through sources.py.
#
# Exit code: 0 — linked; 1 — a conflict, see the ✗ lines; 2 — the plan could not be read
# (no Python, no validator, an unreadable configuration), nothing was linked.
#
# On Windows (Git Bash, MSYS, Cygwin, WSL) the linking is done by link.ps1, which makes
# junctions for folders and symbolic links for files, and stops — exit 2, nothing linked, a
# sentence saying what to turn on (Developer Mode) — where the station cannot make a file link,
# instead of copying; the after-link scripts then run here, like on every other system — unless
# link.ps1 exits 2, which ends the run with 2.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLATFORM="$(uname -s)"

usage() {
  echo "usage: link.sh [--root DIR] [--config FILE]"
  echo "  links every skill source, the foundation's roles and the departments' roles and tools"
  echo "  into the editor directories — README.md beside this file says how"
}

ROOT=""
CONFIG=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --root)
      [[ $# -ge 2 ]] || { echo "link.sh: --root needs a directory" >&2; exit 2; }
      ROOT="$2"; shift 2 ;;
    --root=*) ROOT="${1#*=}"; shift ;;
    --config)
      [[ $# -ge 2 ]] || { echo "link.sh: --config needs a file" >&2; exit 2; }
      CONFIG="$2"; shift 2 ;;
    --config=*) CONFIG="${1#*=}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "link.sh: unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ -z "$ROOT" ]]; then
  ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null)" || ROOT=""
  if [[ -z "$ROOT" ]]; then
    echo "link.sh: $HERE is not inside a git work tree — pass --root" >&2
    exit 2
  fi
fi
if [[ ! -d "$ROOT" ]]; then
  echo "link.sh: --root $ROOT is not a directory" >&2
  exit 2
fi
REPO_ROOT="$(cd "$ROOT" && pwd)"
if [[ -n "$CONFIG" ]]; then
  if [[ ! -f "$CONFIG" ]]; then
    echo "link.sh: --config $CONFIG is not a file" >&2
    exit 2
  fi
  CONFIG="$(cd "$(dirname "$CONFIG")" && pwd)/$(basename "$CONFIG")"
fi

# Python is started through tools/py, never by name (tools/py says why); it lies at the same
# place in every repository the template made. Exit 127 is tools/py finding no usable Python.
PY="$REPO_ROOT/tools/py"
HELPER="$HERE/sources.py"
helper_args=(--root "$REPO_ROOT")
[[ -z "$CONFIG" ]] || helper_args+=(--config "$CONFIG")

conflicts=0

is_wsl() {
  grep -qi microsoft /proc/version 2>/dev/null
}

to_windows_path() {
  local path="$1"

  if command -v wslpath >/dev/null 2>&1; then
    wslpath -w "$path"
  elif command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$path"
  else
    return 1
  fi
}

# The scripts listed under `after_link` — sources.py runs each one that exists and names the one
# that fails. Their failure or conflict counts as a conflict here. tools/py is a sh script
# PowerShell cannot start, so on Windows this runs here too, after link.ps1.
after_link() {
  local status=0
  "$PY" "$HELPER" after "${helper_args[@]}" || status=$?
  if [[ $status -eq 127 ]]; then
    echo ""
    echo "⚠ no Python found — the after-link scripts were skipped"
  elif [[ $status -ne 0 ]]; then
    ((conflicts++)) || true
  fi
}

if [[ "$PLATFORM" == MINGW* || "$PLATFORM" == MSYS* || "$PLATFORM" == CYGWIN* ]] || is_wsl; then
  # Prefer PowerShell 7 (pwsh): it reads .ps1 as UTF-8, while Windows PowerShell 5.1
  # decodes a BOM-less file with the ANSI codepage, so link.ps1 is kept ASCII-only
  # and 5.1 at least parses it (and says it cannot make file links).
  PS_EXE=""
  for candidate in pwsh.exe pwsh powershell.exe; do
    if command -v "$candidate" >/dev/null 2>&1; then
      PS_EXE="$candidate"
      break
    fi
  done

  if [[ -z "$PS_EXE" ]]; then
    echo "ERROR: no PowerShell found (looked for pwsh, powershell.exe)."
    echo "       Install PowerShell 7, or run link.ps1 manually and then"
    echo "       tools/py $HELPER after --root <repository root>."
    exit 1
  fi

  if [[ "$PS_EXE" == "powershell.exe" ]]; then
    echo "WARN: falling back to Windows PowerShell 5.1 — install PowerShell 7 (pwsh) if this fails to parse."
  fi

  PS_SCRIPT_PATH="$(to_windows_path "$HERE/link.ps1")" || {
    echo "ERROR: could not convert PowerShell script path for Windows execution."
    exit 1
  }
  ps_args=(-Root "$(to_windows_path "$REPO_ROOT")")
  [[ -z "$CONFIG" ]] || ps_args+=(-Config "$(to_windows_path "$CONFIG")")

  # Not exec: the after-link scripts run after the PowerShell part, whatever that part found,
  # and a conflict in either fails the run. Exit 2 is the exception: link.ps1 could not read the
  # plan and linked nothing, so the run stops there, as it does below on every other system.
  ps_status=0
  "$PS_EXE" -NoProfile -ExecutionPolicy Bypass -File "$PS_SCRIPT_PATH" "${ps_args[@]}" || ps_status=$?
  if [[ $ps_status -eq 2 ]]; then
    exit 2
  fi
  after_link
  if [[ $conflicts -gt 0 ]]; then
    exit 1
  fi
  exit "$ps_status"
fi

# --- the plan ----------------------------------------------------------------------

plan_status=0
plan="$("$PY" "$HELPER" list "${helper_args[@]}")" || plan_status=$?
if [[ $plan_status -ne 0 ]]; then
  if [[ $plan_status -eq 127 ]]; then
    echo "✗ no Python found — the skill sources cannot be read; nothing was linked"
  else
    echo "✗ the linking plan could not be read (sources.py exited $plan_status, see above); nothing was linked"
  fi
  exit 2
fi
plan="${plan//$'\r'/}"

EDITORS=()
SKIP_PATTERN=""
BLOCK_HEADER=""
COMMANDS_HEADER=""
FOUNDATION_ROLES_DIR=""
COMPANY_ROLES_DIR=""
departments=()
# Parallel arrays: /bin/bash on macOS is 3.2, which has no associative arrays. Every expansion
# of a possibly empty array below is guarded, because bash before 4.4 treats an empty
# "${array[@]}" as unbound under `set -u`.
source_paths=()
source_kinds=()
source_warn=()
command_sources=()
command_file_sources=()

while IFS=$'\t' read -r record first second third; do
  case "$record" in
    editor) EDITORS+=("$first") ;;
    skip) SKIP_PATTERN="$first" ;;
    block-header) BLOCK_HEADER="$first" ;;
    commands-header) COMMANDS_HEADER="$first" ;;
    department)
      departments+=("$first")
      echo "▸ department: $first"
      ;;
    conflict)
      echo "✗ $first"
      ((conflicts++)) || true
      ;;
    warn) echo "⚠ $first" ;;
    source)
      source_paths+=("$first")
      source_kinds+=("$second")
      source_warn+=("$third")
      ;;
    roles) FOUNDATION_ROLES_DIR="$first" ;;
    company-roles) COMPANY_ROLES_DIR="$first" ;;
    commands) command_sources+=("$first") ;;
    command-files) command_file_sources+=("$first") ;;
    "") ;;
    *)
      echo "✗ sources.py printed a record this script does not know: $record — nothing was linked"
      exit 2
      ;;
  esac
done <<< "$plan"

if [[ ${#EDITORS[@]} -eq 0 || -z "$SKIP_PATTERN" || -z "$BLOCK_HEADER" || -z "$COMMANDS_HEADER" ]]; then
  echo "✗ the linking plan from sources.py is incomplete — nothing was linked"
  exit 2
fi

COMMANDS_TARGET_DIR=".claude/commands"

synced=0
skipped=0
skill_names=()
skill_sources=()
# Skills of the repository's own sources that the `*/skills/<name>` entries would hide from git —
# see the .gitignore section below.
reincluded=()
agent_names=()
agent_sources=()
tool_names=()
tool_sources=()
synced_command_ns=()
synced_command_files=()
# Sources that were reported missing: their entries in a .gitignore block are kept, not dropped.
missing_skill_sources=()
missing_command_sources=()
# Roles a real file blocked whose names the synced-agents block already held: their entries stay.
kept_agents=()
# Tools a real path blocked whose entries the synced-tools block already held: their entries stay.
kept_tools=()
# Copies of roles replaced by links.
replaced_copies=0

# Print the source that already holds <name> in the arrays named by $2/$3.
owner_of() {
  local name="$1" names_var="$2" sources_var="$3" count i item
  eval "count=\${#$names_var[@]}"
  for ((i = 0; i < count; i++)); do
    eval "item=\${$names_var[$i]}"
    if [[ "$item" == "$name" ]]; then
      eval "echo \"\${$sources_var[$i]}\""
      return 0
    fi
  done
  return 1
}

# The entries a block holds now — one per line, the markers and blank lines left out.
gitignore_block_entries() {
  local name="$1" gitignore="$REPO_ROOT/.gitignore" line inside=0
  [[ -f "$gitignore" ]] || return 0
  while IFS= read -r line; do
    line="${line%$'\r'}"
    if [[ "$line" =~ ^"# BEGIN $name"( |$) ]]; then inside=1; continue; fi
    if [[ "$line" == "# END $name" ]]; then inside=0; continue; fi
    if [[ $inside -eq 1 && -n "${line// /}" ]]; then printf '%s\n' "$line"; fi
  done < "$gitignore"
}

# The role names the synced-agents block holds, read once before the roles are linked. Entries read
# `.*/agents/<role>`; blocks written before 01.10.2026 read `*/agents/<role>` and count too.
previous_agents=()
while IFS= read -r entry; do
  entry="${entry#.}"
  if [[ "$entry" == "*/agents/"* ]]; then
    previous_agents+=("${entry#\*/agents/}")
  fi
done < <(gitignore_block_entries "synced-agents")

was_recorded_agent() {
  local role="$1" item
  [[ ${#previous_agents[@]} -gt 0 ]] || return 1
  for item in "${previous_agents[@]}"; do
    [[ "$item" == "$role" ]] && return 0
  done
  return 1
}

# The tool entries the synced-tools block holds now, read once before the tools are linked. A tool
# a real path blocks keeps its entry when the block held it before (kept_tools, see link_tools):
# a conflict is no reason to take the entry back, because that makes git see the path in the way
# and changes a tracked file on every run.
previous_tools=()
while IFS= read -r entry; do
  previous_tools+=("$entry")
done < <(gitignore_block_entries "synced-tools")

was_recorded_tool() {
  local slug="$1" item
  [[ ${#previous_tools[@]} -gt 0 ]] || return 1
  for item in "${previous_tools[@]}"; do
    [[ "$item" == "/tools/$slug" ]] && return 0
  done
  return 1
}

# Whether <path> is a plain copy of <source>: a regular file, not a link, byte for byte the same,
# and not tracked by git. A link in its place loses nothing.
is_untracked_copy() {
  local path="$1" source="$2"
  [[ -f "$path" && ! -L "$path" ]] || return 1
  cmp -s "$path" "$source" || return 1
  ! git -C "$REPO_ROOT" ls-files --error-unmatch -- "${path#"$REPO_ROOT"/}" >/dev/null 2>&1
}

# Put a relative symlink at <target>. Only a link is ever replaced; a real file or
# directory in the way is tracked source (or somebody's work) and is never removed.
place_link() {
  local target="$1" value="$2" label="$3"

  mkdir -p "$(dirname "$target")"
  if [[ -L "$target" ]]; then
    rm -f "$target"
  elif [[ -e "$target" ]]; then
    echo "✗ ${target#"$REPO_ROOT"/} exists as a real path — not linked ($label)"
    ((conflicts++)) || true
    return 1
  fi
  ln -s "$value" "$target"
}

# link_skills <source> <kind> <report-if-missing: yes|no>
link_skills() {
  local source="$1" kind="$2" report_missing="$3"
  local source_path="$REPO_ROOT/$source" skill_dir skill_name owner editor

  if [[ ! -d "$source_path" ]]; then
    if [[ "$report_missing" == yes ]]; then
      echo "⚠ Source not found: $source (run git submodule update --init)"
      missing_skill_sources+=("$source")
    fi
    return 0
  fi

  for skill_dir in "$source_path"/*/; do
    [[ -d "$skill_dir" ]] || continue
    skill_name="$(basename "$skill_dir")"

    # Skip workspace/snapshot directories and folders that are not skills
    if [[ "$skill_name" =~ $SKIP_PATTERN || ! -f "$skill_dir/SKILL.md" ]]; then
      ((skipped++)) || true
      continue
    fi

    if owner="$(owner_of "$skill_name" skill_names skill_sources)"; then
      echo "✗ skill $skill_name is in $source and in $owner — kept $owner"
      ((conflicts++)) || true
      continue
    fi

    for editor in "${EDITORS[@]}"; do
      # ../../ goes from <editor>/skills/ up to the repo root
      place_link "$REPO_ROOT/$editor/skills/$skill_name" "../../$source/$skill_name" "$source" || true
    done

    echo "✓ $skill_name → $source/$skill_name"
    skill_names+=("$skill_name")
    skill_sources+=("$source")
    # A source of the repository's own skills one folder under the root (company/skills) is
    # matched by `*/skills/<name>` too — the entry written for the editors' links would hide the
    # skill's own source from git, so the block re-includes it.
    if [[ "$kind" == company || "$kind" == local || "$kind" == department ]] && [[ "$source" == */skills && "$source" != */*/skills ]]; then
      reincluded+=("!$source/$skill_name")
    fi
    ((synced++)) || true
  done
}

# link_agents <roles folder> <owner label> — the label is the department, or the folder
# itself for the foundation's and the company's roles.
link_agents() {
  local dir="$1" label="$2" agent_file role owner editor target blocked copies

  [[ -d "$REPO_ROOT/$dir" ]] || return 0
  for agent_file in "$REPO_ROOT/$dir"/*.md; do
    [[ -f "$agent_file" ]] || continue
    role="$(basename "$agent_file")"

    if owner="$(owner_of "$role" agent_names agent_sources)"; then
      echo "✗ agent $role is in $label and in $owner — kept $owner"
      ((conflicts++)) || true
      continue
    fi

    # A real file under the role's name in any editor blocks the agent in all of them —
    # unless it is a plain copy of the role (is_untracked_copy), which a link replaces.
    # The Windows variant also takes for its copy any file whose name the .gitignore block
    # holds, so recording a name that shadows a real file would make it overwrite that file
    # on the next run: a blocked role is recorded only when the block held its name already,
    # which changes nothing for that variant and keeps git from seeing the file in the way.
    blocked=""
    copies=()
    for editor in "${EDITORS[@]}"; do
      target="$REPO_ROOT/$editor/agents/$role"
      [[ -e "$target" && ! -L "$target" ]] || continue
      if is_untracked_copy "$target" "$agent_file"; then
        copies+=("$target")
      else
        blocked+=" ${target#"$REPO_ROOT"/}"
      fi
    done
    if [[ -n "$blocked" ]]; then
      echo "✗ agent $role from $label not linked — real file in the way:$blocked"
      ((conflicts++)) || true
      if was_recorded_agent "$role"; then
        kept_agents+=("$role")
        echo "⚠ .gitignore block synced-agents keeps .*/agents/$role — it held the name before"
      fi
      continue
    fi

    if [[ ${#copies[@]} -gt 0 ]]; then
      for target in "${copies[@]}"; do
        rm -f "$target"
        echo "↻ ${target#"$REPO_ROOT"/} was a copy of $dir/$role — replaced by a link"
        ((replaced_copies++)) || true
      done
    fi
    for editor in "${EDITORS[@]}"; do
      place_link "$REPO_ROOT/$editor/agents/$role" "../../$dir/$role" "$dir" || true
    done

    echo "✓ agent: $role → $dir/$role"
    agent_names+=("$role")
    agent_sources+=("$label")
  done
}

link_tools() {
  local department="$1" tool_dir slug owner

  [[ -d "$REPO_ROOT/$department/tools" ]] || return 0
  for tool_dir in "$REPO_ROOT/$department/tools"/*/; do
    [[ -d "$tool_dir" ]] || continue
    slug="$(basename "$tool_dir")"

    # A Python cache folder is no tool: Python writes __pycache__ beside a department's own .py
    # files, git never tracks it, and linking it put /tools/__pycache__ into the synced-tools block
    # on a station that had run such a file and took it out again on the next one. A link an
    # earlier run made for it goes, so git does not see it once the block stops naming it.
    if [[ "$slug" == "__pycache__" ]]; then
      [[ -L "$REPO_ROOT/tools/$slug" ]] && rm -f "$REPO_ROOT/tools/$slug"
      continue
    fi

    if owner="$(owner_of "$slug" tool_names tool_sources)"; then
      echo "✗ tool $slug is in $department and in $owner — kept $owner"
      ((conflicts++)) || true
      continue
    fi

    # ../ goes from tools/ up to the repo root
    if place_link "$REPO_ROOT/tools/$slug" "../$department/tools/$slug" "$department/tools"; then
      echo "✓ tool: $slug → $department/tools/$slug"
      tool_names+=("$slug")
      tool_sources+=("$department")
    elif was_recorded_tool "$slug"; then
      kept_tools+=("$slug")
      echo "⚠ .gitignore block synced-tools keeps /tools/$slug — it held the entry before"
    fi
  done
}

# --- skills ----------------------------------------------------------------------

if [[ ${#source_paths[@]} -gt 0 ]]; then
  for ((i = 0; i < ${#source_paths[@]}; i++)); do
    link_skills "${source_paths[$i]}" "${source_kinds[$i]}" "${source_warn[$i]}"
  done
fi

# --- agents and tools ------------------------------------------------------------

[[ -z "$FOUNDATION_ROLES_DIR" ]] || link_agents "$FOUNDATION_ROLES_DIR" "$FOUNDATION_ROLES_DIR"
[[ -z "$COMPANY_ROLES_DIR" ]] || link_agents "$COMPANY_ROLES_DIR" "$COMPANY_ROLES_DIR"
if [[ ${#departments[@]} -gt 0 ]]; then
  for department in "${departments[@]}"; do
    link_agents "$department/agents" "$department"
    link_tools "$department"
  done
fi

# Drop links whose source no longer exists. Without this, removing a source (a
# submodule, a skill, a department) leaves its links behind pointing at nothing: the
# agent still sees the entry and only finds out it is dead when it tries to read it.
# Only broken links are removed — a real tracked path is never touched.
# Until 2026-11-01 the links for Antigravity went to .agent/, its old folder, which it still reads as a
# fallback. A checkout that links relinks by itself, so the old links go here: links only, never a file.
remove_old_antigravity_links() {
  [[ -d "$REPO_ROOT/.agent" ]] || return 0
  find "$REPO_ROOT/.agent" -type l -exec rm -f {} + 2>/dev/null || true
  find "$REPO_ROOT/.agent" -depth -type d -empty -exec rmdir {} + 2>/dev/null || true
}

prune_dead_links() {
  local dir="$1" entry
  [[ -d "$dir" ]] || return 0

  for entry in "$dir"/*; do
    [[ -L "$entry" ]] || continue
    [[ -e "$entry" ]] && continue
    rm -f "$entry"
    echo "✗ pruned dead link: ${entry#"$REPO_ROOT"/}"
  done
}

for editor in "${EDITORS[@]}"; do
  prune_dead_links "$REPO_ROOT/$editor/skills"
  prune_dead_links "$REPO_ROOT/$editor/agents"
done
prune_dead_links "$REPO_ROOT/tools"

# --- commands ----------------------------------------------------------------------

# Slash commands only apply to Claude Code — no cross-IDE mirroring. Only command
# *namespaces* (directories) are linked from a namespace folder; loose .md files at its root
# are left alone, so the Windows path (junctions, which need no elevated privileges) and this
# one stay behaviourally identical. Loose command files come from the folders listed under
# `command_files`, one link per file.
# A repository with no command sources and no generated .gitignore there gets nothing written
# into .claude/commands/ — in a repository made from the template that folder is the template's.
commands_dir="$REPO_ROOT/$COMMANDS_TARGET_DIR"
commands_gitignore="$commands_dir/.gitignore"
if [[ ${#command_sources[@]} -gt 0 || ${#command_file_sources[@]} -gt 0 || -f "$commands_gitignore" ]]; then
  mkdir -p "$commands_dir"
  prune_dead_links "$commands_dir"

  if [[ ${#command_sources[@]} -gt 0 ]]; then
    for source in "${command_sources[@]}"; do
      source_path="$REPO_ROOT/$source"

      if [[ ! -d "$source_path" ]]; then
        echo "⚠ Command source not found: $source"
        missing_command_sources+=("$source")
        continue
      fi

      for ns_dir in "$source_path"/*/; do
        [[ -d "$ns_dir" ]] || continue
        ns_name="$(basename "$ns_dir")"
        target="$commands_dir/$ns_name"

        # Only ever replace a link we made. A real directory here is a repo-local
        # command namespace tracked in git — removing it to make room for a link would
        # destroy source.
        if [[ -e "$target" && ! -L "$target" ]]; then
          echo "⚠ /$ns_name exists as a real path in $COMMANDS_TARGET_DIR — skipped ($source)"
          continue
        fi
        [[ -L "$target" ]] && rm -f "$target"

        ln -s "../../$source/$ns_name" "$target"
        echo "✓ command ns: $ns_name → $source/$ns_name"
        synced_command_ns+=("$ns_name")
      done
    done
  fi

  if [[ ${#command_file_sources[@]} -gt 0 ]]; then
    for source in "${command_file_sources[@]}"; do
      source_path="$REPO_ROOT/$source"
      [[ -d "$source_path" ]] || continue
      for cmd_file in "$source_path"/*.md; do
        [[ -f "$cmd_file" ]] || continue
        cmd_name="$(basename "$cmd_file")"
        target="$commands_dir/$cmd_name"

        # Same guard as for namespaces: never replace a real repo-local command file.
        if [[ -e "$target" && ! -L "$target" ]]; then
          echo "⚠ /$cmd_name exists as a real file in $COMMANDS_TARGET_DIR — skipped ($source)"
          continue
        fi
        [[ -L "$target" ]] && rm -f "$target"

        ln -s "../../$source/$cmd_name" "$target"
        echo "✓ command: $cmd_name → $source/$cmd_name"
        synced_command_files+=("$cmd_name")
      done
    done
  fi

  # .gitignore for commands — ignore only linked commands. Repo-local commands stay tracked.
  # A missing folder of namespaces keeps the namespace entries the file holds (read before the
  # file is rewritten): which of them it provided, nothing here knows.
  kept_command_ns=()
  if [[ ${#missing_command_sources[@]} -gt 0 && -f "$commands_gitignore" ]]; then
    while IFS= read -r entry; do
      entry="${entry%$'\r'}"
      [[ "$entry" =~ ^/[^/]+/$ ]] || continue
      entry="${entry#/}"
      kept_command_ns+=("${entry%/}")
    done < "$commands_gitignore"
    if [[ ${#kept_command_ns[@]} -gt 0 ]]; then
      echo "⚠ $COMMANDS_TARGET_DIR/.gitignore keeps its namespace entries — command source(s) missing: ${missing_command_sources[*]}"
    fi
  fi
  {
    echo "$COMMANDS_HEADER"
    if [[ ${#synced_command_ns[@]} -gt 0 || ${#kept_command_ns[@]} -gt 0 ]]; then
      printf '%s\n' ${synced_command_ns[@]+"${synced_command_ns[@]}"} ${kept_command_ns[@]+"${kept_command_ns[@]}"} \
        | sort -u | sed 's|^|/|; s|$|/|'
    fi
    if [[ ${#synced_command_files[@]} -gt 0 ]]; then
      printf '%s\n' "${synced_command_files[@]}" | sort -u | sed 's|^|/|'
    fi
  } > "$commands_gitignore"
  echo "Updated $COMMANDS_TARGET_DIR/.gitignore with ${#synced_command_ns[@]} namespace(s) and ${#synced_command_files[@]} file(s)"
else
  prune_dead_links "$commands_dir"
fi

# --- .gitignore ----------------------------------------------------------------------

# Rewrite the auto-managed block "# BEGIN <name> … # END <name>" in .gitignore with the
# given entries, sorted. Re-include entries (starting with `!`) go after the others, sorted
# among themselves: in .gitignore the later pattern wins. A block that does not exist yet is
# appended — only when it has entries, so a repository without department agents or tools
# never grows empty blocks.
write_gitignore_block() {
  local name="$1" header="$2"
  shift 2
  local gitignore="$REPO_ROOT/.gitignore" block entry
  local begin_re="^# BEGIN ${name}( |\$)" end_re="^# END ${name}\$"
  [[ -f "$gitignore" ]] || return 0

  block="# BEGIN $name ($header)"
  if [[ $# -gt 0 ]]; then
    # byte order: the same block on every station
    while IFS= read -r entry; do
      block+=$'\n'"$entry"
    done < <(printf '%s\n' "$@" | { grep -v '^!' || true; } | LC_ALL=C sort -u)
    while IFS= read -r entry; do
      block+=$'\n'"$entry"
    done < <(printf '%s\n' "$@" | { grep '^!' || true; } | LC_ALL=C sort -u)
  fi
  block+=$'\n'"# END $name"

  # Replace between markers. Portable across BSD/GNU: `awk -v block=…` chokes on a
  # multi-line value on BSD/macOS awk ("newline in string"), so reconstruct with sed:
  # [head before BEGIN] + [regenerated block] + [tail after END].
  if grep -qE "$begin_re" "$gitignore"; then
    {
      sed -E "/${begin_re}/,\$d" "$gitignore"
      printf '%s\n' "$block"
      sed -E "1,/${end_re}/d" "$gitignore"
    } > "$gitignore.tmp" && mv "$gitignore.tmp" "$gitignore"
  elif [[ $# -gt 0 ]]; then
    printf '\n%s\n' "$block" >> "$gitignore"
  else
    return 0
  fi
  echo "Updated .gitignore block $name with $# entries"
}

# Skills: rewritten only when something was linked, so a broken checkout with every
# source missing cannot empty the block. `*/skills/<name>` covers the link in every editor
# folder; for a skill whose own source lies one folder under the root (company/skills) it would
# cover the source too, so such a skill gets a re-include entry after the others.
if [[ ${#skill_names[@]} -gt 0 ]]; then
  entries=()
  for skill_name in "${skill_names[@]}"; do
    entries+=("*/skills/$skill_name")
  done
  if [[ ${#reincluded[@]} -gt 0 ]]; then
    entries+=("${reincluded[@]}")
  fi
  # A source reported missing: its skills were not linked, and which entries of the block are its
  # own nothing here knows — so every entry the block holds stays beside this run's ones.
  if [[ ${#missing_skill_sources[@]} -gt 0 ]]; then
    while IFS= read -r entry; do
      entries+=("$entry")
    done < <(gitignore_block_entries "synced-skills")
    echo "⚠ .gitignore block synced-skills keeps its entries — source(s) missing: ${missing_skill_sources[*]}"
  fi
  # One entry once, so the count the block reports is the count it holds.
  deduped=()
  while IFS= read -r entry; do
    deduped+=("$entry")
  done < <(printf '%s\n' "${entries[@]}" | LC_ALL=C sort -u)
  write_gitignore_block "synced-skills" "$BLOCK_HEADER" "${deduped[@]}"
fi

# Agents: `.*/agents/<role>`, which matches the editor folders (their names start with a dot)
# and nothing else. The skills' form `*/<kind>/<name>` would also match `<folder>/agents/<role>`
# — the foundation's roles in the repository that builds the template, which must stay tracked.
# A role a real file blocked keeps the entry the block held (kept_agents, see link_agents).
entries=()
if [[ ${#agent_names[@]} -gt 0 || ${#kept_agents[@]} -gt 0 ]]; then
  for role in ${agent_names[@]+"${agent_names[@]}"} ${kept_agents[@]+"${kept_agents[@]}"}; do
    entries+=(".*/agents/$role")
  done
fi
write_gitignore_block "synced-agents" "$BLOCK_HEADER" ${entries[@]+"${entries[@]}"}

entries=()
if [[ ${#tool_names[@]} -gt 0 || ${#kept_tools[@]} -gt 0 ]]; then
  for slug in ${tool_names[@]+"${tool_names[@]}"} ${kept_tools[@]+"${kept_tools[@]}"}; do
    entries+=("/tools/$slug")
  done
fi
write_gitignore_block "synced-tools" "$BLOCK_HEADER" ${entries[@]+"${entries[@]}"}

echo ""
echo "Departments: ${#departments[@]}${departments[*]+ (${departments[*]})}"
echo "Synced: $synced skills × ${#EDITORS[@]} targets | Skipped: $skipped"
echo "Agents: ${#agent_names[@]} × ${#EDITORS[@]} targets | Tools: ${#tool_names[@]}"
[[ $replaced_copies -eq 0 ]] || echo "Copies of roles replaced by links: $replaced_copies"
echo "Command namespaces: ${#synced_command_ns[@]} | Command files: ${#synced_command_files[@]}"

# --- after the linking -------------------------------------------------------------

remove_old_antigravity_links
after_link

if [[ $conflicts -gt 0 ]]; then
  echo "✗ $conflicts conflict(s) — see the ✗ lines above; nothing in the way was removed"
  exit 1
fi
