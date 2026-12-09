<#
Personal Agent installer for Windows. EXPERIMENTAL: best effort, far less tested than install.sh on macOS.

    powershell -ExecutionPolicy Bypass -File .\install.ps1            install or update the core and Hermes
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -Node      also set this PC up as a node (apps\windows)
    powershell -ExecutionPolicy Bypass -File .\install.ps1 -NoTask    do not register the logon task

What it does, and nothing else:
  1. installs uv (the Python package manager) for this user if it is missing
  2. clones stock Hermes Agent at a pinned release into %USERPROFILE%\.personal-agent\hermes, with its own venv
  3. copies core\, plugin\ and agents\ to %USERPROFILE%\.personal-agent\app and installs the plugin into
     Personal Agent's own Hermes home (%USERPROFILE%\.personal-agent\hermes-home)
  4. registers a per-user Scheduled Task, "Personal Agent Core", that starts the core when you log on

It needs no administrator rights. It never reads or writes any other Hermes install, never runs
`hermes gateway` / `hermes update`, and never stores an API key in a file: the setup wizard keeps your key in
Windows Credential Manager (through the `keyring` package).
#>
[CmdletBinding()]
param(
    [switch]$Node,
    [switch]$NoTask
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$HermesRepo = 'https://github.com/NousResearch/hermes-agent.git'
$HermesTag = 'v2026.9.24'
$HermesExtras = 'anthropic,mcp'
$PyVersion = '3.12'                     # Hermes supports 3.11-3.13; uv fetches this one if it is not installed
$CoreTask = 'Personal Agent Core'
$NodeTask = 'Personal Agent Node'

$Repo = $PSScriptRoot
$PaHome = if ($env:PA_HOME) { $env:PA_HOME } else { Join-Path $env:USERPROFILE '.personal-agent' }
$AppSupport = if ($env:PA_APP_SUPPORT) { $env:PA_APP_SUPPORT } else { Join-Path $env:LOCALAPPDATA 'PersonalAgent' }
$HermesDir = Join-Path $PaHome 'hermes'
$HermesHomeDir = Join-Path $PaHome 'hermes-home'
$Runtime = Join-Path $PaHome 'app'
$Venv = Join-Path $HermesDir 'venv'
$Py = Join-Path $Venv 'Scripts\python.exe'
$Utf8 = New-Object System.Text.UTF8Encoding $false      # no BOM: Python's json.load and YAML readers expect none

function Say([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }
function Warn([string]$Text) { Write-Host "!!  $Text" -ForegroundColor Yellow }
function Die([string]$Text) { Write-Host "xx  $Text" -ForegroundColor Red; exit 1 }

# Run a native program and return only its exit code; its output goes to the screen. Under 'Stop', Windows
# PowerShell 5.1 can turn a program's stderr lines into terminating errors even when it succeeds, so the
# preference is relaxed for the call. Returning the output as well would make the result an array.
function Invoke-Native([scriptblock]$Block) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = 0
    try { & $Block 2>&1 | ForEach-Object { Write-Host "    $_" } } finally { $ErrorActionPreference = $old }
    return [int]$global:LASTEXITCODE
}

function Write-Text([string]$Path, [string]$Text) {
    [IO.File]::WriteAllText($Path, $Text, $Utf8)
}

# Mirror a folder, leaving out caches and tests. robocopy exit codes 0-7 mean success (8 and up are failures).
function Copy-Tree([string]$From, [string]$To) {
    New-Item -ItemType Directory -Force $To | Out-Null
    $code = Invoke-Native { robocopy $From $To /MIR /XD __pycache__ tests .pytest_cache /XF *.pyc /NFL /NDL /NJH /NJS /NP }
    if ($code -ge 8) { Die "copying $From to $To failed (robocopy exit $code)" }
}

# ---- 0. prerequisites ------------------------------------------------------------------------------------------------
if ($env:OS -ne 'Windows_NT') { Die 'This installer is for Windows. On macOS use ./install.sh.' }
foreach ($need in @('core\server.py', 'core\requirements.txt', 'plugin\personal_agent', 'agents')) {
    if (-not (Test-Path (Join-Path $Repo $need))) { Die "Run this from the Personal Agent folder ($need is missing)." }
}
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Die 'git is missing. Install it (winget install --id Git.Git -e, or https://git-scm.com/download/win), then run this again.'
}
Warn 'Windows support is experimental. Please report what breaks.'

$Uv = (Get-Command uv -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
if (-not $Uv) {
    $candidate = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
    if (-not (Test-Path $candidate)) {
        Say 'Installing uv for this user (from astral.sh)'
        $code = Invoke-Native { powershell -NoProfile -ExecutionPolicy Bypass -Command 'irm https://astral.sh/uv/install.ps1 | iex' }
        if ($code -ne 0 -or -not (Test-Path $candidate)) {
            Die 'Installing uv failed. Install it by hand (https://docs.astral.sh/uv/), then run this again.'
        }
    }
    $Uv = $candidate
}

New-Item -ItemType Directory -Force $PaHome, $AppSupport, (Join-Path $AppSupport 'logs'), (Join-Path $HermesHomeDir 'plugins') | Out-Null

# Updating: stop a running core (and node) first, so the new copy is what starts, not the old process kept alive.
foreach ($task in @($CoreTask, $NodeTask)) {
    try { Stop-ScheduledTask -TaskName $task -ErrorAction Stop } catch { }
}

# ---- 1. stock Hermes Agent, pinned ---------------------------------------------------------------------------------
if (Test-Path (Join-Path $HermesDir '.git')) {
    $current = ''
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $current = (& git -C $HermesDir describe --tags --exact-match 2>$null) } finally { $ErrorActionPreference = $old }
    if ("$current".Trim() -ne $HermesTag) {
        Say "Updating Hermes Agent to $HermesTag"
        if ((Invoke-Native { git -C $HermesDir fetch --depth 1 origin tag $HermesTag }) -ne 0) { Die 'git fetch failed' }
        if ((Invoke-Native { git -C $HermesDir -c advice.detachedHead=false checkout $HermesTag }) -ne 0) { Die 'git checkout failed' }
    }
} else {
    Say "Downloading Hermes Agent $HermesTag"
    if ((Invoke-Native { git clone --depth 1 --branch $HermesTag -c advice.detachedHead=false $HermesRepo $HermesDir }) -ne 0) {
        Die 'Downloading Hermes Agent failed (check your internet connection).'
    }
}

Say 'Installing Hermes into its own environment'
if ((Invoke-Native { & $Uv venv --quiet --allow-existing --python $PyVersion $Venv }) -ne 0) { Die 'Creating the Python environment failed.' }
if ((Invoke-Native { & $Uv pip install --quiet --python $Py -e "$HermesDir[$HermesExtras]" }) -ne 0) { Die 'Installing Hermes failed.' }
# The core runs in the same environment; add what it needs beyond Hermes (keyring among them, for the keys).
if ((Invoke-Native { & $Uv pip install --quiet --python $Py -r (Join-Path $Repo 'plugin\requirements.txt') -r (Join-Path $Repo 'core\requirements.txt') }) -ne 0) {
    Die "Installing the core's packages failed."
}

# ---- 2. Personal Agent's own Hermes home + plugin ------------------------------------------------------------------
Say 'Installing the Personal Agent plugin'
Copy-Tree (Join-Path $Repo 'plugin') (Join-Path $Runtime 'plugin')
Copy-Tree (Join-Path $Runtime 'plugin\personal_agent') (Join-Path $HermesHomeDir 'plugins\personal_agent')
$config = Join-Path $HermesHomeDir 'config.yaml'
if (-not (Test-Path $config)) {
    # A first config: our plugin on, approvals asked through the app. The plugin's approval hook waits up to 300 s
    # for a person, so hook callbacks get longer than that. The model block is written by the setup wizard (it never
    # holds a key).
    Write-Text $config ("plugins:`n  enabled:`n    - personal_agent`n  hook_callback_timeout: 330`n" +
                        "approvals:`n  mode: manual`n  timeout: 300`n")
}
if (-not (Test-Path (Join-Path $HermesHomeDir 'SOUL.md'))) {
    # A neutral starting persona; the setup wizard rewrites it with the name and personality you pick.
    Push-Location (Join-Path $Repo 'core')
    try {
        $code = Invoke-Native { & $Py -c "import sys, personas; personas.write_soul(sys.argv[1], 'Personal Agent', 'friendly')" $HermesHomeDir }
    } finally { Pop-Location }
    if ($code -ne 0) { Die 'Writing the starting persona failed.' }
}

# ---- 3. the core ---------------------------------------------------------------------------------------------------
Say 'Installing the core'
Copy-Tree (Join-Path $Repo 'core') (Join-Path $Runtime 'core')
Copy-Tree (Join-Path $Repo 'agents') (Join-Path $Runtime 'agents')

$info = [ordered]@{
    repo = $Repo; hermes_tag = $HermesTag; hermes_dir = $HermesDir; hermes_home = $HermesHomeDir
    hermes_python = $Py; core_python = $Py; runtime = $Runtime
}
Write-Text (Join-Path $PaHome 'install.json') (($info | ConvertTo-Json) + "`n")

# The task runs this launcher: it sets Personal Agent's own paths, drops any HERMES_HOME inherited from another
# install, and runs the core in a hidden window until it exits, passing its exit code on so the task can restart a
# core that crashed. python.exe, not pythonw.exe: under pythonw there is no stderr at all, and the core's logging
# setup expects one. PA_CWD and PA_CORE_LAN match what the macOS launch agent sets.
$launchDir = Join-Path $AppSupport 'launch'
New-Item -ItemType Directory -Force $launchDir | Out-Null
function New-Launcher([string]$Path, [string]$Script, [string]$WorkDir, [string]$Arguments = '') {
    $q = { param($s) "'" + ($s -replace "'", "''") + "'" }
    $argList = '"' + $Script + '"' + $(if ($Arguments) { " $Arguments" } else { '' })
    $text = @(
        '# Generated by Personal Agent''s install.ps1. Do not edit; run install.ps1 again to refresh.'
        '$ErrorActionPreference = ''Stop'''
        "`$env:PA_HOME = $(& $q $PaHome)"
        "`$env:PA_APP_SUPPORT = $(& $q $AppSupport)"
        "`$env:PA_HERMES_HOME = $(& $q $HermesHomeDir)"
        "`$env:PA_CWD = $(& $q $Runtime)"
        '$env:PA_CORE_LAN = ''1'''
        'Remove-Item Env:HERMES_HOME -ErrorAction SilentlyContinue'
        ("`$p = Start-Process -FilePath $(& $q $Py) -ArgumentList $(& $q $argList) -WorkingDirectory " +
         "$(& $q $WorkDir) -WindowStyle Hidden -PassThru -Wait")
        'exit $p.ExitCode'
    ) -join "`r`n"
    Write-Text $Path ($text + "`r`n")
}
$coreLauncher = Join-Path $launchDir 'pa-core.ps1'
New-Launcher $coreLauncher (Join-Path $Runtime 'core\server.py') $Runtime

function Register-LogonTask([string]$Name, [string]$Launcher) {
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Launcher`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -RestartInterval (New-TimeSpan -Minutes 1) -RestartCount 3 -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Force | Out-Null
}

$manualCore = "powershell -NoProfile -ExecutionPolicy Bypass -File `"$coreLauncher`""
if ($NoTask) {
    Say "Skipped the logon task. Start the core with: $manualCore"
} else {
    Say "Registering the Scheduled Task '$CoreTask' (starts the core when you log on)"
    try {
        Register-LogonTask $CoreTask $coreLauncher
        Start-ScheduledTask -TaskName $CoreTask
        Say 'The core is starting.'
    } catch {
        Warn "Could not register the task ($($_.Exception.Message))."
        Warn "Start the core yourself with: $manualCore"
    }
}

# ---- 4. optional: this PC as a node ---------------------------------------------------------------------------------
if ($Node) {
    Say 'Setting this PC up as a node (experimental)'
    Copy-Tree (Join-Path $Repo 'apps\windows') (Join-Path $Runtime 'windows')
    if ((Invoke-Native { & $Uv pip install --quiet --python $Py -r (Join-Path $Repo 'apps\windows\requirements.txt') }) -ne 0) {
        Die "Installing the node's packages failed."
    }
    $nodeLauncher = Join-Path $launchDir 'pa-node.ps1'
    New-Launcher $nodeLauncher (Join-Path $Runtime 'windows\run_node.py') (Join-Path $Runtime 'windows')
    $runNode = Join-Path $Runtime 'windows\run_node.py'
    if (-not $NoTask) {
        try {
            Register-LogonTask $NodeTask $nodeLauncher
            Say "Registered the Scheduled Task '$NodeTask'."
        } catch {
            Warn "Could not register the node task ($($_.Exception.Message))."
        }
    }
    Write-Host ''
    Write-Host 'Pair this PC once (the code comes from pairing in the desktop app, or from'
    Write-Host "  `"$Py`" `"$Runtime\core\client_auth.py`" pair windows-pc   on the computer that runs the core):"
    Write-Host "  `"$Py`" `"$runNode`" pair --code <CODE> [--url ws://<core address>:47810]"
    Write-Host "Then start it: Start-ScheduledTask -TaskName '$NodeTask'   (or run: $nodeLauncher)"
}

# ---- 5. next steps -----------------------------------------------------------------------------------------------------
Write-Host ''
Say 'Done.'
Write-Host 'Next: open the setup wizard in the desktop app to pick a provider and paste your API key. The key goes to'
Write-Host 'Windows Credential Manager, never to a file. The desktop app is not built by this script on Windows yet;'
Write-Host 'see apps\windows\README.md for what works today.'
