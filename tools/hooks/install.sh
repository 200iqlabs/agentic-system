#!/bin/sh
# Install the repo-tracked git hooks. For each one, a small starter goes into the directory
# git runs hooks from; the starter runs the hook file of the working tree git runs it in.
# Re-run safely — it replaces what it installed last time.
#
# Five hooks, all or none:
# - pre-commit keeps the generated sections current, post-commit brings the index up to the
#   commit and runs the close pass (each file says why);
# - commit-msg keeps the title of a commit within the length standard — over 100 characters it
#   warns, over 200 it refuses — and asks for a note to the owner of a task
#   somebody else changes (tools/hooks/commit-msg says why);
# - post-checkout and post-merge relink the skills with tools/sync-skills.sh after a checkout
#   and after a merge, `git pull` included — so that a fresh clone, a new station or a
#   repository made from the foundation keeps its skill links fresh by itself once the normal
#   setup has run this script (item 6). Before that they run Git LFS's own
#   hook of the same name (tools/hooks/post-checkout says why).
#
# Git LFS writes hooks of its own — post-checkout, post-commit, post-merge, pre-push — into
# every repository it touches, a fresh clone included. Its standard hook for a name this
# script installs is replaced, not refused: the hook that takes its place runs Git LFS's
# command itself — tools/hooks/post-checkout and tools/hooks/post-merge do, and for a hook
# file that does not (post-commit) the starter does. Any other hook already in place stops
# the script, as below.
#
# A starter rather than a link or a copy, because it needs none of what those need:
# - no executable bit on the tracked file: the starter runs it with bash. A mode change on
#   a tracked file would be an uncommitted change, and /update-tools skips those;
# - no symbolic links, which Git for Windows does not make (its `ln -s` quietly copies);
# - no reinstall after a hook changes: every commit runs the hook as it is in its own
#   working tree, and a worktree made by `git worktree add` runs its own version.
# Only a change to this script calls for running it again.
#
# It writes nothing, and says why, where writing would break somebody else's setup: hooks
# managed by another tool, a hook it did not write (other than Git LFS's standard one), or a
# repository that is not the one this script belongs to.
#
# POSIX sh on purpose — see tools/README.md, "Portability checklist".

set -eu
# With CDPATH set, `cd` prints the directory it chose, and `$(cd … && pwd)` gets two lines.
unset CDPATH

fail() {
  printf 'error: %s\n' "$1" >&2
  shift
  for line in "$@"; do
    printf '%s\n' "$line" >&2
  done
  echo "Nothing installed." >&2
  exit 1
}

REPO_ROOT=$(cd "$(dirname "$0")/../.." && pwd -P)
cd "$REPO_ROOT"

# The tools belong to the repository whose root holds them. A template kept in a subfolder
# of another repository would otherwise write into that repository's hooks.
prefix=$(git rev-parse --show-prefix 2>/dev/null) ||
  fail "$REPO_ROOT is not inside a git working tree."
if [ -n "$prefix" ]; then
  fail "these tools sit in $prefix of a larger git repository, not at its root." \
    "Installing would replace that repository's own hooks."
fi

# pre-commit keeps the generated sections current; post-commit brings the index up to the
# commit after a commit that names its paths (tools/hooks/post-commit says why); commit-msg
# checks the message (tools/hooks/commit-msg says why); post-checkout and post-merge relink
# the skills (tools/hooks/post-checkout says why). They work as a set, so either all are
# installed or none: every check runs before anything is written, and every starter is built
# before any is moved into place.
HOOKS="pre-commit post-commit commit-msg post-checkout post-merge"
# The hooks Git LFS writes into a repository it touches.
LFS_HOOKS="pre-push post-checkout post-commit post-merge"

hooks_dir=$(git rev-parse --git-path hooks)
default_dir="$(git rev-parse --git-common-dir)/hooks"
mkdir -p "$default_dir"
# core.hooksPath points git at a directory another tool usually manages (husky, a shared
# hooks folder). Writing there would edit that tool's files, and writing into .git/hooks
# would install a hook git never runs. A value that names the default directory is fine.
if hooks_path=$(git config --get core.hooksPath); then
  if [ ! -d "$hooks_dir" ] ||
    [ "$(cd "$hooks_dir" && pwd -P)" != "$(cd "$default_dir" && pwd -P)" ]; then
    fail "core.hooksPath is set to '$hooks_path', so git runs hooks from there, not from $default_dir." \
      "That directory belongs to whatever set it: call tools/hooks/<hook> from its hook of the same name, for each of: $HOOKS."
  fi
fi
HOOKS_DST=$(cd "$hooks_dir" && pwd -P)
lfs_replaced=""

# Whether Git LFS writes a hook of this name.
writes_lfs_hook() {
  case " $LFS_HOOKS " in
    *" $1 "*) return 0 ;;
  esac
  return 1
}

# Whether the file $1 is Git LFS's standard hook named $2, as Git LFS writes it: the shebang,
# a guard that stops when git-lfs is missing (absent in its oldest versions), and the line
# `git lfs <name> "$@"`. A line of anything else makes it somebody's own.
is_lfs_hook() {
  [ -f "$1" ] && [ ! -L "$1" ] || return 1
  awk -v cmd="git lfs $2 \"\$@\"" '
    { sub(/\r$/, "") }
    NR == 1 { if ($0 != "#!/bin/sh") bad = 1; next }
    $0 == cmd { seen = 1; next }
    /^command -v git-lfs >\/dev\/null 2>&1 [|][|] [{].*[}]$/ { next }
    /^[ \t]*$/ { next }
    { bad = 1 }
    END { exit !(seen && !bad) }
  ' "$1"
}

# The starter. Git runs hooks from the root of the working tree, so the path is relative to
# that tree; a tree without the file lets the git operation through. For a name Git LFS writes
# a hook of, the starter first runs Git LFS's command — unless the hook file runs it itself,
# which the starter asks each time, so a hook file that starts or stops doing so needs no
# reinstall.
starter() {
  cat <<EOF
#!/bin/sh
# Written by tools/hooks/install.sh. It runs tools/hooks/$1
# from the working tree git runs it in, so edits to that file take effect the next time git
# runs the hook. Edit that file, not this one: running the installer again overwrites this one.
EOF
  if writes_lfs_hook "$1"; then
    cat <<EOF
# Git LFS writes a $1 hook of its own, and this one stands in its place:
# Git LFS's command runs here when a tracked .gitattributes names filter=lfs and git-lfs is
# on PATH, unless tools/hooks/$1 runs it itself.
if command -v git-lfs >/dev/null 2>&1 &&
  ! grep -q 'git lfs $1' tools/hooks/$1 2>/dev/null &&
  git grep -q -F -e filter=lfs -- .gitattributes '*/.gitattributes' 2>/dev/null; then
  git lfs $1 "\$@" || true
fi
EOF
  fi
  cat <<EOF
if [ ! -f tools/hooks/$1 ]; then
  echo "$1: tools/hooks/$1 is not in this working tree - skipped" >&2
  exit 0
fi
exec bash tools/hooks/$1 "\$@"
EOF
}

for hook in $HOOKS; do
  src="tools/hooks/$hook"
  dst="$HOOKS_DST/$hook"
  [ -f "$src" ] || fail "$src not found."
  # Replace only what this script wrote: a link to the hook file (earlier versions linked),
  # or a file that names this script — the starter, and every earlier copy of the hook —
  # and Git LFS's standard hook of a name it writes, whose command the new hook runs.
  if [ -L "$dst" ]; then
    case $(readlink "$dst") in
      */tools/hooks/"$hook") ;;
      *) fail "$dst is a link this installer did not make." \
        "Call tools/hooks/$hook from what it points to, or remove it and run this script again." ;;
    esac
  elif [ -e "$dst" ] && ! grep -q 'tools/hooks/install.sh' "$dst"; then
    if writes_lfs_hook "$hook" && is_lfs_hook "$dst" "$hook"; then
      lfs_replaced="$lfs_replaced $hook"
    else
      fail "$dst is a hook this installer did not write — another tool's, or your own." \
        "Call tools/hooks/$hook from it, or move it away and run this script again."
    fi
  fi
done

# Built under temporary names and moved over the old hooks only once all are complete, so a
# run that fails half-way leaves the previous hooks in place rather than none, or part of the set.
remove_temps() {
  for hook in $HOOKS; do
    rm -f "$HOOKS_DST/$hook.install.$$"
  done
}
for hook in $HOOKS; do
  tmp="$HOOKS_DST/$hook.install.$$"
  rm -f "$tmp"
  if ! starter "$hook" >"$tmp" 2>/dev/null; then
    remove_temps
    fail "cannot write into $HOOKS_DST." "The previous hooks, if any, are left as they were."
  fi
  chmod +x "$tmp" 2>/dev/null || true
  if [ ! -x "$tmp" ]; then
    remove_temps
    fail "the new hook in $HOOKS_DST cannot be made executable, and git would skip it." \
      "The previous hooks, if any, are left as they were."
  fi
done

installed=0
for hook in $HOOKS; do
  mv -f "$HOOKS_DST/$hook.install.$$" "$HOOKS_DST/$hook"
  case " $lfs_replaced " in
    *" $hook "*) note="; in place of Git LFS's own hook, whose command it runs" ;;
    *) note="" ;;
  esac
  echo "installed: $HOOKS_DST/$hook (runs tools/hooks/$hook of the working tree$note)"
  installed=$((installed + 1))
done

echo
echo "Git hooks installed ($installed). A change to a hook file takes effect the next time git"
echo "runs it; run this script again only when it changes itself."
