# shellcheck shell=bash
# The commit-message window of this working copy — sourced by tools/hooks/pre-commit and
# tools/hooks/commit-msg, never run on its own.
#
# Why. `git commit` writes the message to one file per working copy, $GIT_DIR/COMMIT_EDITMSG,
# right after the pre-commit hook; runs the commit-msg hook on it; and then READS THE FILE BACK
# and records whatever it finds there (builtin/commit.c: prepare_to_commit, then "Finally, get
# the commit message" in cmd_commit). Nothing locks that file. When two sessions commit in one
# working copy at once, the second can overwrite the file inside the first one's window: the
# first commit is recorded with the second one's message, and the second then fails on HEAD
# (`cannot lock ref 'HEAD': is at X but expected Y`). The failure is loud, the mislabel is not.
# It happened on 2026-10-02 (8440168af: the task-registry checks under the cloud-session hooks'
# message) and on 2026-09-29 (c3f95edba, already on origin: two sessions' files under one
# judge-round message). A commit naming its paths holds the index lock all the way and cannot
# overlap another such commit, but a commit through a temporary index (GIT_INDEX_FILE) and a
# plain `git add && git commit` without paths hold no lock while their hooks run.
#
# What. Two guards, one per hook:
#   1. commit_window_enter — the LAST step of tools/hooks/pre-commit, after every slow block:
#      takes a lock directory, $GIT_DIR/commit-msg-window.lock, so that no other commit in
#      this working copy can write its message until this one has. Each linked worktree has
#      its own message file and its own lock.
#   2. commit_window_leave — at the end of tools/hooks/commit-msg: releases the lock if this
#      commit holds it. Before that the hook compares the message file with what it held when
#      the hook started (commit_window_intact); a message changed meanwhile means another
#      commit wrote into this one's window — the hook refuses the commit, so it fails loudly
#      instead of being recorded under somebody else's message.
#
# What it never does: hold a commit indefinitely. A lock whose git process is gone (macOS,
# Linux) or which is older than `stale_seconds` is taken over; past `wait_seconds` a commit goes
# on without the lock, and guard 2 still refuses a swapped message. Taking over and going on
# without the lock each print one line and leave an entry in the station's problem journal
# (`tools/py tools/hooks/commit_window.py problems`). Thresholds: tools/hooks/deployment.yaml,
# read only when the window is taken — a commit that does not wait starts no Python.
#
# Not covered: `git commit --no-verify` (runs neither hook), a commit with nothing to commit
# against HEAD (an empty `--amend`, `--allow-empty` — no lock is taken, so none can be left
# behind), and the few milliseconds between the end of commit-msg and git reading the file
# back — a commit that had to wait gives the previous one `grace_seconds` for that read.
# COMMIT_WINDOW_OFF=1 switches the lock (not the check) off on a station.
#
# Windows (Git Bash): bash there sees the git process as parent 1, so a dead owner is found
# by age alone and the owner is told by the index file the commit is built from.

_cw_windows() {
  case "${OSTYPE:-}" in msys*|cygwin*|win*) return 0 ;; esac
  return 1
}

_cw_root() {
  if [[ -n "${REPO_ROOT:-}" ]]; then printf '%s\n' "$REPO_ROOT"; else git rev-parse --show-toplevel; fi
}

# The cold path: thresholds and the problem journal, through tools/py. Never fails the caller.
# The Python of the window runs from the disk, wherever the foundation's hooks lie in this checkout: in
# the root's tools/hooks/ (a repository made from the template) or in tools/hooks/foundation/ (one that
# consumes it from a folder) — this file goes to the template and assumes neither.
_cw_py() {
  local root home script=""
  root="$(_cw_root 2>/dev/null)" || return 1
  for home in tools/hooks tools/hooks; do
    if [[ -f "$root/$home/commit_window.py" ]]; then script="$root/$home/commit_window.py"; break; fi
  done
  [[ -x "$root/tools/py" && -n "$script" ]] || return 1
  "$root/tools/py" "$script" "$@"
}

commit_window_note() {
  _cw_py note "$1" "$2" >/dev/null 2>&1 || true
}

_cw_lock_dir() {
  local gitdir
  gitdir="$(git rev-parse --absolute-git-dir 2>/dev/null)" || return 1
  printf '%s/commit-msg-window.lock\n' "$gitdir"
}

_cw_own() {
  printf 'pid=%s\nindex=%s\nsince=%s\n' "$PPID" "${GIT_INDEX_FILE:-}" "$(date +%s)" \
    > "$1/owner" 2>/dev/null || true
}

# Sets _CW_STALE (1 = take it over) and _CW_SAYS (who holds it, or why it is abandoned).
# Not run in a subshell: the polls without an owner file are counted across calls.
_CW_NO_OWNER=0
_cw_judge() {
  local dir="$1" stale="$2" pid="" since="" now age
  now="$(date +%s)"
  if [[ -f "$dir/owner" ]]; then
    pid="$(sed -n 's/^pid=//p' "$dir/owner" 2>/dev/null || true)"
    since="$(sed -n 's/^since=//p' "$dir/owner" 2>/dev/null || true)"
  fi
  if [[ ! "$since" =~ ^[0-9]+$ ]]; then
    # The holder is between creating the directory and writing its owner file — or died there.
    _CW_NO_OWNER=$((_CW_NO_OWNER + 1))
    if [[ $_CW_NO_OWNER -gt 30 ]]; then
      _CW_STALE=1; _CW_SAYS="blokada bez pliku właściciela od ponad 3 s"
    else
      _CW_STALE=0; _CW_SAYS="właściciel dopiero ją bierze"
    fi
    return 0
  fi
  _CW_NO_OWNER=0
  age=$((now - since))
  if [[ "$pid" =~ ^[0-9]+$ && "$pid" -gt 1 ]] && ! _cw_windows && ! kill -0 "$pid" 2>/dev/null; then
    _CW_STALE=1; _CW_SAYS="proces gita, który ją wziął (pid $pid), już nie żyje"
  elif [[ $age -gt $stale ]]; then
    _CW_STALE=1; _CW_SAYS="trzymana ${age} s, dłużej niż ${stale} s"
  else
    _CW_STALE=0; _CW_SAYS="trzyma ją commit gita o pid ${pid:-?} od ${age} s"
  fi
}

# Rename first, so of several waiters only one takes the abandoned lock away.
_cw_drop() {
  local moved="$1.$2.$$.$RANDOM"
  mv "$1" "$moved" 2>/dev/null || return 1
  rm -rf "$moved" 2>/dev/null || true
}

_cw_wait() {
  local dir="$1" t="" stale="" wait="" grace="" started=$SECONDS said=""
  t="$(_cw_py thresholds 2>/dev/null)" || t=""
  read -r stale wait grace <<<"$t" || true
  if [[ ! "$stale" =~ ^[0-9]+$ || ! "$wait" =~ ^[0-9]+$ ]]; then
    echo "⚠ pre-commit: okno opisu commita jest zajęte, a progów okna nie da się odczytać (tools/hooks/deployment.yaml przez tools/hooks/commit_window.py) — commit idzie bez blokady; hak sprawdzający opis nadal przerwie go, jeśli opis zostanie podmieniony" >&2
    commit_window_note no-thresholds "${t:-brak wyniku}"
    return 0
  fi
  _CW_NO_OWNER=0
  _CW_STALE=0
  _CW_SAYS="nie wiadomo, kto"
  while ! mkdir "$dir" 2>/dev/null; do
    # First, every round: a takeover that keeps failing must not hold the commit for good.
    if [[ $((SECONDS - started)) -ge $wait ]]; then
      echo "⚠ pre-commit: okno opisu commita jest zajęte dłużej niż ${wait} s (${_CW_SAYS}) — commit idzie bez blokady; hak sprawdzający opis nadal przerwie go, jeśli opis zostanie podmieniony" >&2
      commit_window_note wait-timeout "$_CW_SAYS"
      return 0
    fi
    _cw_judge "$dir" "$stale"
    if [[ $_CW_STALE -eq 1 ]] && _cw_drop "$dir" stale; then
      echo "⚠ pre-commit: przejmuję okno opisu commita — ${_CW_SAYS}" >&2
      commit_window_note stale-taken "$_CW_SAYS"
      continue
    fi
    if [[ -z "$said" ]]; then
      echo "pre-commit: czekam na okno opisu commita — w tej kopii roboczej inny commit zapisuje właśnie swój opis (${_CW_SAYS}); najwyżej ${wait} s" >&2
      said=1
    fi
    sleep 0.1
  done
  _cw_own "$dir"
  sleep "${grace:-0}" 2>/dev/null || true
  [[ -n "$said" ]] && echo "pre-commit: okno opisu commita wolne po $((SECONDS - started)) s — commit idzie dalej" >&2
  return 0
}

# The last step of the pre-commit hook. Always returns 0.
commit_window_enter() {
  [[ -n "${COMMIT_WINDOW_OFF:-}" ]] && return 0
  # Nothing for git to commit against HEAD: git stops before the message — or it is an empty
  # amend — and a lock taken now would be left behind with no commit-msg to release it.
  git diff --cached --quiet 2>/dev/null && return 0
  local paths="" dir="" leave=""
  paths="$(git rev-parse --absolute-git-dir --git-path hooks/commit-msg 2>/dev/null)" || return 0
  dir="$(printf '%s\n' "$paths" | sed -n 1p)/commit-msg-window.lock"
  leave="$(printf '%s\n' "$paths" | sed -n 2p)"
  # Only where the commit-msg hook that releases the lock is the one git will run: ours, or the
  # .githooks wrapper that runs it. A stale copy from install.sh would leave every lock behind.
  if [[ ! -f "$leave" ]] || ! grep -qE 'commit_window_leave|tools/hooks/commit-msg' "$leave" 2>/dev/null; then
    echo "⚠ pre-commit: hak sprawdzający opis, który uruchomi git ($leave), nie zwalnia okna opisu commita — commit idzie bez blokady; zainstaluj haki ponownie: bash tools/hooks/install.sh" >&2
    commit_window_note not-wired "$leave"
    return 0
  fi
  if mkdir "$dir" 2>/dev/null; then
    _cw_own "$dir"
    return 0
  fi
  _cw_wait "$dir"
  return 0
}

# What the message file holds, trailing newlines included.
commit_window_read() {
  cat "$1" 2>/dev/null
  printf x
}

# 0 when the message file still holds what commit-msg found at its start.
commit_window_intact() {
  local now
  now="$(commit_window_read "$1")"
  [[ "$now" == "$2" ]]
}

# The end of the commit-msg hook: release the lock if this commit — this git process and the
# index it builds from — took it. Always returns 0.
commit_window_leave() {
  local dir="" pid="" index=""
  dir="$(_cw_lock_dir)" || return 0
  [[ -f "$dir/owner" ]] || return 0
  pid="$(sed -n 's/^pid=//p' "$dir/owner" 2>/dev/null || true)"
  index="$(sed -n 's/^index=//p' "$dir/owner" 2>/dev/null || true)"
  [[ "$pid" == "$PPID" && "$index" == "${GIT_INDEX_FILE:-}" ]] || return 0
  _cw_drop "$dir" released || true
  return 0
}
