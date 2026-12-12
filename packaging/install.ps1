<#
.SYNOPSIS
  Install or upgrade Home Assistant PC Mole (standalone build - no Python needed).

.DESCRIPTION
  Copies this folder to C:\Program Files\PC Mole, creates the configuration on the
  first run, sets up the connection to Home Assistant (the local API with a token
  and HTTPS, unless it is set up already), installs the Windows service with
  tamper resistance, starts it, and opens the firewall port for the Home
  Assistant integration.  Run it again with a newer version to upgrade in place; the
  configuration and statistics in C:\ProgramData\PC Mole are kept.

  PC Link (what PC Mole was called before 0.7.0) is taken over when it is
  installed: its settings and statistics are copied to C:\ProgramData\PC Mole,
  and once the new service runs, the PC Link service, its program folder and its
  data folder are removed.  When the new service does not start, everything of
  PC Mole is removed again and PC Link is started as it was.

  An upgrade never leaves the PC without a working service: the new version is
  copied next to the old one and checked first, the two folders are then swapped,
  and when the new version does not start the old one is put back and started
  again.  What happened is written to install-result.json in the data folder,
  where the service reads it (it is shown on the "PC Mole update" entity).

  The service must run from a folder that only administrators can change
  (Program Files), otherwise a standard user could replace the executable.

.EXAMPLE
  Double-click install.cmd, or from PowerShell:
  powershell -ExecutionPolicy Bypass -File .\install.ps1
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:ProgramFiles "PC Mole"),
    [switch]$NoHarden,
    [switch]$NoPause,
    [string]$ResultFile = (Join-Path $env:ProgramData "PC Mole\install-result.json")
)
$ErrorActionPreference = "Stop"
$script:NewVersion = ""
$script:OldVersion = ""

# PC Link is what PC Mole was called before 0.7.0.  An installation of it is taken over (step 1b).
# PC Link's own updater starts this script with PC Link's program folder as -InstallDir.
$legacyService = "PCLink"
$legacyDir = Join-Path $env:ProgramFiles "PCLink"
$legacyData = Join-Path $env:ProgramData "PCLink"
$script:TookOver = $false         # PC Link was stopped and its data copied: a failure goes back to it
$script:CreatedDataDir = $false
$script:MovedUserFolders = @()    # every user's agent folder that was renamed for the takeover
if ([IO.Path]::GetFullPath($InstallDir).TrimEnd("\") -ieq $legacyDir) { $InstallDir = Join-Path $env:ProgramFiles "PC Mole" }

function Test-Admin {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Finish([int]$Code) {
    if (-not $NoPause) { Read-Host "Press Enter to close" | Out-Null }
    exit $Code
}

function Test-ReparsePoint([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    return [bool]($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))
}

# What this run did, for the service to report.  Only into a data folder that exists and is a real folder.
function Write-Result([bool]$Ok, [string]$Message, [bool]$RolledBack) {
    try {
        $dir = Split-Path -Parent $ResultFile
        if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return }
        if (Test-ReparsePoint $dir) { return }
        $data = [ordered]@{
            ok          = $Ok
            version     = $script:NewVersion
            previous    = $script:OldVersion
            error       = $Message
            rolled_back = $RolledBack
            ts          = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        }
        $data | ConvertTo-Json | Set-Content -LiteralPath $ResultFile -Encoding UTF8
    } catch {
        Write-Host "Note: could not write $ResultFile ($($_.Exception.Message))."
    }
}

function Fail([string]$Message, [bool]$RolledBack = $false) {
    Write-Host $Message -ForegroundColor Red
    if ($script:TookOver) { $RolledBack = Undo-Takeover }
    Write-Result $false $Message $RolledBack
    Finish 1
}

function Stop-Pcmole {
    $svcInfo = Get-CimInstance Win32_Service -Filter "Name='pcmole'" -ErrorAction SilentlyContinue
    if ($svcInfo -and $svcInfo.State -ne "Stopped") {
        Write-Host "Stopping the running service..."
        Stop-Service -Name pcmole -Force
        if ($svcInfo.ProcessId -gt 0) { Wait-Process -Id $svcInfo.ProcessId -Timeout 30 -ErrorAction SilentlyContinue }
    }
    Get-Process -Name "pcmole-agent" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

# Rename a folder; a file in it may still be closing, so a few tries.
function Move-Folder([string]$From, [string]$To) {
    for ($try = 1; ; $try++) {
        try { Move-Item -LiteralPath $From -Destination $To -Force; return }
        catch { if ($try -ge 5) { throw }; Start-Sleep -Seconds 2 }
    }
}

function Remove-Folder([string]$Path) {
    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction SilentlyContinue }
}

# Start the service and make sure it stays up; throws when it does not.
function Start-Pcmole([string]$Exe, [string]$Expected) {
    Start-Service -Name pcmole
    (Get-Service -Name pcmole).WaitForStatus("Running", [TimeSpan]::FromSeconds(30))
    Start-Sleep -Seconds 5
    $state = (Get-Service -Name pcmole).Status
    if ($state -ne "Running") { throw "the service stopped again right after starting (state: $state)" }
    if ($Expected) {
        $running = (& $Exe version)
        if ($LASTEXITCODE -ne 0 -or "$running".Trim() -ne $Expected) { throw "the installed program reports version '$running', expected '$Expected'" }
    }
}

# ---- Taking over from PC Link (the name before 0.7.0) ----------------------------------------

function Stop-Legacy {
    $svcInfo = Get-CimInstance Win32_Service -Filter "Name='$legacyService'" -ErrorAction SilentlyContinue
    if ($svcInfo -and $svcInfo.State -ne "Stopped") {
        Write-Host "Stopping the PC Link service..."
        Stop-Service -Name $legacyService -Force
        if ($svcInfo.ProcessId -gt 0) { Wait-Process -Id $svcInfo.ProcessId -Timeout 30 -ErrorAction SilentlyContinue }
    }
    Get-Process -Name "pclink-agent" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

# The paths a configuration names in PC Link's data folder (the API's certificate, for one), its
# database and log, and the repository of its updates: what they are called now.  Pure text in,
# text out; nothing else in the configuration is touched.
function Convert-LegacyConfigText([string]$Text) {
    $Text = [regex]::Replace($Text, '(?i)(ProgramData[\\/]+)PCLink(?=[\\/])', '${1}PC Mole')
    $Text = [regex]::Replace($Text, '(?i)(?<=[\\/])pclink(?=\.(db|log)\b)', 'pcmole')
    return $Text.Replace("cslehel/home-assistant-pc-link", "cslehel/home-assistant-pc-mole")
}

# Copy PC Link's data folder into PC Mole's.  PC Link's folder stays exactly as it is: until the new
# service runs, going back is starting PC Link again.
function Copy-LegacyData {
    if (-not (Test-Path -LiteralPath $dataDir)) {
        New-Item -ItemType Directory -Path $dataDir | Out-Null
        $script:CreatedDataDir = $true
    }
    # administrators and SYSTEM only, before anything is in it: the configuration holds the API tokens
    & icacls.exe $dataDir /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$dataDir could not be restricted to administrators" }
    $skip = @("update", "update-install.log", "install-result.json")   # of the update that is running: this one
    Get-ChildItem -LiteralPath $legacyData -Force | Where-Object { $skip -notcontains $_.Name } | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $dataDir -Recurse -Force
    }
    foreach ($folder in @($dataDir, (Join-Path $dataDir "logs"))) {   # pclink.db, pclink.log and what belongs to them
        Get-ChildItem -LiteralPath $folder -File -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "pclink.*" } | ForEach-Object {
            Rename-Item -LiteralPath $_.FullName -NewName ("pcmole" + $_.Name.Substring(6)) -Force
        }
    }
    & icacls.exe $dataDir /setowner "*S-1-5-32-544" /T /L /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "the copies in $dataDir could not be given to the administrators" }
    $latin1 = [Text.Encoding]::GetEncoding(28591)   # every byte survives: only the ASCII of the paths changes
    foreach ($name in @("config.yaml", "config.last-good.yaml")) {
        $file = Join-Path $dataDir $name
        if (-not (Test-Path -LiteralPath $file)) { continue }
        $text = [IO.File]::ReadAllText($file, $latin1)
        $changed = Convert-LegacyConfigText $text
        if ($changed -cne $text) { [IO.File]::WriteAllText($file, $changed, $latin1) }
    }
}

# Every user's agent folder (its log, the notice it has shown): %LOCALAPPDATA%\PCLink becomes
# %LOCALAPPDATA%\PC Mole.  Done while no agent runs - PC Link's are stopped, the new ones not started
# yet, and they would make the new folder.  A rename and nothing else: the folders are the users' own,
# so nothing in them is opened, followed or deleted with the installer's rights, and a folder that is
# a link, or one whose new name is taken, is left where it is.
function Move-LegacyUserFolders {
    Get-CimInstance Win32_UserProfile -ErrorAction SilentlyContinue | Where-Object { -not $_.Special -and $_.LocalPath } | ForEach-Object {
        $local = Join-Path $_.LocalPath "AppData\Local"
        $old = Join-Path $local "PCLink"
        $now = Join-Path $local "PC Mole"
        if ((Test-Path -LiteralPath $old -PathType Container) -and -not (Test-ReparsePoint $old) -and -not (Test-ReparsePoint $local) -and
            -not (Test-Path -LiteralPath $now)) {
            try {
                [IO.Directory]::Move($old, $now)
                $script:MovedUserFolders += , @($old, $now)
            } catch {
                Write-Host "Note: $old could not be renamed ($($_.Exception.Message)); it stays where it is."
            }
        }
    }
}

function Restore-LegacyUserFolders {
    foreach ($pair in $script:MovedUserFolders) {
        try {
            if ((Test-Path -LiteralPath $pair[1]) -and -not (Test-ReparsePoint $pair[1]) -and -not (Test-Path -LiteralPath $pair[0])) {
                [IO.Directory]::Move($pair[1], $pair[0])
            }
        } catch { }
    }
    $script:MovedUserFolders = @()
}

# Windows Defender exclusions made for PC Link (defender-exclusion.ps1) are made for PC Mole as well,
# before anything of it runs.  Nothing happens without Defender or without such exclusions.
function Copy-LegacyDefenderExclusions([string]$Dst) {
    try {
        $pref = Get-MpPreference -ErrorAction Stop
        if (@($pref.ExclusionPath) -contains $legacyDir) {
            Add-MpPreference -ExclusionPath $Dst
            Add-MpPreference -ExclusionProcess (Join-Path $Dst "pcmole.exe")
            Add-MpPreference -ExclusionProcess (Join-Path $Dst "pcmole-agent.exe")
        }
        if (@($pref.ExclusionPath) -contains $legacyData) { Add-MpPreference -ExclusionPath $dataDir }
    } catch { }
}

# Back to PC Link after a takeover that did not work out: PC Mole's service and folders go, and
# PC Link's service - whose folders were never changed - is started again.  True when it runs.
function Undo-Takeover {
    $script:TookOver = $false
    Write-Host "Going back to PC Link..." -ForegroundColor Yellow
    try {
        if (Get-Service -Name pcmole -ErrorAction SilentlyContinue) {
            try { Stop-Pcmole } catch { }
            sc.exe delete pcmole | Out-Null
        }
        Get-Process -Name "pcmole-agent" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Restore-LegacyUserFolders
        foreach ($suffix in @("", ".new")) { Remove-Folder "$dst$suffix" }
        if ($script:CreatedDataDir) {
            Remove-Folder $dataDir
        } else {
            Remove-Item -LiteralPath $config -Force -ErrorAction SilentlyContinue   # the next run takes over again
        }
        # PC Link's service reports a failed update from its own data folder
        Set-Variable -Name ResultFile -Scope Script -Value (Join-Path $legacyData "install-result.json")
        Start-Service -Name $legacyService
        (Get-Service -Name $legacyService).WaitForStatus("Running", [TimeSpan]::FromSeconds(30))
        Write-Host "PC Link is running again, as it was." -ForegroundColor Yellow
        return $true
    } catch {
        Write-Host "PC Link could not be started again: $($_.Exception.Message)" -ForegroundColor Red
        return $false
    }
}

# PC Mole runs: what is left of PC Link goes - its service, its program folder, its firewall rule and
# Defender exclusions and, when its data was taken over, the data folder.  Nothing here can fail
# the installation any more.
function Remove-Legacy([bool]$WithData) {
    try {
        if (Get-Service -Name $legacyService -ErrorAction SilentlyContinue) {
            Stop-Legacy
            sc.exe delete $legacyService | Out-Null
            Write-Host "Removed the PC Link service."
        }
        Get-Process -Name "pclink-agent" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath "HKLM:\SYSTEM\CurrentControlSet\Services\EventLog\Application\$legacyService" -Recurse -Force -ErrorAction SilentlyContinue
        Get-NetFirewallRule -DisplayName "PC Link API" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        foreach ($suffix in @("", ".old", ".new", ".failed")) { Remove-Folder "$legacyDir$suffix" }
        try {
            $pref = Get-MpPreference -ErrorAction Stop
            foreach ($path in @($legacyDir, $legacyData)) {
                if (@($pref.ExclusionPath) -contains $path) { Remove-MpPreference -ExclusionPath $path }
            }
            foreach ($name in @("pclink.exe", "pclink-agent.exe")) {
                $process = Join-Path $legacyDir $name
                if (@($pref.ExclusionProcess) -contains $process) { Remove-MpPreference -ExclusionProcess $process }
            }
        } catch { }
        if (-not $WithData) { return }
        Remove-Folder $legacyData
        if (Test-Path -LiteralPath $legacyData) {
            # PC Link's updater started this script with its output in that folder: the rest goes when this has ended
            $later = "cmd.exe /c ping -n 30 127.0.0.1 >nul & rmdir /s /q `"$legacyData`""
            Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $later } | Out-Null
        }
        Write-Host "PC Link's settings and statistics are now in $dataDir."
    } catch {
        Write-Host "Note: not everything of PC Link could be removed ($($_.Exception.Message))." -ForegroundColor Yellow
    }
}

if (-not (Test-Admin)) {
    Write-Host "Administrator rights are needed; asking Windows for them..."
    $argList = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-InstallDir", "`"$InstallDir`"")
    if ($NoHarden) { $argList += "-NoHarden" }
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $argList
    exit 0
}

Write-Host "== Home Assistant PC Mole installer ==" -ForegroundColor Cyan
$source = $PSScriptRoot
if (-not (Test-Path (Join-Path $source "pcmole.exe"))) {
    Write-Host "pcmole.exe was not found next to this script. Extract the whole zip first." -ForegroundColor Red
    Finish 1
}
$dataDir = Join-Path $env:ProgramData "PC Mole"
$config = Join-Path $dataDir "config.yaml"

# The data folder holds the configuration, and the configuration says what the service runs as
# SYSTEM.  A link there (made by whoever could, before PC Mole was installed) would put all of
# that into a folder of their choosing: nothing is installed until it is gone.
if (Test-ReparsePoint $dataDir) {
    Write-Host "$dataDir is a link or junction to another folder, not a folder." -ForegroundColor Red
    Write-Host "PC Mole did not create it. Look where it points (dir /AL `"$env:ProgramData`"), remove it with" -ForegroundColor Red
    Write-Host "  rmdir `"$dataDir`"" -ForegroundColor Red
    Write-Host "and run the installer again." -ForegroundColor Red
    Finish 1
}

$src = (Resolve-Path $source).Path.TrimEnd("\")
$dst = [IO.Path]::GetFullPath($InstallDir).TrimEnd("\")
$exe = Join-Path $dst "pcmole.exe"
$new = "$dst.new"
$old = "$dst.old"
$inPlace = ($src -ieq $dst)
$upgrade = Test-Path -LiteralPath $exe

$versionFile = Join-Path $src "VERSION"
if (Test-Path -LiteralPath $versionFile) { $script:NewVersion = "$(Get-Content -LiteralPath $versionFile -TotalCount 1)".Trim() }
if ($upgrade) { try { $script:OldVersion = "$(& $exe version)".Trim() } catch { } }

# 1. Put the new version next to the installed one and see that it runs at all.  Nothing has been
#    stopped or changed yet: whatever fails up to step 3 leaves the PC exactly as it was.
$staged = $exe
if (Test-Path -LiteralPath $legacyDir) { Copy-LegacyDefenderExclusions $dst }
if (-not $inPlace) {
    try {
        Remove-Folder $new
        New-Item -ItemType Directory -Force -Path $new | Out-Null
        Copy-Item -Path (Join-Path $src "*") -Destination $new -Recurse -Force
        # the package PC Link's updater accepts carries a pclink.exe: only there to be recognised by it
        Remove-Item -LiteralPath (Join-Path $new "pclink.exe") -Force -ErrorAction SilentlyContinue
    } catch {
        Remove-Folder $new
        Fail "Copying the new version to $new failed: $($_.Exception.Message)"
    }
    $staged = Join-Path $new "pcmole.exe"
}
$reported = ""
try { $reported = "$(& $staged version)".Trim() } catch { }
if ($LASTEXITCODE -ne 0 -or -not $reported) {
    if (-not $inPlace) { Remove-Folder $new }
    Fail "The new version does not run on this PC ($staged version failed)."
}
if (-not $script:NewVersion) { $script:NewVersion = $reported }

# 1b. PC Link is installed and PC Mole is not: take over its settings and statistics.  PC Link is
#     stopped for it; from here until the new service runs, every failure goes back to PC Link (Fail).
$legacyConfig = Join-Path $legacyData "config.yaml"
if (-not $upgrade -and -not (Test-Path -LiteralPath $config) -and (Test-Path -LiteralPath $legacyConfig)) {
    if (Test-ReparsePoint $legacyData) {
        if (-not $inPlace) { Remove-Folder $new }
        Fail "$legacyData (PC Link's data folder) is a link or junction to another folder; nothing was taken over or changed."
    }
    Write-Host "PC Link (what PC Mole was called before 0.7.0) is installed: taking over its settings and statistics..."
    try { $script:OldVersion = "$(& (Join-Path $legacyDir "pclink.exe") version)".Trim() } catch { }
    $script:TookOver = $true
    try {
        Stop-Legacy
        Copy-LegacyData
        Move-LegacyUserFolders
    } catch {
        if (-not $inPlace) { Remove-Folder $new }
        Fail "Taking over from PC Link failed: $($_.Exception.Message)"
    }
}

# What is in the data folder must have been written by an administrator: the service runs the
# configuration's 'commands:' entries as SYSTEM and trusts the database's settings.  This looks
# BEFORE anything of PC Mole touches the folder (init-config, check-config and the service secure
# it, and take ownership of what stays in it): what somebody else put there before the first
# install is shown here while it still carries its owner.  When the folder is secured for the
# first time such entries are moved into a quarantine-<time> folder inside it and not used.
if (Test-Path -LiteralPath $dataDir -PathType Container) {
    try {
        $trusted = @("S-1-5-32-544", "S-1-5-18", [Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
        try { $trusted += @(Get-LocalGroupMember -SID "S-1-5-32-544" -ErrorAction Stop | ForEach-Object { $_.SID.Value }) } catch { }
        $foreign = @(Get-ChildItem -LiteralPath $dataDir -Recurse -Force -ErrorAction SilentlyContinue | Where-Object {
            -not $_.FullName.Substring($dataDir.Length).TrimStart("\").StartsWith("quarantine-")
        } | ForEach-Object {
            $owner = "an owner that could not be read"   # ... is not an administrator's
            try { $owner = (Get-Acl -LiteralPath $_.FullName).GetOwner([System.Security.Principal.SecurityIdentifier]).Value }
            catch { $owner = "$owner ($($_.Exception.Message))" }
            if ($owner -notin $trusted) { "$($_.FullName)  [$owner]" }
        } | Select-Object -First 20)
        if ($foreign.Count -gt 0) {
            Write-Host "WARNING: these files in $dataDir belong to another account, not to an administrator:" -ForegroundColor Yellow
            $foreign | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
            Write-Host "A monitored user may have put them there before PC Mole was installed. When PC Mole secures the" -ForegroundColor Yellow
            Write-Host "folder for the first time it moves them into $dataDir\quarantine-<date> and does not use them;" -ForegroundColor Yellow
            Write-Host "in a folder that is secured already they are kept. Check them (config.yaml: especially 'commands:'" -ForegroundColor Yellow
            Write-Host "and 'apps:'; delete a pcmole.db you do not know: it holds limits and bonus time)." -ForegroundColor Yellow
            if (-not $NoPause) { Read-Host "Press Enter to continue, or Ctrl+C to stop" | Out-Null }
        }
    } catch { }
}

# 2. Configuration: create it on the first run, with the connection to Home Assistant set up, and
#    stop so the users can be entered.
if (-not (Test-Path -LiteralPath $config)) {
    & $staged init-config | Out-Host
    $created = ($LASTEXITCODE -eq 0)
    if ($created) {
        & $staged setup-api --no-restart | Out-Null   # the token is shown at the end of the next run
        if ($LASTEXITCODE -ne 0) { Write-Host "Note: the connection to Home Assistant could not be set up; run `"$exe`" setup-api later." -ForegroundColor Yellow }
    }
    if (-not $inPlace) { Remove-Folder $new }
    if (-not $created) {
        Write-Host "The configuration could not be created (see above)." -ForegroundColor Red
        Finish 1
    }
    Write-Host ""
    Write-Host "A new configuration was created: $config" -ForegroundColor Yellow
    Write-Host "The connection to Home Assistant is already set up in it. Enter your users, save it,"
    Write-Host "then run the installer again."
    Start-Process notepad.exe -ArgumentList "`"$config`""
    Finish 0
}
& $staged check-config | Out-Host
if ($LASTEXITCODE -ne 0) {
    if (-not $inPlace) { Remove-Folder $new }
    Fail "The new version does not accept the configuration shown above. Fix it, then run the installer again."
}
# Home Assistant can reach the PC only through the local API: set it up when it is not (a setup that
# works is left exactly as it is - Home Assistant holds its token and certificate).
$apiNow = $null
try { $apiNow = (& $staged api-info) | ConvertFrom-Json } catch { }
if ($apiNow -and ($apiNow.PSObject.Properties.Name -contains "lan") -and -not $apiNow.lan) {
    Write-Host "Setting up the connection to Home Assistant (local API, token, HTTPS)..."
    & $staged setup-api --no-restart | Out-Null   # the token is shown at the end
    if ($LASTEXITCODE -ne 0) { Write-Host "Note: the connection to Home Assistant could not be set up; run `"$exe`" setup-api later." -ForegroundColor Yellow }
}

# 3. Stop the running copy and swap the folders.
$swapped = $false
try {
    Stop-Pcmole
    if (-not $inPlace) {
        Remove-Folder $old
        if (Test-Path -LiteralPath $old) { throw "$old is in the way and could not be removed" }
        if (Test-Path -LiteralPath $dst) { Move-Folder $dst $old }
        try { Move-Folder $new $dst } catch {
            if (Test-Path -LiteralPath $old) { Move-Folder $old $dst }
            throw
        }
        $swapped = $true
        Write-Host "Installed in $dst"
    }

    # 4. Install the service, or point an existing one (also a Python-based one) at this copy, and start it.
    if (Get-Service -Name pcmole -ErrorAction SilentlyContinue) {
        & $exe update | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "updating the service registration failed" }
        if (-not $NoHarden) {
            & $exe harden | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "hardening the service failed" }
        }
    } else {
        if ($NoHarden) { & $exe install --no-harden | Out-Host } else { & $exe install | Out-Host }
        if ($LASTEXITCODE -ne 0) { throw "installing the service failed" }
    }
    Start-Pcmole $exe $script:NewVersion
} catch {
    $why = $_.Exception.Message
    Write-Host "The new version could not be put into service: $why" -ForegroundColor Red
    $restored = $false
    if ($swapped -and (Test-Path -LiteralPath (Join-Path $old "pcmole.exe"))) {
        # Put the previous version back and start it: time limits matter more than the update.
        Write-Host "Putting the previous version back..." -ForegroundColor Yellow
        try {
            Stop-Pcmole
            $failed = "$dst.failed"
            Remove-Folder $failed
            Move-Folder $dst $failed
            Move-Folder $old $dst
            & $exe update | Out-Host
            Start-Service -Name pcmole
            (Get-Service -Name pcmole).WaitForStatus("Running", [TimeSpan]::FromSeconds(30))
            Remove-Folder $failed
            $restored = $true
            Write-Host "The previous version ($($script:OldVersion)) is running again." -ForegroundColor Yellow
        } catch {
            Write-Host "Restoring the previous version failed as well: $($_.Exception.Message)" -ForegroundColor Red
            Write-Host "The PC Mole service is NOT running. The previous files are in $old or $dst.failed." -ForegroundColor Red
        }
    } elseif (-not $swapped) {
        # nothing was replaced: the installed copy (if any) is untouched, start it again
        if (-not $inPlace) { Remove-Folder $new }
        if ($upgrade) {
            try { Start-Service -Name pcmole; $restored = $true } catch { Write-Host "The service could not be started again: $($_.Exception.Message)" -ForegroundColor Red }
        }
    }
    Fail "Update failed: $why" $restored
}
if (-not $inPlace) { Remove-Folder $old }

# The new service runs: there is nothing to go back to any more, and what is left of PC Link goes.
$withData = $script:TookOver   # a name of its own: PowerShell's names are not case-sensitive
$script:TookOver = $false
if ($withData -or (Get-Service -Name $legacyService -ErrorAction SilentlyContinue) -or (Test-Path -LiteralPath $legacyDir)) {
    Remove-Legacy $withData
}

# 5. Firewall: the local API port for the Home Assistant integration, for this program only, and only
#    while the API is enabled for the LAN.  The settings come from the program itself (it reads the
#    configuration properly); when they cannot be read the existing rule is left alone.
$ruleName = "PC Mole API"
$api = $null
try { $api = (& $exe api-info) | ConvertFrom-Json } catch { }
if ($api -and ($api.PSObject.Properties.Name -contains "enabled")) {
    Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    if ($api.lan) {
        New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP -LocalPort ([int]$api.port) -Program $exe -Action Allow -Profile Private | Out-Null
        Write-Host "Firewall: allowed TCP $($api.port) for PC Mole (the local API) on private networks."
        # The rule is for private networks only.  Windows sets a network it does not know to "Public":
        # Home Assistant then cannot reach this PC, and nothing else says why.
        $public = @(Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { "$($_.NetworkCategory)" -eq "Public" })
        if ($public.Count -gt 0) {
            $names = ($public | ForEach-Object { $_.Name }) -join ", "
            Write-Host "Note: Windows treats the network '$names' as Public, and the rule is for private networks only:" -ForegroundColor Yellow
            Write-Host "      Home Assistant will not reach this PC over it. If it is your home network, make it private" -ForegroundColor Yellow
            Write-Host "      (from an administrator PowerShell):" -ForegroundColor Yellow
            foreach ($profile in $public) {
                Write-Host "        Set-NetConnectionProfile -InterfaceIndex $($profile.InterfaceIndex) -NetworkCategory Private" -ForegroundColor Yellow
            }
        }
    }
} else {
    Write-Host "Note: the API settings could not be read; the firewall rule was left as it is." -ForegroundColor Yellow
}

Write-Result $true "" $false
$version = (& $exe version)
Write-Host ""
Write-Host "Home Assistant PC Mole $version is installed in $dst and running." -ForegroundColor Green
Write-Host "Commands: `"$exe`" help      Uninstall: run uninstall.cmd"
Write-Host ""
& $exe setup-api --show | Out-Host
Finish 0
