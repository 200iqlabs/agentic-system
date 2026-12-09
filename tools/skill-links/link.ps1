# Windows counterpart of link.sh - the same plan, the same rules, the same .gitignore blocks.
# Read the header of link.sh for what goes where and why.
#
#   pwsh -File tools/skill-links/link.ps1 [-Root <repository>] [-Config <file>]
#
# Two differences are forced by Windows, not chosen:
#   - directories (skills, tools, command namespaces) are linked as junctions, which need
#     no elevated privileges;
#   - files (roles, loose command files) are symbolic links, which the station may create without
#     Administrator only with Developer Mode on (or from an elevated shell) and only under
#     PowerShell 7, whose .NET has the call. Where it cannot, the script STOPS before it links
#     anything - exit 2 and a sentence saying what to turn on - and never copies: a link matters
#     to whoever follows it, the role policy hook and the role's signals find the role's home
#     folder through it, and a copy shows them `.` instead, so roles and departments go
#     unrecognised without a word. Whether the station can is found by trying, in a throwaway
#     folder, the very call that links (Get-FileLinkBlocker), never by reading the registry.
#     A copy an earlier version of this script left is recognised as ours by its entry in the
#     .gitignore block this script writes - which is why a name that shadows a real file is
#     never recorded - and is replaced by a link on the first run of a station that can make one.
#     So is a plain copy of a role - untracked and byte for byte the same as the role - whatever
#     the block holds (link.sh says where such copies come from).
#
# The plan - editors, skill sources in precedence order, departments, the roles of the foundation
# and the company, command sources - comes from sources.py beside this file, which asks the skill validator.
# Python is started through tools/py, a sh script, so this script hands it to Git for Windows'
# sh. The after-link scripts are not run here: link.sh runs them once this script returns.
# Run by hand, this script links only.
param(
    [string]$Root = '',
    [string]$Config = ''
)

$ErrorActionPreference = 'Stop'

# Git for Windows' sh, which can start tools/py. On PATH when this script is started from Git
# Bash; otherwise beside git itself - `git --exec-path` is <git>/mingw64/libexec/git-core.
# bash.exe on PATH is left out on purpose: in System32 it is WSL's, which cannot see these paths.
function Find-PosixShell {
    $command = Get-Command 'sh.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Path }
    $git = Get-Command 'git' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $git) { return $null }
    $ErrorActionPreference = 'Continue'
    # The whole output and the code first, then the first line: Select-Object -First stops the pipeline, and in
    # PowerShell 7.6 $LASTEXITCODE then stays empty in a fresh session (W4).
    $execOut = @(& $git.Path --exec-path 2>$null)
    $execCode = $LASTEXITCODE
    $execPath = $execOut | Select-Object -First 1
    if ($execCode -ne 0 -or -not $execPath) { return $null }
    $base = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent ([string]$execPath).Trim()))
    foreach ($candidate in @((Join-Path $base 'bin/sh.exe'), (Join-Path $base 'usr/bin/sh.exe'))) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
    }
    return $null
}

if (-not $Root) {
    $ErrorActionPreference = 'Continue'
    $rootOut = @(& git -C $PSScriptRoot rev-parse --show-toplevel 2>$null)
    $rootCode = $LASTEXITCODE
    $Root = $rootOut | Select-Object -First 1
    $ErrorActionPreference = 'Stop'
    if ($rootCode -ne 0 -or -not $Root) {
        Write-Output "ERROR: $PSScriptRoot is not inside a git work tree - pass -Root"
        exit 2
    }
}
if (-not (Test-Path -LiteralPath $Root -PathType Container)) {
    Write-Output "ERROR: -Root $Root is not a directory"
    exit 2
}
$RepoRoot = (Resolve-Path -LiteralPath $Root).ProviderPath.TrimEnd('\', '/')
if ($Config) {
    if (-not (Test-Path -LiteralPath $Config -PathType Leaf)) {
        Write-Output "ERROR: -Config $Config is not a file"
        exit 2
    }
    $Config = (Resolve-Path -LiteralPath $Config).ProviderPath
}

$CommandsTargetDir = '.claude/commands'
$GitignorePath = Join-Path $RepoRoot '.gitignore'

[int]$synced = 0
[int]$skipped = 0
[int]$conflicts = 0
[System.Collections.Generic.List[string]]$Editors = @()
[System.Collections.Generic.List[string]]$departments = @()
[System.Collections.Generic.List[object]]$skillSources = @()
[System.Collections.Generic.List[string]]$commandSources = @()
[System.Collections.Generic.List[string]]$commandFileSources = @()
[System.Collections.Generic.List[string]]$reincluded = @()
$SkipPattern = ''
$GitignoreHeader = ''
$CommandsHeader = ''
$FoundationRolesDir = ''
$CompanyRolesDir = ''
$skillOwner = @{}
$agentOwner = @{}
$toolOwner = @{}
# Tools a real path blocked whose entries the synced-tools block already held: their entries stay.
[System.Collections.Generic.List[string]]$keptTools = @()
[System.Collections.Generic.List[string]]$syncedCommandNs = @()
[System.Collections.Generic.List[string]]$syncedCommandFiles = @()
# Sources reported missing: their entries in a .gitignore block are kept, not dropped (link.sh says why).
[System.Collections.Generic.List[string]]$missingSkillSources = @()
[System.Collections.Generic.List[string]]$missingCommandSources = @()

Write-Output '=== skill-links: linking skills, agents, tools and commands ==='

# --- the plan --------------------------------------------------------------------

$sh = Find-PosixShell
if (-not $sh) {
    Write-Output 'ERROR: no sh found to start tools/py (looked on PATH and beside git) - run tools/skill-links/link.sh from Git Bash instead; nothing was linked'
    exit 2
}
$helperArgs = @(
    (Join-Path $RepoRoot 'tools/py').Replace('\', '/'),
    (Join-Path $PSScriptRoot 'sources.py').Replace('\', '/'),
    'list', '--root', $RepoRoot.Replace('\', '/')
)
if ($Config) { $helperArgs += @('--config', $Config.Replace('\', '/')) }

# tools/py starts Python in UTF-8 mode; read its output as UTF-8 too, or a path with a non-ASCII
# letter arrives mangled.
$previousEncoding = $null
try { $previousEncoding = [Console]::OutputEncoding; [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { }
$ErrorActionPreference = 'Continue'
$planLines = @(& $sh @helperArgs)
$planStatus = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($null -ne $previousEncoding) { try { [Console]::OutputEncoding = $previousEncoding } catch { } }

if ($planStatus -ne 0) {
    if ($planStatus -eq 127) {
        Write-Output 'ERROR: no Python found - the skill sources cannot be read; nothing was linked'
    } else {
        Write-Output "ERROR: the linking plan could not be read (sources.py exited $planStatus, see above); nothing was linked"
    }
    exit 2
}

foreach ($rawLine in $planLines) {
    $line = ([string]$rawLine).TrimEnd("`r")
    if (-not $line) { continue }
    $fields = $line -split "`t"
    $value = if ($fields.Count -gt 1) { $fields[1] } else { '' }
    switch -Exact ($fields[0]) {
        'editor' { $Editors.Add($value) }
        'skip' { $SkipPattern = $value }
        'block-header' { $GitignoreHeader = $value }
        'commands-header' { $CommandsHeader = $value }
        'department' {
            $departments.Add($value)
            Write-Output "department: $value"
        }
        'conflict' {
            Write-Output "CONFLICT: $value"
            $conflicts++
        }
        'warn' { Write-Output "WARN: $value" }
        'source' {
            $skillSources.Add([pscustomobject]@{ Path = $value; Kind = $fields[2]; ReportMissing = ($fields[3] -eq 'yes') })
        }
        'roles' { $FoundationRolesDir = $value }
        'company-roles' { $CompanyRolesDir = $value }
        'commands' { $commandSources.Add($value) }
        'command-files' { $commandFileSources.Add($value) }
        default {
            Write-Output "ERROR: sources.py printed a record this script does not know: $($fields[0]) - nothing was linked"
            exit 2
        }
    }
}

if ($Editors.Count -eq 0 -or -not $SkipPattern -or -not $GitignoreHeader -or -not $CommandsHeader) {
    Write-Output 'ERROR: the linking plan from sources.py is incomplete - nothing was linked'
    exit 2
}

# Attributes of the entry itself, or $null when nothing is there. Read without following
# the link, so a junction whose target is gone - a skill that moved to its department -
# still counts as present: Test-Path would call it absent, and New-Item would then fail
# on the name it still occupies.
function Get-EntryAttributes {
    param([Parameter(Mandatory = $true)][string]$Path)
    try { return [System.IO.File]::GetAttributes($Path) } catch { return $null }
}

function Test-IsLink {
    param([Parameter(Mandatory = $true)][string]$Path)
    $attributes = Get-EntryAttributes -Path $Path
    return ($null -ne $attributes) -and (($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
}

# Remove a junction or symlink without following it. Remove-Item -Recurse on a junction
# deletes the TARGET's contents in Windows PowerShell 5.1; Directory.Delete does not.
function Remove-Link {
    param([Parameter(Mandatory = $true)][string]$Path)
    $attributes = Get-EntryAttributes -Path $Path
    if ($null -eq $attributes) { return }
    if (($attributes -band [System.IO.FileAttributes]::Directory) -ne 0) {
        [System.IO.Directory]::Delete($Path, $false)
    } else {
        [System.IO.File]::Delete($Path)
    }
}

function Get-RelativeToRepo {
    param([Parameter(Mandatory = $true)][string]$Path)
    return $Path.Substring($RepoRoot.Length + 1).Replace('\', '/')
}

# Put a junction at $Target. Only a link is ever replaced; a real directory in the way is
# tracked source (or somebody's work) and is never removed.
function Set-Junction {
    param(
        [Parameter(Mandatory = $true)][string]$Target,
        [Parameter(Mandatory = $true)][string]$Source,
        [Parameter(Mandatory = $true)][string]$Label
    )
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Target) | Out-Null
    if ($null -ne (Get-EntryAttributes -Path $Target)) {
        if (-not (Test-IsLink -Path $Target)) {
            # Write-Host, not Write-Output: this function returns a value, and anything
            # written to the output stream would become part of it.
            Write-Host "CONFLICT: $(Get-RelativeToRepo $Target) exists as a real path - not linked ($Label)"
            $script:conflicts++
            return $false
        }
        Remove-Link -Path $Target
    }
    New-Item -ItemType Junction -Path $Target -Target $Source | Out-Null
    return $true
}

# Whether the runtime has the call that makes a file link: PowerShell 7 does, Windows PowerShell
# 5.1 (.NET Framework) does not.
function Test-HasFileLinkCall {
    return $null -ne [System.IO.File].GetMethod('CreateSymbolicLink', [type[]]@([string], [string]))
}

# Why this station cannot create a file link - 'powershell' (the runtime has no such call) or
# 'developer-mode' (Windows refuses it) - or $null when it can; the refusal's own words are left
# in $script:fileLinkDetail. Found by trying: the call Set-FileLink makes, with a relative value,
# in a throwaway folder. Developer Mode, an elevated shell and a policy that withholds the right
# all end in the answer of that call, and the registry says none of them reliably.
# SKILL_LINKS_NO_FILE_LINKS=developer-mode (or =powershell) answers so without asking: the tests'
# way to see the stop on a station that can link.
$script:fileLinkDetail = ''
function Get-FileLinkBlocker {
    if ($env:SKILL_LINKS_NO_FILE_LINKS -in @('developer-mode', 'powershell')) {
        $script:fileLinkDetail = 'simulated by SKILL_LINKS_NO_FILE_LINKS'
        return $env:SKILL_LINKS_NO_FILE_LINKS
    }
    if (-not (Test-HasFileLinkCall)) { return 'powershell' }
    $probe = $null
    try {
        $probe = [System.IO.Path]::Combine([System.IO.Path]::GetTempPath(), 'skill-links-probe-' + [guid]::NewGuid().ToString('N'))
        [System.IO.Directory]::CreateDirectory($probe) | Out-Null
        [System.IO.File]::WriteAllText((Join-Path $probe 'target'), 'x')
        $probeLink = Join-Path $probe 'link'
        [System.IO.File]::CreateSymbolicLink($probeLink, 'target') | Out-Null
        if (-not (Test-IsLink -Path $probeLink)) {
            $script:fileLinkDetail = 'the call returned, but what it made is not a link'
            return 'developer-mode'
        }
        return $null
    } catch {
        $script:fileLinkDetail = $_.Exception.Message
        return 'developer-mode'
    } finally {
        if ($probe) { Remove-Item -LiteralPath $probe -Recurse -Force -ErrorAction SilentlyContinue }
    }
}

# Stop the run, exit 2, with the way out. -Partial: the stop came after some linking (a link the
# probe let through was refused where it was made), so what was linked before stays.
function Stop-NoFileLinks {
    param(
        [Parameter(Mandatory = $true)][string]$Kind,
        [switch]$Partial
    )
    if ($Kind -eq 'powershell') {
        Write-Output 'ERROR: this script runs under Windows PowerShell 5.1, which cannot create file links, and the roles and loose commands must be links, not copies (a copy is not read as the role home, so roles and departments go unrecognised).'
        Write-Output '       Install PowerShell 7 (pwsh; for example: winget install Microsoft.PowerShell), open a new terminal and run again: bash tools/sync-skills.sh'
    } else {
        Write-Output 'ERROR: this Windows station cannot create file links, and the roles and loose commands must be links, not copies (a copy is not read as the role home, so roles and departments go unrecognised).'
        Write-Output '       Turn on Developer Mode (Windows Settings > System > For developers > Developer Mode; the page opens with Win+R, ms-settings:developers), or run from an Administrator shell, then run again: bash tools/sync-skills.sh'
    }
    if ($script:fileLinkDetail) { Write-Output "       (the station said: $($script:fileLinkDetail))" }
    if ($Partial) {
        Write-Output '       Stopped part-way: what was linked before stays, and the next run carries on.'
    } else {
        Write-Output '       Nothing was linked.'
    }
    exit 2
}

# Put a symbolic link at $Target holding $Value - the path relative to the link's folder, as
# link.sh writes it. Never a copy: where the station cannot make a link the run stops
# (Stop-NoFileLinks). What stands at $Target is removed first, so the callers check before calling
# that it is a link or a copy an earlier version wrote, never a real file.
function Set-FileLink {
    param(
        [Parameter(Mandatory = $true)][string]$Target,
        [Parameter(Mandatory = $true)][string]$Value
    )
    if (Test-IsLink -Path $Target) {
        Remove-Link -Path $Target
    } elseif ($null -ne (Get-EntryAttributes -Path $Target)) {
        [System.IO.File]::Delete($Target)
    }
    try {
        # A Windows link resolves backslashes only.
        [System.IO.File]::CreateSymbolicLink($Target, $Value.Replace('/', '\')) | Out-Null
    } catch {
        $script:fileLinkDetail = $_.Exception.Message
        Stop-NoFileLinks -Kind $(if (Test-HasFileLinkCall) { 'developer-mode' } else { 'powershell' }) -Partial
    }
}

# Names this script manages in a .gitignore block, read from the block itself - the only
# record that a file in an editor directory is our copy rather than repo-local source.
function Get-GitignoreBlockEntries {
    param([Parameter(Mandatory = $true)][string]$Name)
    if (-not (Test-Path -LiteralPath $GitignorePath)) { return @() }
    $inside = $false
    $entries = @()
    foreach ($line in (Get-Content -LiteralPath $GitignorePath)) {
        if ($line -match "^# BEGIN $([regex]::Escape($Name))( |$)") { $inside = $true; continue }
        if ($line -match "^# END $([regex]::Escape($Name))$") { $inside = $false; continue }
        if ($inside -and $line.Trim()) { $entries += $line.Trim() }
    }
    return $entries
}

# Rewrite the block "# BEGIN <name> ... # END <name>" with the given entries, sorted in byte
# order (the same block the .sh writes). Re-include entries (starting with `!`) go after the
# others, sorted among themselves: in .gitignore the later pattern wins. A missing block is
# appended only when it has entries, so a repository without department agents or tools never
# grows empty blocks.
function Set-GitignoreBlock {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [string[]]$Entries = @()
    )
    if (-not (Test-Path -LiteralPath $GitignorePath)) { return }

    # An empty pipeline hands this function $null, not an empty array; filter it out, or
    # the block would get a blank entry and the count would say 1.
    $present = @($Entries | Where-Object { $_ } | Sort-Object -Unique)
    $plain = [string[]]@($present | Where-Object { -not $_.StartsWith('!') })
    $negated = [string[]]@($present | Where-Object { $_.StartsWith('!') })
    [System.Array]::Sort($plain, [System.StringComparer]::Ordinal)
    [System.Array]::Sort($negated, [System.StringComparer]::Ordinal)
    $sorted = [string[]]@($plain + $negated)
    $lines = @("# BEGIN $Name ($GitignoreHeader)") + $sorted + @("# END $Name")
    $block = $lines -join "`n"

    $content = Get-Content -LiteralPath $GitignorePath -Raw
    # No `$` anchor after the END marker: with CRLF line endings `$` stops before `\n`
    # and the `\r` would make the marker line miss.
    $pattern = "(?ms)^# BEGIN $([regex]::Escape($Name))(?: [^\r\n]*)?\r?\n.*?^# END $([regex]::Escape($Name))(?=\r?$)"
    if ($content -match $pattern) {
        # `$` in a replacement string is a group reference; double it to keep it literal.
        $content = $content -replace $pattern, $block.Replace('$', '$$')
    } elseif ($sorted.Count -gt 0) {
        $content = $content.TrimEnd("`r", "`n") + "`n`n" + $block + "`n"
    } else {
        return
    }
    Set-Content -LiteralPath $GitignorePath -Value $content -NoNewline
    Write-Output "Updated .gitignore block $Name with $($sorted.Count) entries"
}

function Sync-Skills {
    param(
        [Parameter(Mandatory = $true)][string]$Source,
        [Parameter(Mandatory = $true)][string]$Kind,
        [Parameter(Mandatory = $true)][bool]$ReportMissing
    )
    $sourceDir = Join-Path $RepoRoot $Source
    if (-not (Test-Path -LiteralPath $sourceDir -PathType Container)) {
        if ($ReportMissing) {
            Write-Output "WARN: Source not found: $Source (run git submodule update --init)"
            $script:missingSkillSources.Add($Source)
        }
        return
    }
    # A source of the repository's own skills one folder under the root (company/skills) is
    # matched by `*/skills/<name>` too; the block re-includes its skills (link.sh says why).
    $ownSourceOneDeep = (@('company', 'local', 'department') -contains $Kind) -and (($Source -split '/').Count -eq 2) -and $Source.EndsWith('/skills')

    foreach ($skillDir in (Get-ChildItem -LiteralPath $sourceDir -Directory | Sort-Object Name)) {
        $skillFile = Join-Path $skillDir.FullName 'SKILL.md'
        if ($skillDir.Name -match $SkipPattern -or -not (Test-Path -LiteralPath $skillFile -PathType Leaf)) {
            $script:skipped++
            continue
        }

        if ($script:skillOwner.ContainsKey($skillDir.Name)) {
            $owner = $script:skillOwner[$skillDir.Name]
            Write-Output "CONFLICT: skill $($skillDir.Name) is in $Source and in $owner - kept $owner"
            $script:conflicts++
            continue
        }

        foreach ($editor in $Editors) {
            $target = Join-Path (Join-Path (Join-Path $RepoRoot $editor) 'skills') $skillDir.Name
            Set-Junction -Target $target -Source $skillDir.FullName -Label $Source | Out-Null
        }

        Write-Output "OK: $($skillDir.Name) -> $Source/$($skillDir.Name)"
        $script:skillOwner[$skillDir.Name] = $Source
        if ($ownSourceOneDeep) { $script:reincluded.Add("!$Source/$($skillDir.Name)") }
        $script:synced++
    }
}

# Whether $Path is a plain copy of the role $Source: a file, byte for byte the same as the source,
# and not tracked by git - what a checkout copied with its ignored files leaves where a file link
# was (link.sh says when). A link in its place loses nothing, so it is replaced like our own copy,
# whatever the block records. The caller has checked that $Path is not a link.
function Test-IsUntrackedCopy {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Source
    )
    $attributes = Get-EntryAttributes -Path $Path
    if (($null -eq $attributes) -or (($attributes -band [System.IO.FileAttributes]::Directory) -ne 0)) { return $false }
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $Source -Algorithm SHA256).Hash) {
        return $false
    }
    $ErrorActionPreference = 'Continue'
    & git -C $RepoRoot ls-files --error-unmatch -- (Get-RelativeToRepo $Path) *> $null
    return ($LASTEXITCODE -ne 0)
}

# The role names recorded in the synced-agents block. The block's entries read
# `.*/agents/<role>`; blocks written before 01.10.2026 read `*/agents/<role>`, and are
# recognised too, so the first run after the change still knows its own copies.
function Get-ManagedAgents {
    Get-GitignoreBlockEntries -Name 'synced-agents' | ForEach-Object { $_ -replace '^\.?\*/agents/', '' }
}

# Sync-Agents -Dir <roles folder> -Label <owner> - the label is the department, or the
# folder itself for the foundation's and the company's roles.
function Sync-Agents {
    param(
        [Parameter(Mandatory = $true)][string]$Dir,
        [Parameter(Mandatory = $true)][string]$Label
    )
    $agentsDir = Join-Path $RepoRoot $Dir
    if (-not (Test-Path -LiteralPath $agentsDir -PathType Container)) { return }

    $managed = Get-ManagedAgents

    foreach ($file in (Get-ChildItem -LiteralPath $agentsDir -Filter '*.md' -File | Sort-Object Name)) {
        if ($script:agentOwner.ContainsKey($file.Name)) {
            $owner = $script:agentOwner[$file.Name]
            Write-Output "CONFLICT: agent $($file.Name) is in $Label and in $owner - kept $owner"
            $script:conflicts++
            continue
        }

        # A real file under the role's name in any editor, not recorded as our copy and not a
        # plain copy of the role (Test-IsUntrackedCopy), blocks the agent in all of them.
        # Recording the name anyway would make the next run treat that file as our copy -
        # overwrite it, or delete it once the agent leaves the department. The .sh skips the
        # agent the same way and keeps the entry only for a name the block held already, so
        # both leave the same block.
        $blocked = @()
        foreach ($editor in $Editors) {
            $target = Join-Path (Join-Path (Join-Path $RepoRoot $editor) 'agents') $file.Name
            if (($null -ne (Get-EntryAttributes -Path $target)) -and -not (Test-IsLink -Path $target) -and ($managed -notcontains $file.Name) -and -not (Test-IsUntrackedCopy -Path $target -Source $file.FullName)) {
                $blocked += (Get-RelativeToRepo $target)
            }
        }
        if ($blocked.Count -gt 0) {
            Write-Output "CONFLICT: agent $($file.Name) from $Label not linked - real file in the way: $($blocked -join ', ')"
            $script:conflicts++
            continue
        }

        foreach ($editor in $Editors) {
            $targetDir = Join-Path (Join-Path $RepoRoot $editor) 'agents'
            $target = Join-Path $targetDir $file.Name
            New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
            Set-FileLink -Target $target -Value "../../$Dir/$($file.Name)"
        }

        Write-Output "OK agent: $($file.Name) -> $Dir/$($file.Name)"
        $script:agentOwner[$file.Name] = $Label
    }
}

function Sync-Tools {
    param([Parameter(Mandatory = $true)][string]$Department)
    $toolsDir = Join-Path (Join-Path $RepoRoot $Department) 'tools'
    if (-not (Test-Path -LiteralPath $toolsDir -PathType Container)) { return }

    foreach ($toolDir in (Get-ChildItem -LiteralPath $toolsDir -Directory | Sort-Object Name)) {
        # A Python cache folder is no tool, and a link an earlier run made for it goes (link.sh says why).
        if ($toolDir.Name -eq '__pycache__') {
            $stale = Join-Path (Join-Path $RepoRoot 'tools') $toolDir.Name
            if (Test-IsLink -Path $stale) { Remove-Link -Path $stale }
            continue
        }
        if ($script:toolOwner.ContainsKey($toolDir.Name)) {
            $owner = $script:toolOwner[$toolDir.Name]
            Write-Output "CONFLICT: tool $($toolDir.Name) is in $Department and in $owner - kept $owner"
            $script:conflicts++
            continue
        }
        $target = Join-Path (Join-Path $RepoRoot 'tools') $toolDir.Name
        if (Set-Junction -Target $target -Source $toolDir.FullName -Label "$Department/tools") {
            Write-Output "OK tool: $($toolDir.Name) -> $Department/tools/$($toolDir.Name)"
            $script:toolOwner[$toolDir.Name] = $Department
        } elseif ($script:previousTools -contains "/tools/$($toolDir.Name)") {
            # A real path blocks the tool: its entry stays when the block held it before, so the
            # conflict does not make git see the path in the way (link.sh says why).
            $script:keptTools.Add($toolDir.Name)
            Write-Output "WARN: .gitignore block synced-tools keeps /tools/$($toolDir.Name) - it held the entry before"
        }
    }
}

function Sync-Commands {
    param([Parameter(Mandatory = $true)][string]$Source)
    $sourceDir = Join-Path $RepoRoot $Source

    if (-not (Test-Path -LiteralPath $sourceDir -PathType Container)) {
        Write-Output "SKIP: command namespaces from $Source (not found)"
        $script:missingCommandSources.Add($Source)
        return
    }

    foreach ($ns in (Get-ChildItem -LiteralPath $sourceDir -Directory | Sort-Object Name)) {
        $target = Join-Path (Join-Path $RepoRoot $CommandsTargetDir) $ns.Name

        if ($null -ne (Get-EntryAttributes -Path $target)) {
            # Only ever replace a link we made. A real directory here is a repo-local command
            # namespace tracked in git - deleting it to make room for a link would destroy source.
            if (-not (Test-IsLink -Path $target)) {
                Write-Output "WARN: /$($ns.Name) exists as a real path in $CommandsTargetDir - skipped ($Source)"
                continue
            }
            Remove-Link -Path $target
        }

        New-Item -ItemType Junction -Path $target -Target $ns.FullName | Out-Null

        Write-Output "OK command ns: $($ns.Name) -> $Source/$($ns.Name)"
        $script:syncedCommandNs.Add($ns.Name)
    }
}

# Which loose command files this script manages - read from the .gitignore it generates,
# which is the only record that a given file is a copy rather than repo-local source.
function Get-ManagedCommandFiles {
    $path = Join-Path (Join-Path $RepoRoot $CommandsTargetDir) '.gitignore'
    if (-not (Test-Path -LiteralPath $path)) { return @() }
    return Get-Content -LiteralPath $path |
        Where-Object { $_ -match '^/[^/]+\.md$' } |
        ForEach-Object { $_.TrimStart('/') }
}

function Test-CommandFileManaged {
    param([Parameter(Mandatory = $true)][string]$Name)
    return (Get-ManagedCommandFiles) -contains $Name
}

# Loose command files are linked as files - the run stops where the station cannot make a file
# link, see the header. Returns nothing; the names it placed are collected in $syncedCommandFiles.
function Sync-CommandFiles {
    param([Parameter(Mandatory = $true)][string]$Source)
    $sourceDir = Join-Path $RepoRoot $Source

    if (-not (Test-Path -LiteralPath $sourceDir -PathType Container)) {
        return
    }

    $targetDir = Join-Path $RepoRoot $CommandsTargetDir

    foreach ($file in (Get-ChildItem -LiteralPath $sourceDir -Filter '*.md' -File | Sort-Object Name)) {
        $script:commandFileNames.Add($file.Name)
        $target = Join-Path $targetDir $file.Name

        # Never overwrite a repo-local command tracked in git. Only a file this script
        # wrote before - i.e. one already listed in the generated .gitignore - is fair game.
        if ((Test-Path -LiteralPath $target) -and -not (Test-CommandFileManaged -Name $file.Name)) {
            Write-Output "WARN: /$($file.Name) exists as a real file in $CommandsTargetDir - skipped ($Source)"
            continue
        }

        Set-FileLink -Target $target -Value "../../$Source/$($file.Name)"
        Write-Output "OK command: $($file.Name) -> $Source/$($file.Name)"
        $script:syncedCommandFiles.Add($file.Name)
    }
}

# Drop links whose source no longer exists. Without this, removing a source (a
# submodule, a skill, a department) leaves its links behind pointing at nothing: the
# agent still sees the entry and only finds out it is dead when it tries to read it.
# Only broken links are removed - a real tracked path is never touched.
function Remove-DeadLink {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Dir
    )

    if (-not (Test-Path -LiteralPath $Dir -PathType Container)) {
        return
    }

    foreach ($entry in Get-ChildItem -LiteralPath $Dir -Force) {
        $isLink = ($entry.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0
        if (-not $isLink) {
            continue
        }

        # Windows PowerShell 5.1 returns Target as an array; take the path itself.
        $linkTarget = @($entry.Target)[0]
        # A junction holds an absolute target, a file link the relative one link.sh writes,
        # which leads from the link's own folder, not from where this script runs.
        if ($linkTarget -and -not [System.IO.Path]::IsPathRooted($linkTarget)) {
            $linkTarget = Join-Path (Split-Path -Parent $entry.FullName) $linkTarget
        }
        if ($linkTarget -and (Test-Path -LiteralPath $linkTarget)) {
            continue
        }

        Remove-Link -Path $entry.FullName
        Write-Output "PRUNED dead link: $(Get-RelativeToRepo $entry.FullName)"
    }
}

# --- file links: can this station make them? ---------------------------------------

# Roles and loose commands are files, and a file is linked, never copied (see the header). Ask
# whether the station can before anything is linked, so a station that cannot stops with nothing
# half done. Only when there is a file to link: a repository with no roles and no loose commands
# needs junctions alone.
$fileSourceDirs = @($FoundationRolesDir, $CompanyRolesDir) + @($departments | ForEach-Object { "$_/agents" }) + @($commandFileSources)
$needsFileLinks = $false
foreach ($fileSourceDir in $fileSourceDirs) {
    if (-not $fileSourceDir) { continue }
    $fileSourcePath = Join-Path $RepoRoot $fileSourceDir
    if ((Test-Path -LiteralPath $fileSourcePath -PathType Container) -and
        (Get-ChildItem -LiteralPath $fileSourcePath -Filter '*.md' -File | Select-Object -First 1)) {
        $needsFileLinks = $true
        break
    }
}
if ($needsFileLinks) {
    $fileLinkBlocker = Get-FileLinkBlocker
    if ($fileLinkBlocker) { Stop-NoFileLinks -Kind $fileLinkBlocker }
}

# --- skills, agents, tools ---------------------------------------------------------

foreach ($source in $skillSources) {
    Sync-Skills -Source $source.Path -Kind $source.Kind -ReportMissing $source.ReportMissing
}

$previousAgents = Get-ManagedAgents
$previousTools = @(Get-GitignoreBlockEntries -Name 'synced-tools')
if ($FoundationRolesDir) {
    Sync-Agents -Dir $FoundationRolesDir -Label $FoundationRolesDir
}
if ($CompanyRolesDir) {
    Sync-Agents -Dir $CompanyRolesDir -Label $CompanyRolesDir
}
foreach ($department in $departments) {
    Sync-Agents -Dir "$department/agents" -Label $department
    Sync-Tools -Department $department
}

# Until 2026-11-01 the links for Antigravity went to .agent/, its old folder, which it still reads as a
# fallback. A checkout that links relinks by itself, so the old links go here, and the copies of the
# roles this run linked: nothing else in that folder is ours to remove.
foreach ($old in @('skills', 'agents')) {
    $oldDir = Join-Path (Join-Path $RepoRoot '.agent') $old
    if (-not (Test-Path -LiteralPath $oldDir -PathType Container)) { continue }
    foreach ($entry in Get-ChildItem -LiteralPath $oldDir -Force) {
        if (Test-IsLink -Path $entry.FullName) {
            Remove-Link -Path $entry.FullName
        } elseif (($old -eq 'agents') -and $script:agentOwner.ContainsKey($entry.Name)) {
            Remove-Item -LiteralPath $entry.FullName -Force
        }
    }
}

foreach ($editor in $Editors) {
    Remove-DeadLink -Dir (Join-Path (Join-Path $RepoRoot $editor) 'skills')
    Remove-DeadLink -Dir (Join-Path (Join-Path $RepoRoot $editor) 'agents')
}
Remove-DeadLink -Dir (Join-Path $RepoRoot 'tools')

# A copy of an agent that an earlier version of this script made, whose source is gone, is stale,
# and a copy is not a link, so the dead-link sweep above cannot see it.
foreach ($stale in ($previousAgents | Where-Object { -not $agentOwner.ContainsKey($_) })) {
    foreach ($editor in $Editors) {
        $stalePath = Join-Path (Join-Path (Join-Path $RepoRoot $editor) 'agents') $stale
        if ((Test-Path -LiteralPath $stalePath) -and -not (Test-IsLink -Path $stalePath)) {
            Remove-Item -LiteralPath $stalePath -Force
            Write-Output "PRUNED stale agent copy: $(Get-RelativeToRepo $stalePath)"
        }
    }
}

# --- commands --------------------------------------------------------------------

# Slash commands only apply to Claude Code - no cross-IDE mirroring. A repository with no
# command sources and no generated .gitignore there gets nothing written into .claude/commands/
# - in a repository made from the template that folder is the template's.
$commandsDir = Join-Path $RepoRoot $CommandsTargetDir
$commandsGitignore = Join-Path $commandsDir '.gitignore'
[System.Collections.Generic.List[string]]$commandFileNames = @()
if ($commandSources.Count -gt 0 -or $commandFileSources.Count -gt 0 -or (Test-Path -LiteralPath $commandsGitignore)) {
    New-Item -ItemType Directory -Force -Path $commandsDir | Out-Null
    Remove-DeadLink -Dir $commandsDir

    foreach ($source in $commandSources) {
        Sync-Commands -Source $source
    }
    $previousCommandFiles = @(Get-ManagedCommandFiles)
    foreach ($source in $commandFileSources) {
        Sync-CommandFiles -Source $source
    }

    # A command dropped from its source leaves behind the copy an earlier version of this script
    # made; without this it would keep answering long after the source stopped shipping it. The
    # links die with their source and are pruned above, so both scripts leave the same state.
    foreach ($stale in ($previousCommandFiles | Where-Object { $commandFileNames -notcontains $_ })) {
        $stalePath = Join-Path $commandsDir $stale
        if ((Test-Path -LiteralPath $stalePath) -and -not (Test-IsLink -Path $stalePath)) {
            Remove-Item -LiteralPath $stalePath -Force
            Write-Output "PRUNED stale command copy: $stale"
        }
    }

    # .gitignore for commands - ignore only linked/copied command sources. Repo-local
    # commands stay tracked. A missing folder of namespaces keeps the namespace entries the file
    # holds: which of them it provided, nothing here knows (link.sh says why).
    [System.Collections.Generic.List[string]]$keptCommandNs = @()
    if ($missingCommandSources.Count -gt 0 -and (Test-Path -LiteralPath $commandsGitignore)) {
        foreach ($line in (Get-Content -LiteralPath $commandsGitignore)) {
            if ($line.TrimEnd("`r") -match '^/([^/]+)/$') { $keptCommandNs.Add($Matches[1]) }
        }
        if ($keptCommandNs.Count -gt 0) {
            Write-Output "WARN: $CommandsTargetDir/.gitignore keeps its namespace entries - command source(s) missing: $($missingCommandSources -join ' ')"
        }
    }
    $cmdLines = @($CommandsHeader)
    foreach ($name in (@($syncedCommandNs) + @($keptCommandNs) | Sort-Object -Unique)) {
        $cmdLines += "/$name/"
    }
    foreach ($name in ($syncedCommandFiles | Sort-Object -Unique)) {
        $cmdLines += "/$name"
    }
    Set-Content -LiteralPath $commandsGitignore -Value (($cmdLines -join "`n") + "`n") -NoNewline
    Write-Output "Updated $CommandsTargetDir/.gitignore with $(@($syncedCommandNs | Sort-Object -Unique).Count) namespace(s) and $(@($syncedCommandFiles | Sort-Object -Unique).Count) file(s)"
} else {
    Remove-DeadLink -Dir $commandsDir
}

# --- .gitignore --------------------------------------------------------------------

# Skills: rewritten only when something was linked, so a broken checkout with every
# source missing cannot empty the block. Re-include entries for the repository's own skills
# one folder under the root go after the others (link.sh says why).
if ($skillOwner.Count -gt 0) {
    $skillEntries = @($skillOwner.Keys | ForEach-Object { "*/skills/$_" }) + @($reincluded)
    # A source reported missing: every entry the block holds stays beside this run's ones.
    if ($missingSkillSources.Count -gt 0) {
        $skillEntries += @(Get-GitignoreBlockEntries -Name 'synced-skills')
        Write-Output "WARN: .gitignore block synced-skills keeps its entries - source(s) missing: $($missingSkillSources -join ' ')"
    }
    Set-GitignoreBlock -Name 'synced-skills' -Entries $skillEntries
}
# `.*/agents/<role>` matches the editor folders and nothing else; `*/agents/<role>` would also
# match the foundation's own roles folder and hide its roles from git (link.sh says so too).
Set-GitignoreBlock -Name 'synced-agents' -Entries ($agentOwner.Keys | ForEach-Object { ".*/agents/$_" })
Set-GitignoreBlock -Name 'synced-tools' -Entries (@($toolOwner.Keys) + @($keptTools) | ForEach-Object { "/tools/$_" })

Write-Output ''
Write-Output "Departments: $($departments.Count)$(if ($departments.Count) { " ($($departments -join ' '))" })"
Write-Output "Synced: $synced skills x $($Editors.Count) targets | Skipped: $skipped"
Write-Output "Agents: $($agentOwner.Count) x $($Editors.Count) targets | Tools: $($toolOwner.Count)"
Write-Output "Command namespaces: $($syncedCommandNs.Count) | Command files: $($syncedCommandFiles.Count)"

if ($conflicts -gt 0) {
    Write-Output "CONFLICT: $conflicts conflict(s) - see the CONFLICT lines above; nothing in the way was removed"
    exit 1
}
exit 0
