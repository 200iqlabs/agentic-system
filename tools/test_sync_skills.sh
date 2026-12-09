#!/usr/bin/env bash
# The tests of the skill-linking tool ship with it in the template:
# tools/skill-links/test_link.sh. This entry point keeps the old command working —
#   bash tools/test_sync_skills.sh
# — and passes the result through. What is covered: the header of test_link.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec bash "$REPO_ROOT/tools/skill-links/test_link.sh" "$@"
