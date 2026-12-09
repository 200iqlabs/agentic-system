#!/usr/bin/env bash
# Entry point of this repository for the skill-linking tool, which ships with the template:
# tools/skill-links/ (link.sh, its README says what it links where and why). It runs
# that tool with this repository's root and configuration (tools/skill-links/config.yaml) and
# passes its exit code through, so every reference to ./tools/sync-skills.sh keeps working —
# the git hooks in .githooks/ among them. On Windows the tool delegates to its PowerShell twin.
#
# Run after: git submodule update, adding or moving a skill, moving a department — or
# manually: ./tools/sync-skills.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec bash "$REPO_ROOT/tools/skill-links/link.sh" \
  --root "$REPO_ROOT" --config "$REPO_ROOT/tools/skill-links/config.yaml" "$@"
