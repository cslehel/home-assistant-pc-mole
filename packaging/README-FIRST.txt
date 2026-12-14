Home Assistant PC Mole - standalone version for Windows (no Python necessary)
=============================================================================

INSTALL
 1. Before you extract the zip file: right-click it > Properties >
    tick "Unblock" > OK. Otherwise Windows warns about each file.
 2. Extract the zip file and double-click install.cmd.
 3. Allow the administrator prompt.
 4. The first run makes C:\ProgramData\PC Mole\config.yaml and opens it in
    Notepad. The connection to Home Assistant is already in the file.
 5. Enter your users and save the file.
 6. Double-click install.cmd again. The installer copies the program to
    C:\Program Files\PC Mole and starts the service. At the end, it shows a
    token.
 7. In Home Assistant (with the PC Mole integration), open Settings ->
    Devices & services. The PC shows under "Discovered". Click Add and enter
    the token. More information:
    https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/HOMEASSISTANT.md

UPDATE
    Extract the new version and double-click install.cmd. The settings and
    the statistics stay.

UNINSTALL
    Double-click uninstall.cmd. All accounts that PC Mole blocked can sign in
    again. The settings and the statistics stay in C:\ProgramData\PC Mole.
    To delete them also, run this command in PowerShell:  .\uninstall.ps1 -Purge

AFTER EACH CHANGE OF config.yaml (from a prompt as administrator)
    "C:\Program Files\PC Mole\pcmole.exe" check-config
    The command tells you if the file loads, and lists the warnings.
    The service ignores a setting with a spelling error in its name, so that
    limit does not apply. check-config tells you first. Home Assistant shows
    the same list as "Configuration warnings".

COMMANDS (from a prompt as administrator)
    "C:\Program Files\PC Mole\pcmole.exe" help
    "C:\Program Files\PC Mole\pcmole.exe" diagnostics       (a zip file for a problem report)
    "C:\Program Files\PC Mole\pcmole.exe" setup-api --show    (shows the token again)
    "C:\Program Files\PC Mole\pcmole.exe" selftest

ANTIVIRUS PROGRAMS
    If your antivirus program reports PC Mole, read
    https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/ANTIVIRUS.md
    defender-exclusion.ps1 adds an exclusion to Microsoft Defender. Run it as
    administrator.
