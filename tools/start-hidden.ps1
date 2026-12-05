# Start a long-lived local process (dev server, API, database) on Windows: detached AND invisible.
#
# Why: a process started from an agent's shell call dies with that call; a bare Start-Process / `start` /
# `cmd /c start` opens a VISIBLE console window on the user's desktop (one per child for some servers).
# Win32_Process.Create with ShowWindow = 0 escapes the agent's job and stays hidden.
# POSIX equivalent: tools/start-hidden.sh.
#
# RAM gate: waits (up to 15 min) while free RAM is below the floor - env HUB_MIN_FREE_RAM_GB, else
# min_free_ram_gb from tmp/_hub/resources.json (python tools/hub_resources.py --write), else 6 GB - and wakes
# tools/stand_reaper.py once so idle stands are stopped. Exit 3 when the floor is never reached: then stop
# your finished stands and try once more; never loop.
#
# For a launch from Python use creationflags CREATE_NO_WINDOW (0x08000000) - NEVER together with
# DETACHED_PROCESS (0x8): with it Windows ignores CREATE_NO_WINDOW and every git/powershell grandchild flashes
# a console window (tools/hub_procs.py spawn_hidden does it right).
#
# Usage (one line, run from the hub root; literal paths, no variables; the allow rule in .claude/settings.json
# matches only `-File tools/start-hidden.ps1`, and the safety guard judges the -CommandLine by every rule):
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools/start-hidden.ps1 `
#     -CommandLine 'cmd.exe /c "npm run dev -- --port 4300 > <hub>\tmp\<stand>\web.log 2>&1"' `
#     -WorkingDirectory '<repo or worktree>'
# Prints the new process id. Stop it later with `taskkill /T /F /PID <id>` - only a pid you started.
param(
  [Parameter(Mandatory = $true)][string]$CommandLine,
  [string]$WorkingDirectory = (Get-Location).Path,
  [double]$MinFreeGb = -1
)
$hub = Split-Path -Parent $PSScriptRoot
$rt = Join-Path $hub 'tmp\_hub'
New-Item -ItemType Directory -Force -Path $rt | Out-Null
if ($MinFreeGb -lt 0) {
  $MinFreeGb = 6
  $prof = Join-Path $rt 'resources.json'
  if (Test-Path $prof) {
    try { $MinFreeGb = [double]((Get-Content -Raw $prof | ConvertFrom-Json).limits.min_free_ram_gb) } catch {}
  }
  if ($env:HUB_MIN_FREE_RAM_GB) { $MinFreeGb = [double]$env:HUB_MIN_FREE_RAM_GB }
}
$deadline = (Get-Date).AddMinutes(15); $woke = $false
while ($true) {
  $freeGb = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 1)
  if ($freeGb -ge $MinFreeGb) { break }
  if (-not $woke) {
    $short = $CommandLine.Substring(0, [math]::Min(120, $CommandLine.Length))
    Add-Content -Path (Join-Path $rt 'stand-gate.log') -Value "$(Get-Date -Format s) wait free=${freeGb}GB floor=${MinFreeGb}GB cmd=$short"
    $py = (Get-Command py -ErrorAction SilentlyContinue)
    if ($py) { $exe = $py.Source; $pre = @('-3') } else { $exe = 'python'; $pre = @() }
    try {
      Start-Process -WindowStyle Hidden -FilePath $exe -ArgumentList ($pre + @((Join-Path $hub 'tools\stand_reaper.py'), '--hook')) -WorkingDirectory $hub | Out-Null
    } catch {}
    $woke = $true
  }
  if ((Get-Date) -gt $deadline) {
    Write-Error "RAM gate: free ${freeGb} GB < ${MinFreeGb} GB after 15 min - NOT started. Stop your finished stands, then start it once more; do not loop."
    exit 3
  }
  Start-Sleep -Seconds 20
}
$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
  CommandLine = $CommandLine; CurrentDirectory = $WorkingDirectory; ProcessStartupInformation = $si
}
if ($r.ReturnValue -ne 0) { Write-Error "Win32_Process.Create failed: $($r.ReturnValue)"; exit 1 }
# Registry: tools/stand_reaper.py stops ONLY processes recorded here (pid + start time), never a user's own
# terminal or editor that merely sits in a worktree.
$sd = Join-Path $rt 'stands'
New-Item -ItemType Directory -Force -Path $sd | Out-Null
$epoch = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
Set-Content -Encoding UTF8 -Path (Join-Path $sd "$($r.ProcessId).txt") -Value @("pid=$($r.ProcessId)", "started=$epoch", "workdir=$WorkingDirectory")
$r.ProcessId
