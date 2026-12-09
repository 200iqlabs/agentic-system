# Entry point of this repository for the PowerShell twin of the skill-linking tool, which ships
# with the template: tools/skill-links/link.ps1 (link.sh beside it says what is linked
# where and why). It runs that script with this repository's root and configuration
# (tools/skill-links/config.yaml) and passes its exit code through. Run by hand it links only;
# ./tools/sync-skills.sh from Git Bash also runs the after-link scripts (the rules autoload).

$RepoRoot = Split-Path -Parent $PSScriptRoot
& (Join-Path $RepoRoot 'tools/skill-links/link.ps1') `
    -Root $RepoRoot -Config (Join-Path $RepoRoot 'tools/skill-links/config.yaml') @args
$linked = $?
$code = $LASTEXITCODE
# A script that never ran (it did not parse, say) leaves no exit code; that is a failure, not a 0 (W5).
if (-not $linked -and -not $code) { $code = 2 }
exit $code
