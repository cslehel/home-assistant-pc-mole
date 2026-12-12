Home Assistant PC Mole - standalone Windows build (no Python needed)
=====================================================================

INSTALL
 1. Before extracting: right-click the downloaded zip > Properties >
    tick "Unblock" > OK. (Otherwise Windows warns about every file.)
 2. Extract the zip and double-click install.cmd. Allow the administrator prompt.
 3. The first run creates C:\ProgramData\PC Mole\config.yaml, with the
    connection to Home Assistant already set up, and opens it in Notepad.
    Enter your users, save it, then double-click install.cmd again.
    The program is copied to C:\Program Files\PC Mole and the service starts;
    the installer ends by showing a token.
 4. In Home Assistant (with the PC Mole integration installed): Settings ->
    Devices & services. The PC shows up under "Discovered": click Add and
    enter the token. More:
    https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/HOMEASSISTANT.md

UPGRADE
    Extract the new version and double-click install.cmd. Settings and
    statistics are kept.

UNINSTALL
    Double-click uninstall.cmd. Managed users get their logon rights back.
    Settings and statistics stay in C:\ProgramData\PC Mole; to delete them too,
    run in PowerShell:  .\uninstall.ps1 -Purge

AFTER EVERY EDIT OF config.yaml (from an administrator prompt)
    "C:\Program Files\PC Mole\pcmole.exe" check-config
    It says whether the file loads and lists what it is warned about. A setting
    whose name is misspelt is ignored - a limit that is not there - and this is
    the first place that says so. (Home Assistant shows the same list as
    "Configuration warnings".)

COMMANDS (from an administrator prompt)
    "C:\Program Files\PC Mole\pcmole.exe" help
    "C:\Program Files\PC Mole\pcmole.exe" diagnostics       (a zip for a problem report)
    "C:\Program Files\PC Mole\pcmole.exe" setup-api --show    (the token again)
    "C:\Program Files\PC Mole\pcmole.exe" selftest

ANTIVIRUS
    If your antivirus flags the program, see
    https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/ANTIVIRUS.md
    defender-exclusion.ps1 adds a Microsoft Defender exclusion (run as administrator).
