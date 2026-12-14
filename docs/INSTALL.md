# Install and operate the service

This document tells you how to install, update and uninstall the service, and how to use its commands. For the meaning of the terms, see [TERMS.md](TERMS.md).

## Requirements

- Windows 10 or 11 (64-bit).
- Home Assistant with the PC Mole integration. The integration connects to the local API of the service. See [HOMEASSISTANT.md](HOMEASSISTANT.md).
- Optional: [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor), for temperatures and fan speeds.
- The standalone version needs no Python installation.

> [!CAUTION]
> **If you use LibreHardwareMonitor, use version 0.9.5 or later.** Earlier versions install the WinRing0 driver. With this driver, each local user can read and write the physical memory ([CVE-2020-14979](https://nvd.nist.gov/vuln/detail/CVE-2020-14979)). Version 0.9.5 and later use the PawnIO driver.

PC Mole does not supply `LibreHardwareMonitorLib.dll`. The service loads the file of your installation (`hardware_sensors.lhm_dll_path`). If the file is from a version before 0.9.5, the service log shows a warning. If the sensors stay empty with a newer version, install PawnIO from pawnio.eu.

## Install the standalone version

1. Download `pcmole-<version>-windows-x64.zip` from the [Releases](https://github.com/cslehel/home-assistant-pc-mole/releases) page.
2. Right-click the zip file, select **Properties**, tick **Unblock** and click **OK**.
3. Extract the zip file.
4. Double-click **install.cmd** and allow the administrator prompt.
5. In Notepad, enter your settings in `config.yaml` and save the file.
6. Double-click **install.cmd** again.

The first run of the installer makes `C:\ProgramData\PC Mole\config.yaml` and opens it in Notepad. The second run installs the service.

### What the installer does

`install.cmd` runs `install.ps1`. The script:

- copies the program to `C:\Program Files\PC Mole`;
- checks `config.yaml`, and stops if the file has errors;
- installs the service with tamper resistance and automatic restart, and starts it;
- gives access to the data folder only to administrators and LocalSystem (see [SECURITY.md](SECURITY.md#the-data-folder));
- opens the local API for Home Assistant: a token, an HTTPS certificate and a firewall rule.

The service must run from a folder that only administrators can change. If a standard user can change the folder, that user can replace the executable.

The firewall rule is for `pcmole.exe` only, on the port in `api.port`. If you switch the local API off or limit it to the PC itself, the installer removes the rule.

### Open config.yaml after the installation

Only administrators can open the data folder. To change `config.yaml`, do these steps:

1. Search for Notepad in the Start menu.
2. Right-click Notepad and select **Run as administrator**.
3. Select **File → Open** and open `C:\ProgramData\PC Mole\config.yaml`.

### If the installer shows files or stops

- **If the installer lists files in the data folder, examine them.** An account other than an administrator wrote these files, for example `config.yaml` or `pcmole.db`. The installer waits for you before it continues.
- **If the data folder becomes protected for the first time, examine the files in `quarantine-<date>-<time>`.** The installer moves the unknown files to this folder and does not use them. Before you move a file back, examine `commands:` and `apps:` in it: the service runs `commands:` as LocalSystem. Delete a database that you do not know.
- **If `C:\ProgramData\PC Mole` is a link or a junction to another folder, remove the link.** Run `rmdir "%ProgramData%\PC Mole"` and run the installer again. The installer stops in this case ([why](SECURITY.md#the-data-folder)).

### Installer options

Run these options from PowerShell:

- `.\install.ps1 -NoHarden` installs the service without tamper resistance.
- `.\install.ps1 -InstallDir <folder>` installs the program in a different folder. Use a folder that only administrators can change.

### Contents of the zip file

- `pcmole.exe`: the command line and the service.
- `pcmole-agent.exe`: the agent and the tray icon. The service starts one agent in each session.
- `_internal`: the Python runtime and the libraries. It includes the optional parts (see [Optional parts](#optional-parts)).
- `install.cmd`, `install.ps1`, `uninstall.cmd`, `uninstall.ps1` and `defender-exclusion.ps1`.

To see which parts are available, run `"C:\Program Files\PC Mole\pcmole.exe" selftest`.

## Update the service

You can update the service in three ways:

- Run `install.cmd` of the new version.
- In Home Assistant, press **Install** on the **PC Mole update** entity.
- Set `auto_install: true` in `config.yaml`. The service then installs each new release.

`config.yaml` and the statistics stay. The service restarts during the update. For a short time, Home Assistant shows the PC as unavailable.

### Update settings

```yaml
updates:
  enabled: true              # look for new releases (every check_interval_hours)
  check_interval_hours: 12
  allow_install: true        # Home Assistant can start the update
  auto_install: false        # true: install new releases automatically
  # include_prereleases: false
  # repository: cslehel/home-assistant-pc-mole
  # github_token: ...        # only for a private repository
  # require_signature: true  # never install an unsigned update
  # trusted_signers: ["0123...ABCD"]   # only these signing certificates (thumbprints)
```

The button **Check for PC Mole update** looks for a new release immediately.

### How the service updates itself

The service does these steps:

1. It asks GitHub for the latest release of `repository`.
2. It downloads `pcmole-<version>-windows-x64.zip`. If the download stops, the service tries again, up to five times, from the point where it stopped.
3. It compares the file with the SHA-256 checksum that GitHub publishes. Without a published checksum, it does not install the release automatically.
4. It unpacks the file into the data folder.
5. It checks that the package is the announced version and newer than the installed version (the `VERSION` file).
6. It checks the code signature.
7. It runs `install.ps1` of the package.

While the download tries again, the `retry` attribute of the **PC Mole update** entity tells you. Only the standalone version can update itself. For what the service trusts, see [SECURITY.md](SECURITY.md#self-update).

### How the installer replaces a running version

The installer copies the new version to `C:\Program Files\PC Mole.new` and checks it first. The new version must start and accept your `config.yaml`. Only then does the installer stop the service, exchange the folders and start the new version.

If the new version does not start, or stops again after a few seconds, the installer puts back the previous version and starts it. The installer writes the result to `C:\ProgramData\PC Mole\install-result.json`. The **PC Mole update** entity shows this result in its `last_install` attribute.

### If an update fails

The **PC Mole update** entity shows the failure in its `error` attribute and in `last_install` (with `rolled_back`). The service does not install that version again automatically. To try again, press **Install**. If the installer does not report a result in 20 minutes, the service counts the update as failed.

### Signatures

- If the installed copy has a code signature, the service installs only updates with a signature of the same publisher. The signed catalog (`pcmole.cat`) must list exactly the downloaded files. You do not have to configure this.
- If the installed copy has no code signature, the service also installs unsigned updates. To refuse them, set `require_signature: true`.
- If the service refuses an update, the reason is in the `error` and `signature` attributes and in the service log. If you trust that version, install it with its `install.cmd`.

At its first start, the service writes the publisher to `signer.json`. If the service cannot read a part of the signature, it refuses the update. For details, see [SECURITY.md](SECURITY.md#code-signature-of-an-update).

### Update a Python install

For a Python install, the **PC Mole update** entity shows the versions but has no **Install** button. Do these steps:

1. Stop the service.
2. Run `git pull`, or install the package again.
3. Start the service.

## Take over PC Link

PC Mole had the name PC Link before version 0.7.0. `install.cmd` takes over PC Link. The update of PC Link to 0.7.0 or later also takes it over. The takeover does these steps:

1. It stops PC Link.
2. It copies the data folder `C:\ProgramData\PCLink` to `C:\ProgramData\PC Mole`. The database and the log get their new names. The paths in `config.yaml` change to the new folder.
3. It installs and starts the `pcmole` service.
4. It removes the PC Link service, `C:\Program Files\PCLink`, the firewall rule of PC Link and the old data folder.

If the new service does not start, the takeover removes PC Mole and starts PC Link again. The token and the certificate of the local API stay the same. The takeover does not work for a Python install of PC Link: see the [0.7.0 notes](../CHANGELOG.md).

## Uninstall the service

Run `uninstall.cmd`. It does these steps:

1. It opens the sign-in again for all accounts that PC Mole blocked.
2. It removes the service, the firewall rule and the program folder.

`config.yaml` and the statistics stay in the data folder. To delete them also, run `uninstall.ps1 -Purge` from PowerShell.

## Install with Python

Use this procedure for development. It needs Python 3.11 or newer, installed **for all users**.

```powershell
pip install -r requirements-windows.txt
python -m pcmole init-config
notepad "%ProgramData%\PC Mole\config.yaml"
python -m pcmole check-config
python -m pcmole run            # test in the foreground; press Ctrl+C to stop
```

Then run these commands from a prompt as administrator:

```powershell
python -m pcmole install        # installs the service, with tamper resistance and automatic restart
python -m pcmole start
```

`scripts\install-service.ps1` does all these steps in one run.

`requirements-windows.txt` includes `tzdata`. `time_limits.time_zone` needs this time zone database, because Windows has no database that Python can read.

> [!WARNING]
> **Keep the source code and Python in folders that only administrators can change.** Do not use a user profile or a synchronized folder. The service runs this code as LocalSystem. A user who can change the files can run code as LocalSystem.

## Commands

For the standalone version, use `"C:\Program Files\PC Mole\pcmole.exe"` in place of `python -m pcmole`.

| Command | What it does |
|---|---|
| `python -m pcmole start` / `stop` / `restart` | Starts, stops or restarts the service. Run it as administrator. Otherwise Windows shows "Access is denied". |
| `python -m pcmole remove` | Uninstalls the service. First it opens the sign-in for all accounts that PC Mole blocked. |
| `python -m pcmole harden` / `unharden` | Switches tamper resistance on or off. It shows what worked. If a step fails, it ends with an error. |
| `python -m pcmole check-config` | Checks `config.yaml` and lists the warnings. **Run it after each change.** With `--strict`, the exit code is 1 if there are warnings. |
| `python -m pcmole offline-code --minutes 30` | Makes a secret for codes that give more time without Home Assistant ([TRAY.md](TRAY.md#codes-for-more-time)). |
| `python -m pcmole diagnostics` | Writes a zip file for a problem report: `config.yaml` without secrets, the last logs, and the health data of the service. |
| `python -m pcmole schema` | Shows the JSON Schema of `config.yaml`. Editors use it to complete and check setting names. |
| `python -m pcmole pin-hash` | Asks for the parent PIN and shows a `parent_pin_hash` value for `config.yaml`. |
| `python -m pcmole make-cert` | Makes a certificate for HTTPS on the local API. It shows the `api:` lines and the fingerprint ([API.md](API.md#https)). |
| `python -m pcmole unblock-all` | Opens the sign-in for all accounts that PC Mole blocked: the accounts in `config.yaml` and the accounts in the event log of the service. |
| `python -m pcmole setup-api` | Opens the local API for Home Assistant: a token and HTTPS with a new certificate. It restarts the service and shows the token. It keeps an existing token and certificate. With `--show`, it only shows them ([HOMEASSISTANT.md](HOMEASSISTANT.md#setup)). |
| `python -m pcmole api-token` | Shows a random token and the `api:` lines for the integration. |
| `python -m pcmole selftest` | Lists the optional parts that are available. |

`check-config` also tells you if a setting name has a spelling error. The service ignores such a setting.

`pin-hash 1234` also works, but then the PIN stays in the command history.

## Changes to config.yaml

When `config.yaml` changes, the service reads it again. Some settings need a restart of the service:

- `storage`, `logging` and `hardware_sensors`;
- the IPC port of the agent;
- the `api` section, with all tokens;
- `time_limits.block_method`, `device.id` and `device.name`;
- a switch on or off of `windows_update`, `updates` or `fleet`.

For the full list, see [API.md](API.md#hot-reload).

If the new `config.yaml` has an error, the service refuses it and keeps the previous configuration. This also applies at the start of the service:

- At each start, the service copies the configuration to `C:\ProgramData\PC Mole\config.last-good.yaml`.
- If `config.yaml` does not load at the start, the service runs with this copy.
- The service then writes an error to its log and to the Windows event log, and a `config_invalid` entry to its event list.
- When `config.yaml` changes, the service reads it again.

When `api.enabled` is `true`, a status and setup page is available at `http://127.0.0.1:47392/` (see [API.md](API.md)).

## Settings to check after the installation

`config.example.yaml` describes these three settings.

- **`time_limits.time_zone`** (for example `Europe/Budapest`). The days, allowed hours and bedtimes use this zone. A standard user can change the time zone of the PC, but not this setting. `check-config` shows the zone in use.
- **`api.read_token`**. Without it, each user on the PC can read the local API: who is signed in and what the other users do. With it, a read on the PC also needs a token, and the setup page asks for one.
- **`agent.display_control`** (on by default). It gives each user a *display* switch in Home Assistant. The switch turns the monitor of the seat off and on.

A new `config.yaml` (from the first run of the installer, or from `init-config`) contains the time zone of the PC at that time. `init-config` shows this zone. If you prepared the PC in a different place, check the zone. If the service cannot find the zone, the line stays a comment, with a note. The installer never changes an existing `config.yaml`: if your file has no `time_zone`, add it.

## Firewall

The integration connects to the PC on `api.port` (47392). The two installers make the firewall rule and update it when you run them again.

To make the rule yourself, run this command in PowerShell as administrator:

```powershell
New-NetFirewallRule -DisplayName "PC Mole API" -Direction Inbound -Protocol TCP -LocalPort 47392 -Program "C:\Program Files\PC Mole\pcmole.exe" -Action Allow -Profile Private
```

The rule is for the program of the service only. Thus no other program on the PC can receive data on that port from the network.

A Python install runs in `pythonservice.exe`. `sc.exe qc pcmole` shows its path. If `scripts\install-service.ps1` cannot find this program, it stops with an error and makes no rule. A rule for the port only can let a different program on the PC receive data from the network.

Home Assistant finds the PC with mDNS on UDP port 5353. On private networks, Windows already allows this port for its own network discovery.

## Optional parts

The standalone version includes these parts. For a Python install, install them yourself:

- `Pillow`: screenshots as JPEG (`screenshots.format: jpeg`). Without it, screenshots are PNG.
- The `winrt` packages: the exact media information from the media controls of Windows, also from a browser tab in the background. Without them, the agent uses the title of the window in front.

```powershell
pip install Pillow winrt-runtime winrt-Windows.Media.Control winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams
```

`pcmole selftest` shows them as `pillow` and `now-playing`, and `tzdata` as the time zone database.

## Files and folders

Only administrators can read these files:

- `config.yaml`: `C:\ProgramData\PC Mole\config.yaml`
- The database: `C:\ProgramData\PC Mole\pcmole.db`
- The service log: `C:\ProgramData\PC Mole\logs\pcmole.log`
- Screenshots (only with `screenshots.save_to_disk`): `C:\ProgramData\PC Mole\screenshots\`
- An update during its installation: `C:\ProgramData\PC Mole\update\`
- The installer output of the last update: `C:\ProgramData\PC Mole\update-install.log`
- The result of the last update: `C:\ProgramData\PC Mole\install-result.json`
- The publisher of the installed copy (for the update check): `C:\ProgramData\PC Mole\signer.json`
- The last configuration that loaded: `C:\ProgramData\PC Mole\config.last-good.yaml`
- With `pcmole make-cert`: `api-cert.pem` and `api-key.pem` in the data folder

The agent runs as the user, so it cannot write to the data folder. Each agent writes its log to `%LOCALAPPDATA%\PC Mole\logs\agent-<session>.log`.

## If a user cannot sign in

If PC Mole blocks a user by mistake, do one of these steps:

- Run this command as administrator:

  ```powershell
  python -m pcmole unblock-all
  ```

- In Home Assistant, switch off the **Time limits** switch.

`unblock-all` opens the sign-in for the accounts in `config.yaml` and for the accounts that the event log of the service names. It also gives back the logon hours that an administrator set for an account before the block.

## Antivirus programs

If your antivirus program stops PC Mole, do one of these steps:

- Run `defender-exclusion.ps1` from the zip file as administrator.
- Add an exclusion for `C:\Program Files\PC Mole` in your antivirus program.

For a Python install, the script also excludes the first `python` in `PATH`. It does this only if only administrators can change its folder. Otherwise it shows a warning and makes no exclusion. An exclusion for a Python in a user profile includes all files that the user puts there.

For more information, see [ANTIVIRUS.md](ANTIVIRUS.md).
