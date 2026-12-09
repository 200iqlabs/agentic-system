# shellcheck shell=bash
# A commit without paths from an agent session — sourced by tools/hooks/pre-commit, never run
# on its own.
#
# Why. Every session on a station shares one index, .git/index. `git commit -- <paths>` takes
# the named paths only; `git add X && git commit -m …` takes everything ANYBODY has staged, and
# `git commit -a` everything changed. On 2026-09-29 one session's plain commit took another
# session's staged files with it (c3f95edba, on origin). A commit through a temporary index, in
# turn, leaves the real one holding older versions of its paths, which the next plain commit
# would put back. Commits naming their paths are the rule here (company/RULES.md → several
# sessions at once); this makes it hold for agents. Decided on 2026-10-03 instead of
# a working tree per conversation.
#
# What. commit_paths_check refuses the commit when all of these hold:
#   - an agent session makes it — CLAUDE_CODE_SESSION_ID is set; a person's commit from an
#     editor or a terminal is left alone;
#   - git builds it from the real index of this working tree — GIT_INDEX_FILE is its index, or
#     its index.lock for `git commit -a`. A commit naming its paths is built from
#     next-index-<pid>.lock and one through a temporary index from that index, so both pass,
#     and so does `git commit --amend --only` (a new message, nothing else);
#   - no merge, cherry-pick, revert or rebase is in progress — concluding one commits the whole
#     index on purpose;
#   - COMMIT_WHOLE_INDEX is not set — the narrow way out for an index a script prepared and says
#     to commit whole; it stays visible in the command, and so in the session's transcript.
# It runs first in the hook, before the slow blocks, and returns 1 to refuse.

_cp_abs() {
  local dir
  dir="$(cd "$(dirname "$1")" 2>/dev/null && pwd -P)" || return 1
  printf '%s/%s\n' "$dir" "$(basename "$1")"
}

commit_paths_check() {
  [[ -n "${CLAUDE_CODE_SESSION_ID:-}" ]] || return 0
  [[ -n "${COMMIT_WHOLE_INDEX:-}" ]] && return 0
  local gitdir="" index="" real="" marker
  gitdir="$(git rev-parse --absolute-git-dir 2>/dev/null)" || return 0
  for marker in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-merge rebase-apply; do
    [[ -e "$gitdir/$marker" ]] && return 0
  done
  index="$(_cp_abs "${GIT_INDEX_FILE:-$gitdir/index}")" || return 0
  real="$(_cp_abs "$gitdir/index")" || return 0
  [[ "$index" == "$real" || "$index" == "$real.lock" ]] || return 0
  echo "✖ pre-commit: commit bez wskazanych ścieżek z sesji agenta — wziąłby wszystko, co ktokolwiek zastagował we wspólnym indeksie tej kopii roboczej, także pliki innych sesji (29.09 tak do jednego commita weszły pliki dwóch sesji). Nic nie zostało zapisane. Wskaż swoje ścieżki: git commit -F - -- <ścieżki> (nowy plik najpierw git add -- <ścieżka>); sam nowy opis ostatniego commita: git commit --amend --only -F -. Indeks przygotowany przez skrypt, który każe zacommitować go w całości: COMMIT_WHOLE_INDEX=1 git commit … (tools/hooks/commit-paths.sh)." >&2
  return 1
}
