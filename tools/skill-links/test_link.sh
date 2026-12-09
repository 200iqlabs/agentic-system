#!/usr/bin/env bash
# Fixture test for link.sh: builds a throwaway repository layout in a temporary directory,
# runs the linking there, and checks what it linked, what it left alone and what it reported.
# Nothing in the real repository is touched.
#
#   bash tools/skill-links/test_link.sh
#
# The tool, the skill validator it reads the sources from, the entity layout module and
# tools/py are copied into each fixture from the template this file lies in; the fixture's own
# configuration declares the department roots (task contract), the repository's own sources
# (validator configuration) and the command sources and after-link script (linking
# configuration). Cases 1-8 put the tool where the repository that builds the template keeps
# it — template/tools/skill-links/, with the foundation's skills in template/skills/ — and case
# 9 where a repository made from the template has it: tools/skill-links/, foundation in skills/.
#
# Covered: both department layouts at once (context/projects/ and departments/), a
# department moving between them, agents and tools of a department, the foundation's roles
# (their folder read from the roles configuration, linked first, their source kept out of
# the .gitignore block, an old-form block rewritten), skipped workspace
# folders, a project without the marker staying invisible, name clashes, real paths in
# the way (an agent blocked in one editor is skipped in all), pruning, the .gitignore blocks
# and a second run changing nothing; an after-link script (a rules autoload) after the linking,
# on the Windows branch too (run on any system through stand-ins for uname, PowerShell and
# cygpath); the company's skills (company/skills): linked in all four editors, searched after
# the template's and the repo-local ones but before the departments', winning a clash with a
# department and losing one with an earlier source, kept visible to git, and a missing
# company/skills reported by nothing; the company's roles (company/agents): left out of the plan
# while the folder is missing, linked in all four editors after the foundation's and before the
# departments', winning a clash with a department; the layout of a repository made from the template, with
# the root found without --root; a configuration the tool cannot read stopping it before it
# links anything, on the Windows branch too; a clone without its external source (a submodule not
# checked out, as in a session in the cloud) leaving both .gitignore files byte for byte, and the
# skills block rewritten again once every source is back; on Windows, a station that cannot create
# a file link (Developer Mode off): the run stops with exit 2 and the way out, links and copies
# nothing, leaves an earlier copy and the .gitignore alone, and links again once the station can;
# a plain copy of a role (an untracked file byte for byte the same, what a checkout copied with its
# ignored files leaves) replaced by a link, recorded or not, a tracked one left alone, and — on the
# .sh only — a file of other content under a recorded name keeping its entry in the block.
#
# On Windows the fixtures are linked by the real link.ps1, which by design makes junctions with
# absolute targets for folders and symbolic links for files, and writes its messages in ASCII.
# There the checks look at the state instead of the form — a junction resolving to the same
# folder, a message equal after `canon` — and on every other system they check exactly what
# link.sh writes. A Windows station that cannot create a file link (Developer Mode off, or no
# PowerShell 7) gets no links at all from link.ps1, by design, so cases 1-12 cannot run there:
# only case 13 does, against the station as it is. Case 13 runs on a station that can link too,
# asking link.ps1 to answer "cannot" with SKILL_LINKS_NO_FILE_LINKS; it is Windows-only, since
# link.sh makes its links with ln -s and never copies.
set -uo pipefail

# The template this file lies in: tools/skill-links/ is two folders under its root, wherever
# the template's files land.
TOOL_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE_SRC="$(cd "$TOOL_SRC/../.." && pwd)"
FAILS=0
pass() { echo "  ok   $1"; }
fail() { echo "  FAIL $1"; FAILS=$((FAILS + 1)); }
check() { if eval "$2"; then pass "$1"; else fail "$1"; fi; }

# install_tool <folder the template's files sit in, relative to the fixture: "template" or "."> —
# the linking tool, the skill validator and the layout module where the template keeps them,
# and tools/py at the root, with the bundled packages beside it.
install_tool() {
  local base="$FX/$1"
  mkdir -p "$base/tools/skill-links" "$base/skills/sa-skill-creator/scripts" "$base/tools/tasks" "$FX/tools"
  cp "$TOOL_SRC/link.sh" "$TOOL_SRC/link.ps1" "$TOOL_SRC/sources.py" "$base/tools/skill-links/"
  cp "$TEMPLATE_SRC/skills/sa-skill-creator/scripts/validate.py" \
     "$TEMPLATE_SRC/skills/sa-skill-creator/scripts/lesson_bank.py" "$base/skills/sa-skill-creator/scripts/"
  cp "$TEMPLATE_SRC/tools/tasks/layout.py" "$base/tools/tasks/"
  cp "$TEMPLATE_SRC/tools/py" "$FX/tools/py"; chmod +x "$FX/tools/py"
  [[ -e "$FX/tools/_vendor" ]] || ln -s "$TEMPLATE_SRC/tools/_vendor" "$FX/tools/_vendor"
}

new_fixture() {
  FX="$(mktemp -d)"
  mkdir -p "$FX/tools/tasks" "$FX/tools/skills" "$FX/tools/skill-links"
  install_tool template
  printf 'departments:\n  roots: [departments, context/projects]\n  marker: box.yaml\n' > "$FX/tools/tasks/schema.yaml"
  printf 'sources:\n  - path: skills\n    kind: local\n  - path: outside-skills/skills\n    kind: external\n' > "$FX/tools/skills/config.yaml"
  printf 'command_namespaces: [outside-skills/commands]\ncommand_files: [template/.claude/commands]\nafter_link: [tools/rules/autoload.py]\n' > "$FX/tools/skill-links/config.yaml"
  mk_skill() { mkdir -p "$FX/$1"; printf -- '---\nname: %s\n---\n' "$(basename "$1")" > "$FX/$1/SKILL.md"; }
  mk_skill template/skills/tasks
  mk_skill skills/own-helper
  mk_skill outside-skills/skills/outside-coach
  mkdir -p "$FX/template/.claude/commands"; echo "# lint" > "$FX/template/.claude/commands/lint.md"
  # the foundation's roles, where the role tool's configuration says they are
  mkdir -p "$FX/tools/roles"; printf '# roles\nfoundation_roles_dir: template/agents\nagents_dir: agents\n' > "$FX/tools/roles/config.yaml"
  mkdir -p "$FX/template/agents"; echo "# foundation role" > "$FX/template/agents/sa-executor.md"
  # old layout department
  mkdir -p "$FX/context/projects/SALES"; printf 'name: SALES\nprefix: sales\n' > "$FX/context/projects/SALES/box.yaml"
  mk_skill context/projects/SALES/skills/sales-day
  mk_skill context/projects/SALES/skills/sales-x-workspace
  mkdir -p "$FX/context/projects/SALES/skills/sales-evals-workspace"
  mkdir -p "$FX/context/projects/SALES/agents"; echo "# role" > "$FX/context/projects/SALES/agents/seller.md"
  mkdir -p "$FX/context/projects/SALES/tools/crm-sync"; echo "print(1)" > "$FX/context/projects/SALES/tools/crm-sync/run.py"
  # a project without the marker must stay invisible
  mk_skill context/projects/RESEARCH/skills/research-invisible
  # new layout department
  mkdir -p "$FX/departments/MEDIA"; printf 'name: MEDIA\nprefix: media\n' > "$FX/departments/MEDIA/box.yaml"
  mk_skill departments/MEDIA/skills/media-graphics
  # tracked real paths in editor dirs
  mkdir -p "$FX/.claude/skills/tracked-skill"; echo x > "$FX/.claude/skills/tracked-skill/SKILL.md"
  mkdir -p "$FX/.claude/agents"; echo x > "$FX/.claude/agents/tracked-agent.md"
  cat > "$FX/.gitignore" <<'EOF'
node_modules/
# BEGIN synced-skills (auto-managed by tools/sync-skills.sh — do not edit manually)
*/skills/stale-entry
# END synced-skills

!template/skills/*
.env
EOF
}

LINK="template/tools/skill-links/link.sh"
run() { (cd "$FX" && bash "$LINK" --root "$FX" > "$FX/.out" 2>&1; echo $? > "$FX/.rc"); RC=$(cat "$FX/.rc"); }
# run_env NAME=value...: the same run with those variables in its environment.
run_env() { (cd "$FX" && env "$@" bash "$LINK" --root "$FX" > "$FX/.out" 2>&1; echo $? > "$FX/.rc"); RC=$(cat "$FX/.rc"); }
resolves() { [[ -L "$FX/$1" && -e "$FX/$1" && "$(cd "$FX/$1" 2>/dev/null && pwd -P)" == "$(cd "$FX/$2" && pwd -P)" ]]; }

# Whether link.sh hands the fixtures to link.ps1 — the same test link.sh makes.
ON_WINDOWS=0
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) ON_WINDOWS=1 ;;
  *) if grep -qi microsoft /proc/version 2>/dev/null; then ON_WINDOWS=1; fi ;;
esac

# On Windows link.ps1 links a file only where the station can create a file link without
# Administrator (Developer Mode) and under PowerShell 7, and stops elsewhere, so whether it links
# anything at all follows from the same question asked the same way.
FILE_LINKS=0
if [[ $ON_WINDOWS -eq 1 ]] && command -v pwsh >/dev/null 2>&1; then
  probe="$(mktemp -d)"; echo x > "$probe/t"
  pwsh -NoProfile -Command "[System.IO.File]::CreateSymbolicLink('$(cygpath -w "$probe/l")', 't') | Out-Null" \
    >/dev/null 2>&1 && FILE_LINKS=1
  rm -rf "$probe"
fi
# windows_file_form <entry>: on Windows a file in an editor is a link, never a copy.
windows_file_form() {
  [[ -L "$FX/$1" ]]
}

# file_resolves <entry> <source file>: a file linked into an editor — a symbolic link to the
# source.
file_resolves() {
  if [[ $ON_WINDOWS -eq 1 ]]; then
    [[ -f "$FX/$1" && "$(cat "$FX/$1")" == "$(cat "$FX/$2")" ]] && windows_file_form "$1"
  else
    [[ -L "$FX/$1" && -f "$FX/$1" && "$(cat "$FX/$1")" == "$(cat "$FX/$2")" ]]
  fi
}

# links_to <entry> <relative value>: the entry is a link holding exactly that relative value. On
# Windows a junction holds an absolute target, so there the entry must lead to what the relative
# value names: a junction to the same folder, a file link to a file of the same content.
links_to() {
  if [[ $ON_WINDOWS -eq 1 ]]; then
    local named
    named="$(dirname "$FX/$1")/$2"
    if [[ -d "$named" ]]; then
      [[ -L "$FX/$1" && "$(cd "$FX/$1" 2>/dev/null && pwd -P)" == "$(cd "$named" && pwd -P)" ]]
    else
      [[ -f "$named" && -f "$FX/$1" && "$(cat "$FX/$1")" == "$(cat "$named")" ]] && windows_file_form "$1"
    fi
  else
    [[ "$(readlink "$FX/$1")" == "$2" ]]
  fi
}

# canon: link.ps1 writes `OK:`, `->`, `x` where link.sh writes `✓`, `→`, `×`, and its `—` reaches
# a console that cannot show it as `-`. On Windows the run's output and the pattern pass through
# this alike; a pattern's leading `^` stays in front of the mark.
canon() {
  sed -E -e 's/\r$//' -e 's/^(\^?)(✓|OK:) /\1OK /' -e 's/→/->/g' -e 's/—/-/g' -e 's/×/x/g'
}
# said <pattern>: a line of the run's output matches the pattern (a basic regular expression).
said() {
  if [[ $ON_WINDOWS -eq 1 ]]; then
    grep -q "$(printf '%s\n' "$1" | canon)" <<< "$(canon < "$FX/.out")"
  else
    grep -q "$1" "$FX/.out"
  fi
}

# Stand-ins for what the script reaches outside the fixture, so the Windows branch runs on any
# system: uname names the platform, pwsh.exe is the PowerShell part, cygpath converts its path.
# tools/py is the real entry point; autoload.py reports its arguments and exits as told.
stub_platform() {
  mkdir -p "$FX/.bin" "$FX/tools/rules"
  printf '#!/bin/sh\necho "$STUB_UNAME"\n' > "$FX/.bin/uname"
  printf '#!/bin/sh\necho "PowerShell part: $*"\nexit "$STUB_PS_RC"\n' > "$FX/.bin/pwsh.exe"
  printf '#!/bin/sh\nfor a; do :; done\necho "$a"\n' > "$FX/.bin/cygpath"
  chmod +x "$FX/.bin/"*
  printf 'import os, sys\nprint("autoload:", " ".join(sys.argv[1:]))\nsys.exit(int(os.environ["STUB_AUTOLOAD_RC"]))\n' > "$FX/tools/rules/autoload.py"
}
# run_on <uname> <PowerShell exit code> <autoload exit code>
run_on() {
  (cd "$FX" && env PATH="$FX/.bin:$PATH" STUB_UNAME="$1" STUB_PS_RC="$2" STUB_AUTOLOAD_RC="$3" \
    bash "$LINK" --root "$FX" > "$FX/.out" 2>&1; echo $? > "$FX/.rc"); RC=$(cat "$FX/.rc")
}
line_of() {
  if [[ $ON_WINDOWS -eq 1 ]]; then
    grep -n "$(printf '%s\n' "$1" | canon)" <<< "$(canon < "$FX/.out")" | head -1 | cut -d: -f1
  else
    grep -n "$1" "$FX/.out" | head -1 | cut -d: -f1
  fi
}

# Case 13, a function so that a Windows station that cannot link files can run it alone (below).
# stops_without_file_links natural: the station is asked as it is, and cannot.
# stops_without_file_links forced <developer-mode|powershell>: link.ps1 is told to answer "cannot"
# (SKILL_LINKS_NO_FILE_LINKS), on a station that can, and then the same station is run as it is.
stops_without_file_links() {
  local mode="$1" kind="${2:-developer-mode}"
  new_fixture
  # what an earlier version left on a station that could not link: a copy of a role, recorded
  # in the block the tool wrote
  printf '\n# BEGIN synced-agents (auto-managed by tools/sync-skills.sh — do not edit manually)\n.*/agents/seller.md\n# END synced-agents\n' >> "$FX/.gitignore"
  cp "$FX/context/projects/SALES/agents/seller.md" "$FX/.claude/agents/seller.md"
  cp "$FX/.gitignore" "$FX/.gitignore.before"
  if [[ "$mode" == forced ]]; then run_env SKILL_LINKS_NO_FILE_LINKS="$kind"; else run; fi
  check "$mode: exit 2, not 0 and not a copy-and-carry-on" '[[ $RC -eq 2 ]]'
  check "$mode: says it is the file links, and what to run again" 'grep -q -F "cannot create file links" "$FX/.out" && grep -q -F "bash tools/sync-skills.sh" "$FX/.out"'
  if [[ "$mode" == natural || "$kind" == developer-mode ]]; then
    check "$mode: names Developer Mode or PowerShell 7 as the way out" 'grep -q -F "Developer Mode" "$FX/.out" || grep -q -F "PowerShell 7" "$FX/.out"'
  fi
  if [[ "$mode" == forced && "$kind" == developer-mode ]]; then
    check "$mode: says where to turn Developer Mode on" 'grep -q -F "Windows Settings > System > For developers > Developer Mode" "$FX/.out" && grep -q -F "ms-settings:developers" "$FX/.out"'
  fi
  if [[ "$mode" == forced && "$kind" == powershell ]]; then
    check "$mode: says to install PowerShell 7" 'grep -q -F "Install PowerShell 7" "$FX/.out"'
  fi
  check "$mode: says nothing was linked" 'grep -q -F "Nothing was linked." "$FX/.out"'
  check "$mode: no skill, tool, role or command linked or copied" '[[ ! -e "$FX/.claude/skills/tasks" && ! -e "$FX/.github/skills" && ! -e "$FX/tools/crm-sync" && ! -e "$FX/.cursor/agents" && ! -e "$FX/.claude/agents/sa-executor.md" && ! -e "$FX/.claude/commands/lint.md" ]]'
  check "$mode: the earlier copy is left as it was" '[[ -f "$FX/.claude/agents/seller.md" && ! -L "$FX/.claude/agents/seller.md" && "$(cat "$FX/.claude/agents/seller.md")" == "# role" ]]'
  check "$mode: .gitignore byte for byte" 'cmp -s "$FX/.gitignore" "$FX/.gitignore.before"'
  if [[ "$mode" == forced ]]; then
    run   # the station as it is: it can, so the same repository links, and the copy becomes a link
    check "$mode: once the station can, exit 0 and the copy is replaced by a link" '[[ $RC -eq 0 && -L "$FX/.claude/agents/seller.md" ]] && file_resolves .claude/agents/seller.md context/projects/SALES/agents/seller.md'
  fi
  rm -rf "$FX"
}

# A Windows station that cannot create a file link gets no links from link.ps1, by design (see the
# header), so cases 1-12 cannot run there. Case 13 is what that station can show.
if [[ $ON_WINDOWS -eq 1 && $FILE_LINKS -eq 0 ]]; then
  echo "This Windows station cannot create file links (Developer Mode off, or no PowerShell 7): link.ps1"
  echo "stops here instead of copying, so cases 1-12 are not run; case 13 checks the stop itself."
  echo "== 13. a station that cannot create file links: the run stops (exit 2) with the way out, copies nothing"
  stops_without_file_links natural
  echo
  if [[ $FAILS -eq 0 ]]; then echo "ALL PASSED (case 13 only)"; else echo "$FAILS FAILED"; exit 1; fi
  exit 0
fi

echo "== 1. both layouts, agents, tools, gitignore"
new_fixture
# a Python cache folder beside the department's tools is no tool
mkdir -p "$FX/context/projects/SALES/tools/__pycache__"; echo x > "$FX/context/projects/SALES/tools/__pycache__/run.cpython-312.pyc"
run
check "exit 0" '[[ $RC -eq 0 ]]'
for ed in .claude .github .cursor .agents; do
  check "$ed: department skill (old layout) linked" "resolves $ed/skills/sales-day context/projects/SALES/skills/sales-day"
  check "$ed: department skill (new layout) linked" "resolves $ed/skills/media-graphics departments/MEDIA/skills/media-graphics"
  check "$ed: foundation skill linked" "resolves $ed/skills/own-helper skills/own-helper"
  check "$ed: template skill linked" "resolves $ed/skills/tasks template/skills/tasks"
  check "$ed: private skill linked" "resolves $ed/skills/outside-coach outside-skills/skills/outside-coach"
  check "$ed: agent linked" "file_resolves $ed/agents/seller.md context/projects/SALES/agents/seller.md"
  check "$ed: foundation role linked" "file_resolves $ed/agents/sa-executor.md template/agents/sa-executor.md"
  check "$ed: workspace skipped" "[[ ! -e $FX/$ed/skills/sales-x-workspace && ! -e $FX/$ed/skills/sales-evals-workspace ]]"
  check "$ed: unmarked project invisible" "[[ ! -e $FX/$ed/skills/research-invisible ]]"
done
check "link is relative" "links_to .claude/skills/sales-day ../../context/projects/SALES/skills/sales-day"
check "tool linked at tools/<slug>" "resolves tools/crm-sync context/projects/SALES/tools/crm-sync"
check "tool link relative" "links_to tools/crm-sync ../context/projects/SALES/tools/crm-sync"
check "Python cache folder not linked, not in the tools block" '[[ ! -e "$FX/tools/__pycache__" && ! -L "$FX/tools/__pycache__" ]] && ! grep -q "^/tools/__pycache__$" "$FX/.gitignore"'
check "real skill dir untouched" '[[ ! -L "$FX/.claude/skills/tracked-skill" && -f "$FX/.claude/skills/tracked-skill/SKILL.md" ]]'
check "real agent file untouched" '[[ ! -L "$FX/.claude/agents/tracked-agent.md" ]]'
check "command linked" "file_resolves .claude/commands/lint.md template/.claude/commands/lint.md"
check "skills block rewritten, stale entry gone" '! grep -q stale-entry "$FX/.gitignore" && grep -q "^\*/skills/sales-day$" "$FX/.gitignore" && grep -q "^\*/skills/media-graphics$" "$FX/.gitignore"'
check "re-include stays after skills block" '[[ $(grep -n "^!template/skills/\*$" "$FX/.gitignore" | cut -d: -f1) -gt $(grep -n "^# END synced-skills$" "$FX/.gitignore" | cut -d: -f1) ]]'
check "foundation role link relative" "links_to .claude/agents/sa-executor.md ../../template/agents/sa-executor.md"
check "foundation roles linked before the departments' ones" '[[ -n "$(line_of "agent: sa-executor.md")" && $(line_of "agent: sa-executor.md") -lt $(line_of "agent: seller.md") ]]'
check "agents block appended, editor folders only" 'grep -q "^\.\*/agents/seller.md$" "$FX/.gitignore" && grep -q "^\.\*/agents/sa-executor.md$" "$FX/.gitignore" && ! grep -q "^\*/agents/" "$FX/.gitignore"'
check "tools block appended" 'grep -q "^/tools/crm-sync$" "$FX/.gitignore"'
check "head of .gitignore kept" '[[ "$(head -1 "$FX/.gitignore")" == "node_modules/" ]] && grep -q "^\.env$" "$FX/.gitignore"'
check "summary counts" 'said "^Departments: 2 (departments/MEDIA context/projects/SALES)$" && said "^Synced: 5 skills" && said "^Agents: 2 × 4 targets | Tools: 1$"'
( cd "$FX" && git init -q . && git add -A . >/dev/null 2>&1 )
check "links are ignored by git" '[[ -z "$(cd "$FX" && git status --porcelain --ignored=no -- .claude/skills/sales-day .github/skills/media-graphics .claude/agents/seller.md .agents/agents/sa-executor.md tools/crm-sync)" ]]'
check "department and foundation sources are NOT ignored" '[[ -n "$(cd "$FX" && git ls-files context/projects/SALES/skills/sales-day/SKILL.md departments/MEDIA/skills/media-graphics/SKILL.md context/projects/SALES/agents/seller.md context/projects/SALES/tools/crm-sync/run.py template/agents/sa-executor.md | wc -l | tr -d " " | grep -x 5)" ]]'
cp "$FX/.gitignore" "$FX/.gitignore.first"
run
check "second run idempotent (exit 0, same .gitignore)" '[[ $RC -eq 0 ]] && diff -q "$FX/.gitignore" "$FX/.gitignore.first" >/dev/null'
# a link an earlier run made for the Python cache folder goes, and the folder keeps its files
if [[ $ON_WINDOWS -eq 1 ]]; then
  pwsh -NoProfile -Command "New-Item -ItemType Junction -Path '$(cygpath -w "$FX/tools/__pycache__")' -Target '$(cygpath -w "$FX/context/projects/SALES/tools/__pycache__")' | Out-Null" >/dev/null 2>&1
else
  ln -s ../context/projects/SALES/tools/__pycache__ "$FX/tools/__pycache__"
fi
check "stale Python cache link in place before the run" '[[ -L "$FX/tools/__pycache__" ]]'
run
check "stale Python cache link removed, cache files kept" '[[ $RC -eq 0 && ! -L "$FX/tools/__pycache__" && ! -e "$FX/tools/__pycache__" && -f "$FX/context/projects/SALES/tools/__pycache__/run.cpython-312.pyc" ]]'
rm -rf "$FX"

echo "== 2. move a department between layouts, prune dead links"
new_fixture; run
mkdir -p "$FX/departments"; mv "$FX/context/projects/SALES" "$FX/departments/SALES"; run
check "exit 0 after move" '[[ $RC -eq 0 ]]'
check "skill follows the department" "resolves .cursor/skills/sales-day departments/SALES/skills/sales-day"
check "agent follows" "file_resolves .agents/agents/seller.md departments/SALES/agents/seller.md"
check "tool follows" "resolves tools/crm-sync departments/SALES/tools/crm-sync"
mkdir -p "$FX/.agent/skills" "$FX/.agent/workflows"; ln -s ../../departments/SALES/skills/sales-day "$FX/.agent/skills/sales-day"; echo own > "$FX/.agent/workflows/own.md"; run
check "old Antigravity link removed, a real file kept" '[[ ! -e "$FX/.agent/skills" && -f "$FX/.agent/workflows/own.md" ]]'
rm -rf "$FX/.agent"
rm -rf "$FX/departments/SALES/skills/sales-day" "$FX/departments/SALES/agents" "$FX/departments/SALES/tools"; run
check "removed skill pruned in all editors" '[[ ! -L "$FX/.claude/skills/sales-day" && ! -L "$FX/.github/skills/sales-day" && ! -L "$FX/.cursor/skills/sales-day" && ! -L "$FX/.agents/skills/sales-day" ]]'
check "removed agent pruned" '[[ ! -L "$FX/.claude/agents/seller.md" ]]'
check "removed tool pruned" '[[ ! -L "$FX/tools/crm-sync" ]]'
check "empty agents and tools blocks kept empty" '! grep -q "seller" "$FX/.gitignore" && ! grep -q "crm-sync" "$FX/.gitignore"'
rm -rf "$FX"

echo "== 3. conflicts"
new_fixture
mk_skill skills/media-clash                      # name clash foundation vs department
mk_skill departments/MEDIA/skills/media-clash
mkdir -p "$FX/.github/skills/media-graphics"; echo keep > "$FX/.github/skills/media-graphics/NOTE"   # real dir in the way
mkdir -p "$FX/tools/crm-sync"; echo keep > "$FX/tools/crm-sync/real.py"                                      # real tool in the way
mkdir -p "$FX/departments/SALES"; printf 'name: SALES\n' > "$FX/departments/SALES/box.yaml"         # department in both layouts
mk_skill departments/SALES/skills/sales-new
run
check "exit 1 on conflicts" '[[ $RC -eq 1 ]]'
check "clash: foundation keeps the name" "resolves .claude/skills/media-clash skills/media-clash"
check "clash reported" 'said "skill media-clash is in departments/MEDIA/skills and in skills — kept skills"'
check "real dir in the way untouched" '[[ ! -L "$FX/.github/skills/media-graphics" && -f "$FX/.github/skills/media-graphics/NOTE" ]]'
check "other editors still linked" "resolves .claude/skills/media-graphics departments/MEDIA/skills/media-graphics"
check "real tool untouched" '[[ ! -L "$FX/tools/crm-sync" && -f "$FX/tools/crm-sync/real.py" ]]'
check "department in both layouts: new one used" "resolves .claude/skills/sales-new departments/SALES/skills/sales-new"
check "department in both layouts: reported" 'grep -q "department SALES is in departments/SALES and in context/projects/SALES" "$FX/.out"'
check "old-layout copy not linked" '[[ ! -e "$FX/.claude/agents/seller.md" ]]'
rm -rf "$FX"

echo "== 3b. a real directory where a tool's link was: the entry the block held stays, the .gitignore is not changed"
new_fixture; run
check "3b: tool linked and recorded on the first run" 'grep -q "^/tools/crm-sync$" "$FX/.gitignore"'
cp "$FX/.gitignore" "$FX/.gitignore.first"
rm -rf "$FX/tools/crm-sync"; mkdir -p "$FX/tools/crm-sync"; echo keep > "$FX/tools/crm-sync/real.py"
run
check "3b: exit 1, the real directory untouched" '[[ $RC -eq 1 && ! -L "$FX/tools/crm-sync" && -f "$FX/tools/crm-sync/real.py" ]]'
check "3b: .gitignore byte for byte" 'cmp -s "$FX/.gitignore" "$FX/.gitignore.first"'
check "3b: the kept entry reported" 'said "keeps /tools/crm-sync — it held the entry before"'
rm -rf "$FX"
# a tool the block never held: the real directory is somebody's work, no entry is invented
new_fixture; mkdir -p "$FX/tools/crm-sync"; echo keep > "$FX/tools/crm-sync/real.py"
run
check "3b: a path the block never held gets no entry" '[[ $RC -eq 1 ]] && ! grep -q "crm-sync" "$FX/.gitignore"'
rm -rf "$FX"

echo "== 4. no departments and no foundation roles at all (a template consumer)"
new_fixture; rm -rf "$FX/context" "$FX/departments" "$FX/template/agents"; run
check "exit 0" '[[ $RC -eq 0 ]]'
check "no agents and tools blocks appended" '! grep -q "synced-agents" "$FX/.gitignore" && ! grep -q "synced-tools" "$FX/.gitignore"'
check "no agents dirs created" '[[ ! -d "$FX/.github/agents" && ! -d "$FX/.cursor/agents" ]]'
check "summary says 0 departments" 'grep -q "^Departments: 0$" "$FX/.out"'
rm -rf "$FX"

echo "== 5. a real file under an agent's name blocks that agent in every editor"
new_fixture
mkdir -p "$FX/.cursor/agents"; echo keep > "$FX/.cursor/agents/seller.md"
run
check "exit 1" '[[ $RC -eq 1 ]]'
check "real agent file untouched" '[[ ! -L "$FX/.cursor/agents/seller.md" && "$(cat "$FX/.cursor/agents/seller.md")" == keep ]]'
check "agent linked in no editor" '[[ ! -e "$FX/.claude/agents/seller.md" && ! -e "$FX/.github/agents/seller.md" && ! -e "$FX/.agents/agents/seller.md" ]]'
check "name not recorded in .gitignore" '! grep -q "seller" "$FX/.gitignore"'
check "reported" 'said "agent seller.md from context/projects/SALES not linked — real file in the way: .cursor/agents/seller.md"'
check "the rest still linked" "resolves .claude/skills/sales-day context/projects/SALES/skills/sales-day"
rm -rf "$FX"

echo "== 6. foundation roles: a name clash, no configuration, a quoted value, an old-form block"
new_fixture
echo "# department copy" > "$FX/context/projects/SALES/agents/sa-executor.md"
run
check "clash: exit 1" '[[ $RC -eq 1 ]]'
check "clash: the foundation keeps the name" "file_resolves .claude/agents/sa-executor.md template/agents/sa-executor.md"
check "clash reported" 'said "agent sa-executor.md is in context/projects/SALES and in template/agents — kept template/agents"'
rm -rf "$FX"
new_fixture; rm -f "$FX/tools/roles/config.yaml"; run
check "no configuration: exit 0" '[[ $RC -eq 0 ]]'
check "no configuration: no foundation role linked" '[[ ! -e "$FX/.claude/agents/sa-executor.md" ]]'
check "no configuration: department agent still linked" "file_resolves .claude/agents/seller.md context/projects/SALES/agents/seller.md"
rm -rf "$FX"
new_fixture; printf 'foundation_roles_dir: "template/agents/"  # quoted, trailing slash\n' > "$FX/tools/roles/config.yaml"
printf '\n# BEGIN synced-agents (auto-managed by tools/sync-skills.sh — do not edit manually)\n*/agents/seller.md\n# END synced-agents\n' >> "$FX/.gitignore"
run
check "quoted value: foundation role linked" "file_resolves .cursor/agents/sa-executor.md template/agents/sa-executor.md"
check "old-form block rewritten" '! grep -q "^\*/agents/" "$FX/.gitignore" && grep -q "^\.\*/agents/seller.md$" "$FX/.gitignore" && [[ $(grep -c "^# BEGIN synced-agents" "$FX/.gitignore") -eq 1 ]]'
rm -rf "$FX"

echo "== 7. an after-link script (a rules autoload) runs after the linking, on the Windows branch too"
new_fixture; stub_platform
run_on MINGW64_NT-10.0 0 0
check "Windows: exit 0" '[[ $RC -eq 0 ]]'
check "Windows: PowerShell part ran" 'grep -q "^PowerShell part: .*-File .*template/tools/skill-links/link.ps1 -Root " "$FX/.out"'
check "Windows: autoload ran after it, with --root" '[[ -n "$(line_of "^autoload: --root ")" && $(line_of "^autoload: --root ") -gt $(line_of "^PowerShell part: ") ]]'
run_on MINGW64_NT-10.0 1 0
check "Windows: a PowerShell conflict still runs the autoload and gives exit 1" '[[ $RC -eq 1 ]] && grep -q "^autoload: --root " "$FX/.out"'
run_on MINGW64_NT-10.0 0 1
check "Windows: an autoload failure or conflict gives exit 1 and says so" '[[ $RC -eq 1 ]] && grep -q "autoload.py failed or reported a conflict" "$FX/.out"'
run_on MINGW64_NT-10.0 2 0
check "Windows: PowerShell exit 2 (plan unreadable) ends the run with 2, no autoload" '[[ $RC -eq 2 ]] && ! grep -q "^autoload: " "$FX/.out"'
run_on Linux 0 0
check "POSIX: exit 0 when nothing conflicts" '[[ $RC -eq 0 ]] && grep -q "^autoload: --root " "$FX/.out"'
run_on Linux 0 1
check "POSIX: an autoload conflict gives exit 1" '[[ $RC -eq 1 ]] && grep -q "^autoload: --root " "$FX/.out"'
printf '#!/bin/sh\necho "tools/py: no Python 3.10 or newer found" >&2\nexit 127\n' > "$FX/tools/py"
run_on MINGW64_NT-10.0 0 0
check "no Python: autoload skipped with a warning, exit 0" '[[ $RC -eq 0 ]] && grep -q "no Python found" "$FX/.out"'
check "no Python: tools/py says why" 'grep -q "^tools/py: no Python 3.10 or newer found$" "$FX/.out"'
rm -rf "$FX"

echo "== 8. the company's skills (company/skills): a source of its own, between the repo-local skills and the departments'"
new_fixture
mk_skill company/skills/org-x
mk_skill company/skills/org-x-workspace          # a working folder, even with SKILL.md
mkdir -p "$FX/company/skills/materials"            # a folder without SKILL.md
run
check "exit 0" '[[ $RC -eq 0 ]]'
for ed in .claude .github .cursor .agents; do
  check "$ed: company skill linked" "resolves $ed/skills/org-x company/skills/org-x"
  check "$ed: company workspace and folder without SKILL.md skipped" "[[ ! -e $FX/$ed/skills/org-x-workspace && ! -e $FX/$ed/skills/materials ]]"
done
check "company skill link is relative" "links_to .claude/skills/org-x ../../company/skills/org-x"
check "company skill reported with its source" 'said "^✓ org-x → company/skills/org-x$"'
check "company skill in the skills block" 'grep -q "^\*/skills/org-x$" "$FX/.gitignore" && ! grep -q "org-x-workspace" "$FX/.gitignore"'
check "company skill counted (6 skills)" 'grep -q "^Synced: 6 skills" "$FX/.out"'
check "company skills linked after template and repo-local, before the departments' and the private ones" '
  [[ -n "$(line_of "✓ org-x →")" \
     && $(line_of "✓ tasks →") -lt $(line_of "✓ own-helper →") \
     && $(line_of "✓ own-helper →") -lt $(line_of "✓ org-x →") \
     && $(line_of "✓ org-x →") -lt $(line_of "✓ media-graphics →") \
     && $(line_of "✓ org-x →") -lt $(line_of "✓ sales-day →") \
     && $(line_of "✓ org-x →") -lt $(line_of "✓ outside-coach →") ]]'
( cd "$FX" && git init -q . && git add -A . >/dev/null 2>&1 )
check "company skill source NOT ignored, its links are" '[[ -n "$(cd "$FX" && git ls-files company/skills/org-x/SKILL.md)" && -z "$(cd "$FX" && git status --porcelain --ignored=no -- .claude/skills/org-x .agents/skills/org-x)" ]]'
check "the re-include comes after the block's other entries" '[[ "$(sed -n "/^# BEGIN synced-skills/,/^# END synced-skills/p" "$FX/.gitignore" | tail -2 | head -1)" == "!company/skills/org-x" ]]'
cp "$FX/.gitignore" "$FX/.gitignore.first"
run
check "second run idempotent (exit 0, same .gitignore)" '[[ $RC -eq 0 ]] && diff -q "$FX/.gitignore" "$FX/.gitignore.first" >/dev/null'
rm -rf "$FX"

new_fixture
mk_skill company/skills/media-clash            # the same name in the company and in a department
mk_skill departments/MEDIA/skills/media-clash
mk_skill company/skills/org-y
run
check "company vs department clash: exit 1" '[[ $RC -eq 1 ]]'
check "company vs department clash: the company keeps the name, in every editor" 'resolves .claude/skills/media-clash company/skills/media-clash && resolves .github/skills/media-clash company/skills/media-clash && resolves .cursor/skills/media-clash company/skills/media-clash && resolves .agents/skills/media-clash company/skills/media-clash'
check "company vs department clash: both sources named" 'said "skill media-clash is in departments/MEDIA/skills and in company/skills — kept company/skills"'
check "company vs department clash: the rest still linked, gitignore written" "resolves .claude/skills/org-y company/skills/org-y && resolves .claude/skills/media-graphics departments/MEDIA/skills/media-graphics && grep -q '^\*/skills/org-y\$' $FX/.gitignore"
check "company vs department clash: the clash is reported once" '[[ $(grep -c "skill media-clash is in" "$FX/.out") -eq 1 ]]'
rm -rf "$FX"

new_fixture
mk_skill skills/org-z                            # the same name in the repo-local skills and in the company
mk_skill company/skills/org-z
mk_skill template/skills/org-t                   # ... and in the template and in the company
mk_skill company/skills/org-t
run
check "earlier source wins over the company: exit 1" '[[ $RC -eq 1 ]]'
check "repo-local skill keeps the name" "resolves .claude/skills/org-z skills/org-z"
check "template skill keeps the name" "resolves .claude/skills/org-t template/skills/org-t"
check "both clashes name both sources" 'said "skill org-z is in company/skills and in skills — kept skills" && said "skill org-t is in company/skills and in template/skills — kept template/skills"'
rm -rf "$FX"

new_fixture                                         # no company/skills at all — the usual state
run
check "no company/skills: exit 0" '[[ $RC -eq 0 ]]'
check "no company/skills: no line mentions it" '! grep -q "company/skills" "$FX/.out"'
check "no company/skills: nothing from it in .gitignore or editors" '! grep -q "company/skills" "$FX/.gitignore" && [[ -z "$(find "$FX/.claude/skills" "$FX/.github/skills" -type l -lname "*company*" 2>/dev/null)" ]]'
rm -rf "$FX"
new_fixture; rm -rf "$FX/skills"; run               # a permanent source missing warns; the company one never does
check "missing permanent source warns, missing company/skills does not" 'grep -q "Source not found: skills " "$FX/.out" && ! grep -q "company/skills" "$FX/.out"'
check "that warning leaves the exit code alone" '[[ $RC -eq 0 ]]'
rm -rf "$FX"

echo "== 9. a repository made from the template: the tool in tools/skill-links/, the foundation in skills/"
FX="$(mktemp -d)"
install_tool .
mk_skill() { mkdir -p "$FX/$1"; printf -- '---\nname: %s\n---\n' "$(basename "$1")" > "$FX/$1/SKILL.md"; }
mk_skill skills/sa-tasks
mkdir -p "$FX/departments/EXAMPLE"; printf 'name: EXAMPLE\nprefix: example\n' > "$FX/departments/EXAMPLE/box.yaml"
mk_skill departments/EXAMPLE/skills/example-own-report
mkdir -p "$FX/company"; printf 'prefix: org\n' > "$FX/company/company.yaml"
mk_skill company/skills/org-onboarding
printf 'departments:\n  roots: [departments]\n  marker: box.yaml\n' > "$FX/tools/tasks/schema.yaml"
printf '.env\n' > "$FX/.gitignore"
( cd "$FX" && git init -q . )
(cd "$FX" && bash tools/skill-links/link.sh > "$FX/.out" 2>&1; echo $? > "$FX/.rc"); RC=$(cat "$FX/.rc")
check "exit 0, the root found without --root" '[[ $RC -eq 0 ]]'
for ed in .claude .github .cursor .agents; do
  check "$ed: foundation, department and company skills linked" "resolves $ed/skills/sa-tasks skills/sa-tasks && resolves $ed/skills/example-own-report departments/EXAMPLE/skills/example-own-report && resolves $ed/skills/org-onboarding company/skills/org-onboarding"
done
check "foundation skill link is relative" "links_to .claude/skills/sa-tasks ../../skills/sa-tasks"
check "the validator's own folder is no skill" '[[ ! -e "$FX/.claude/skills/sa-skill-creator" ]]'
check "no command sources: nothing written into .claude/commands/" '[[ ! -e "$FX/.claude/commands" ]]'
check "no agents or tools: no such blocks" '! grep -q "synced-agents" "$FX/.gitignore" && ! grep -q "synced-tools" "$FX/.gitignore"'
( cd "$FX" && git add -A . >/dev/null 2>&1 )
check "every source tracked, every link ignored" '[[ $(cd "$FX" && git ls-files skills/sa-tasks/SKILL.md departments/EXAMPLE/skills/example-own-report/SKILL.md company/skills/org-onboarding/SKILL.md | wc -l | tr -d " ") -eq 3 && -z "$(cd "$FX" && git ls-files .claude .github .cursor .agent)" ]]'
cp "$FX/.gitignore" "$FX/.gitignore.first"
(cd "$FX" && bash tools/skill-links/link.sh > "$FX/.out" 2>&1; echo $? > "$FX/.rc"); RC=$(cat "$FX/.rc")
check "second run idempotent (exit 0, same .gitignore)" '[[ $RC -eq 0 ]] && diff -q "$FX/.gitignore" "$FX/.gitignore.first" >/dev/null'
rm -rf "$FX"

echo "== 10. a configuration the tool cannot read stops it before it links anything"
new_fixture
printf 'command_sources: [x]\n' > "$FX/tools/skill-links/config.yaml"      # a key the tool does not know
run
check "exit 2" '[[ $RC -eq 2 ]]'
check "the key is named" 'grep -q "unknown key(s) in the configuration .*command_sources" "$FX/.out"'
check "nothing linked" '[[ ! -e "$FX/.claude/skills/tasks" && ! -e "$FX/.github/skills" ]]'
rm -rf "$FX"
new_fixture
printf 'sources:\n  - path: skills\n    kind: wrong\n' > "$FX/tools/skills/config.yaml"   # the validator refuses it
run
check "an unreadable validator configuration: exit 2, nothing linked" '[[ $RC -eq 2 && ! -e "$FX/.claude/skills/tasks" ]]'
rm -rf "$FX"

echo "== 11. a clone without its external source changes neither .gitignore"
new_fixture
mkdir -p "$FX/outside-skills/commands/coach"; echo "# go" > "$FX/outside-skills/commands/coach/go.md"
run                                                                       # a full checkout writes both files
check "full checkout: the external skill and its namespace are ignored" 'grep -q "^\*/skills/outside-coach$" "$FX/.gitignore" && grep -q "^/coach/$" "$FX/.claude/commands/.gitignore"'
cp "$FX/.gitignore" "$FX/.gitignore.full"; cp "$FX/.claude/commands/.gitignore" "$FX/.commands.full"
rm -rf "$FX/outside-skills"; run                                         # the submodule is not checked out
check "no external source: exit 0" '[[ $RC -eq 0 ]]'
check "no external source: .gitignore byte for byte" 'cmp -s "$FX/.gitignore" "$FX/.gitignore.full"'
check "no external source: .claude/commands/.gitignore byte for byte" 'cmp -s "$FX/.claude/commands/.gitignore" "$FX/.commands.full"'
check "the run says why the blocks kept their entries" 'said "synced-skills keeps its entries .* source(s) missing: outside-skills/skills" && said "commands/.gitignore keeps its namespace entries .* missing: outside-skills/commands"'
check "the external skill's links are pruned all the same" '[[ ! -L "$FX/.claude/skills/outside-coach" && ! -e "$FX/.claude/skills/outside-coach" ]]'
mk_skill outside-skills/skills/outside-coach; rm -rf "$FX/skills/own-helper"; run   # back, and a skill gone from a present source
check "every skill source again: the block is rewritten and the gone skill drops" '! grep -q "^\*/skills/own-helper$" "$FX/.gitignore" && grep -q "^\*/skills/outside-coach$" "$FX/.gitignore"'
rm -rf "$FX"

echo "== 12. the company's roles (company/agents): linked after the foundation's, before the departments'"
new_fixture
run
check "no company roles folder: nothing about the company's roles in the plan" '[[ $RC -eq 0 ]] && ! grep -q "company/agents" "$FX/.out"'
rm -rf "$FX"
new_fixture
mkdir -p "$FX/company/agents"; echo "# company role" > "$FX/company/agents/org-office.md"
run
check "exit 0" '[[ $RC -eq 0 ]]'
for ed in .claude .github .cursor .agents; do
  check "$ed: company role linked" "file_resolves $ed/agents/org-office.md company/agents/org-office.md"
done
check "company role link relative" "links_to .claude/agents/org-office.md ../../company/agents/org-office.md"
check "company role reported with its folder" 'said "agent: org-office.md → company/agents/org-office.md"'
check "company roles linked after the foundation's, before the departments'" '
  [[ -n "$(line_of "agent: org-office.md")" \
     && $(line_of "agent: sa-executor.md") -lt $(line_of "agent: org-office.md") \
     && $(line_of "agent: org-office.md") -lt $(line_of "agent: seller.md") ]]'
check "company role in the agents block, its source not ignored" 'grep -q "^\.\*/agents/org-office.md$" "$FX/.gitignore" && ! grep -q "^company/agents" "$FX/.gitignore"'
echo "# department copy" > "$FX/context/projects/SALES/agents/org-office.md"
run
check "clash: the company keeps the name over a department" "file_resolves .claude/agents/org-office.md company/agents/org-office.md"
check "clash reported" 'said "agent org-office.md is in context/projects/SALES and in company/agents — kept company/agents"'
rm -rf "$FX"

echo "== 13. a station that cannot create file links: the run stops (exit 2) with the way out, copies nothing"
if [[ $ON_WINDOWS -eq 1 ]]; then
  stops_without_file_links forced developer-mode
  stops_without_file_links forced powershell
else
  echo "  not run: Windows only (link.sh makes its links with ln -s and never copies)"
fi

echo "== 14. a plain copy of a role is replaced by a link; a file in the way keeps the entry the block held"
new_fixture; run                                    # the block now records seller.md and sa-executor.md
cp "$FX/.gitignore" "$FX/.gitignore.first"
SELLER="$FX/context/projects/SALES/agents/seller.md"
# what a checkout copied with its ignored files leaves: the file links turned into files
for ed in .claude .github; do rm -f "$FX/$ed/agents/seller.md"; cp "$SELLER" "$FX/$ed/agents/seller.md"; done
run
check "copies: exit 0" '[[ $RC -eq 0 ]]'
check "copies: replaced by links" 'file_resolves .claude/agents/seller.md context/projects/SALES/agents/seller.md && file_resolves .github/agents/seller.md context/projects/SALES/agents/seller.md'
check "copies: .gitignore byte for byte" 'cmp -s "$FX/.gitignore" "$FX/.gitignore.first"'
if [[ $ON_WINDOWS -eq 0 ]]; then
  check "copies: each replacement reported" '[[ $(grep -c "was a copy of context/projects/SALES/agents/seller.md — replaced by a link" "$FX/.out") -eq 2 ]]'
fi
# a copy of a role whose line the block lacks — a role committed without it
sed -i.bak '/^\.\*\/agents\/seller\.md$/d' "$FX/.gitignore"; rm -f "$FX/.gitignore.bak"
rm -f "$FX/.cursor/agents/seller.md"; cp "$SELLER" "$FX/.cursor/agents/seller.md"
run
check "copy, name not in the block: exit 0, linked, the line written again" '[[ $RC -eq 0 ]] && file_resolves .cursor/agents/seller.md context/projects/SALES/agents/seller.md && grep -q "^\.\*/agents/seller.md$" "$FX/.gitignore"'
# a tracked file is somebody's, whatever its content
sed -i.bak '/^\.\*\/agents\/seller\.md$/d' "$FX/.gitignore"; rm -f "$FX/.gitignore.bak"
( cd "$FX" && git init -q . )
rm -f "$FX/.agents/agents/seller.md"; cp "$SELLER" "$FX/.agents/agents/seller.md"
( cd "$FX" && git add -f .agents/agents/seller.md )
run
check "tracked copy: exit 1, left as it is, the name not recorded" '[[ $RC -eq 1 && -f "$FX/.agents/agents/seller.md" && ! -L "$FX/.agents/agents/seller.md" ]] && ! grep -q "seller" "$FX/.gitignore"'
rm -rf "$FX"
# link.ps1 takes any file whose name the block holds for its own copy and replaces it, so this part
# is the .sh's alone: a file of other content under a recorded name blocks the role, and the entry stays.
if [[ $ON_WINDOWS -eq 0 ]]; then
  new_fixture; run
  cp "$FX/.gitignore" "$FX/.gitignore.first"
  rm -f "$FX/.cursor/agents/seller.md"; echo "edited" > "$FX/.cursor/agents/seller.md"
  run
  check "other content, name in the block: exit 1, the file untouched" '[[ $RC -eq 1 && "$(cat "$FX/.cursor/agents/seller.md")" == edited ]]'
  check "other content, name in the block: .gitignore byte for byte" 'cmp -s "$FX/.gitignore" "$FX/.gitignore.first"'
  check "other content, name in the block: the kept entry reported" 'said "keeps .\*/agents/seller.md — it held the name before"'
  ( cd "$FX" && git init -q . )
  check "other content, name in the block: the file stays ignored" '[[ -z "$(cd "$FX" && git status --porcelain -- .cursor/agents/seller.md)" ]]'
  rm -rf "$FX"
fi

echo
if [[ $FAILS -eq 0 ]]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; exit 1; fi
