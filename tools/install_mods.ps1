<#
.SYNOPSIS
  Installs the hub's mods (mods/, folder marketplace "claude-hub-mods") into Claude Code on this machine.

.DESCRIPTION
  A mod is a function-hook plugin: TypeScript that runs inside Claude Code (a pane, a status line, a row
  above the prompt) and adds nothing to the model's context. What each mod shows: orchestration/09_HUB_MODS.md.

  1. Finds the Claude Code engine: the newest one the Claude desktop app keeps
     (%APPDATA%\Claude\claude-code\<version>\<build>\claude.exe), else `claude` on PATH.
  2. Validates the marketplace and every mod with `claude plugin validate` (read-only); stops on a failure.
  3. Adds <hub>\mods as a folder marketplace, or refreshes it when it is already added from this folder.
     Added from another folder: a stale entry (that folder is gone) is re-pointed here; a live one (another
     hub checkout) is left alone unless -Force.
  4. Installs every plugin marketplace.json lists, for the user scope. Installed ones are left as they are -
     a mod you disabled stays disabled. Nothing else is touched: no other plugin or marketplace is removed,
     disabled or changed.
  5. Prints what it did and the `claude plugin list` lines of the mods.

  A folder-marketplace plugin is read from the folder itself: edit a mod, run /reload-plugins in a session;
  no reinstall. New sessions load the mods; an open session loads them after /reload-plugins.

  Idempotent: run it again at any time. Exit codes: 0 done (or skipped on request), 1 error,
  3 Claude Code not found (nothing changed; run again after installing it).

.PARAMETER WhatIf
  Dry run: finds the engine, validates, reads the current state and prints every command it would run;
  changes nothing.

.PARAMETER Force
  Re-point the marketplace to this hub even when another existing folder holds it.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools\install_mods.ps1
  powershell -ExecutionPolicy Bypass -File tools\install_mods.ps1 -WhatIf

.NOTES
  Skip entirely: set HUB_SKIP_MODS=1 (setup honours it too). Disable one mod later:
  claude plugin disable hub-meter@claude-hub-mods
#>
[CmdletBinding()]
param(
    [switch]$WhatIf,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$MinVersion = [version]'2.1.289'
# The engine prints UTF-8; read it as such (Windows PowerShell defaults to the OEM code page).
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$mode = if ($WhatIf) { 'dry run (nothing is changed)' } else { 'install' }
Write-Host "install_mods: $mode"

if ($env:HUB_SKIP_MODS -eq '1') {
    Write-Host 'HUB_SKIP_MODS=1: mods skipped, nothing changed.'
    exit 0
}

# --- the mods folder, relative to this script --------------------------------------------
$modsDir = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\mods')).Path
$manifestPath = Join-Path $modsDir '.claude-plugin\marketplace.json'
if (-not (Test-Path -LiteralPath $manifestPath)) {
    Write-Error "No marketplace manifest at $manifestPath"
    exit 1
}
$market = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$marketName = [string]$market.name
$plugins = @($market.plugins | ForEach-Object { [string]$_.name })
Write-Host "Mods folder : $modsDir"
Write-Host "Marketplace : $marketName ($($plugins -join ', '))"

# --- the Claude Code engine ---------------------------------------------------------------
$claude = $null
$claudeVersion = $null
$roots = @()
if ($env:APPDATA) { $roots += (Join-Path $env:APPDATA 'Claude\claude-code') }
if ($env:LOCALAPPDATA) { $roots += (Join-Path $env:LOCALAPPDATA 'Claude\claude-code') }
$candidates = @()
foreach ($engineRoot in $roots) {
    if (-not (Test-Path -LiteralPath $engineRoot)) { continue }
    $candidates += @(
        Get-ChildItem -LiteralPath $engineRoot -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^\d+(\.\d+){1,3}$' } |
            ForEach-Object {
                $version = [version]$_.Name
                Get-ChildItem -LiteralPath $_.FullName -Directory -ErrorAction SilentlyContinue | ForEach-Object {
                    $exe = Join-Path $_.FullName 'claude.exe'
                    if (Test-Path -LiteralPath $exe) {
                        [pscustomobject]@{ Version = $version; Path = $exe; Time = (Get-Item -LiteralPath $exe).LastWriteTime }
                    }
                }
            }
    )
}
if ($candidates.Count -gt 0) {
    $best = $candidates | Sort-Object -Property Version, Time -Descending | Select-Object -First 1
    $claude = $best.Path
    $claudeVersion = $best.Version
}
if (-not $claude) {
    $onPath = Get-Command claude -ErrorAction SilentlyContinue
    if ($onPath) {
        $claude = $onPath.Source
        $versionText = (& $claude --version 2>$null) | Out-String
        if ($versionText -match '(\d+\.\d+\.\d+)') { $claudeVersion = [version]$Matches[1] }
    }
}
if (-not $claude) {
    Write-Host 'Claude Code not found (neither the desktop app''s engine nor `claude` on PATH): mods not installed, nothing changed.'
    Write-Host 'Install Claude Desktop or Claude Code, then run this script again.'
    exit 3
}
Write-Host "Engine      : $claude (version $claudeVersion)"
if ($null -eq $claudeVersion -or $claudeVersion -lt $MinVersion) {
    Write-Warning "This engine is older than $MinVersion (or its version is unknown): the mods may not validate or load. Update Claude Desktop / Claude Code."
}

function Invoke-Claude {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$ArgList)
    if ($WhatIf) {
        Write-Host "  would run: claude $($ArgList -join ' ')"
        return
    }
    Write-Host "  run: claude $($ArgList -join ' ')"
    & $claude @ArgList
    if ($LASTEXITCODE -ne 0) { throw "claude $($ArgList -join ' ') failed with exit code $LASTEXITCODE" }
}

function Get-FullPath([string]$Path) {
    if (-not $Path) { return '' }
    try { return [System.IO.Path]::GetFullPath($Path).TrimEnd('\', '/') } catch { return $Path.TrimEnd('\', '/') }
}

function Read-Json([string[]]$ArgList) {
    $text = (& $claude @ArgList 2>$null) | Out-String
    if ($LASTEXITCODE -ne 0 -or -not $text.Trim()) { return @() }
    try { return @($text | ConvertFrom-Json) } catch { return @() }
}

try {
    # --- 1. validate (read-only) ---------------------------------------------------------
    Write-Host ''
    Write-Host 'Validating:'
    foreach ($target in @($modsDir) + @($plugins | ForEach-Object { Join-Path $modsDir $_ })) {
        $out = (& $claude plugin validate $target 2>&1) | Out-String
        if ($LASTEXITCODE -ne 0) {
            Write-Host $out
            throw "claude plugin validate $target failed: nothing was installed."
        }
        Write-Host "  ok  $target"
    }

    # --- 2. the folder marketplace (idempotent) ----------------------------------------
    Write-Host ''
    Write-Host 'Marketplace:'
    $known = Read-Json @('plugin', 'marketplace', 'list', '--json')
    $existing = $known | Where-Object { $_.name -eq $marketName } | Select-Object -First 1
    if ($existing) {
        $declared = ''
        foreach ($field in @('path', 'installLocation', 'source')) {
            $value = [string]$existing.$field
            if ($value -and $value -ne 'directory') { $declared = $value; break }
        }
        if (-not $declared -or ((Get-FullPath $declared) -eq (Get-FullPath $modsDir))) {
            Write-Host "  $marketName already added from this folder; refreshing it"
            Invoke-Claude plugin marketplace update $marketName
        } elseif (-not (Test-Path -LiteralPath $declared) -or $Force) {
            $why = if ($Force) { '-Force' } else { 'that folder no longer exists' }
            Write-Host "  $marketName points at $declared ($why); re-pointing it to $modsDir"
            Invoke-Claude plugin marketplace remove $marketName
            Invoke-Claude plugin marketplace add $modsDir
        } else {
            Write-Warning "$marketName is already added from another hub at $declared - left as it is. Run with -Force to use this hub's mods instead."
        }
    } else {
        Invoke-Claude plugin marketplace add $modsDir
    }

    # --- 3. the plugins (install skips what is already installed) ----------------------
    Write-Host ''
    Write-Host 'Mods:'
    $installed = Read-Json @('plugin', 'list', '--json')
    foreach ($name in $plugins) {
        $id = "$name@$marketName"
        $already = $installed | Where-Object { $_.id -eq $id } | Select-Object -First 1
        if (-not $already) {
            Invoke-Claude plugin install $id --scope user
        } elseif ($already.enabled -eq $false) {
            Write-Host "  $id installed but disabled by you - left disabled (enable: claude plugin enable $id)"
        } else {
            Write-Host "  $id already installed and enabled (read from the folder: edits need only /reload-plugins)"
        }
    }
} catch {
    Write-Host ''
    Write-Host "install_mods: FAILED - $($_.Exception.Message)"
    exit 1
}

# --- 4. what Claude Code now has -----------------------------------------------------------
Write-Host ''
if ($WhatIf) {
    Write-Host 'Dry run finished: nothing was changed.'
    exit 0
}
$after = Read-Json @('plugin', 'list', '--json')
foreach ($name in $plugins) {
    $id = "$name@$marketName"
    $row = $after | Where-Object { $_.id -eq $id } | Select-Object -First 1
    if ($row) { Write-Host "  $id  enabled=$($row.enabled)  scope=$($row.scope)" } else { Write-Host "  $id  NOT INSTALLED" }
}
Write-Host ''
Write-Host 'Done. Restart Claude (or run /reload-plugins in an open session) to load the mods; /meter opens the meter.'
exit 0
