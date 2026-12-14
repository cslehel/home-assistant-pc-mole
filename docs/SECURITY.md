# Security and tamper resistance

This document tells you how PC Mole protects the limits against a limited user. It also tells you what PC Mole cannot do, and how to prepare the PC. For the meaning of the terms, see [TERMS.md](TERMS.md).

## The goal

**A limited user must not be able to stop the service and so get more time.** In Windows, a limited user must have a **standard account**, not an administrator account. This is the correct setup for each parental control. It is the security boundary that Windows supplies.

The **Monitored account is an administrator** problem sensor in Home Assistant checks this boundary. It comes on when an account that PC Mole controls is in the local Administrators group. Its `accounts` attribute names these accounts. In workplace mode, the check applies to the accounts that PC Mole records.

An administrator account can stop PC Mole with one "Yes" in a UAC prompt. The service checks the accounts every 10 minutes and after it reads the configuration again. The event log records `admin_account`.

## What a standard user cannot do

A standard user cannot:

- stop, pause or restart the service (with the Services console, `sc stop`, `net stop` or `taskkill`);
- disable the service or change its start type;
- delete the service or change its configuration;
- get more time by an end of the agent. The service starts the agent again and continues to count the time.

An **administrator** can always do all of these actions. This is intentional.

## How the service enforces this

The installer applies two standard Windows mechanisms. Commercial parental control products use the same mechanisms. `install.cmd` applies them for the standalone version, and `python -m pcmole install` for a Python install.

1. **A strict security descriptor of the service (DACL).** Interactive users, services and authenticated users lose the rights to stop, pause, configure and delete the service. They keep only the right to query and read. Administrators and LocalSystem keep full control. Windows audits each attempt to stop, configure or delete the service (SACL). See `HARDENED_SDDL` in `pcmole/hardening.py`.

   The default service permissions of Windows already prevent standard users from a stop of services. The hardening applies this rule again, in case a different tool changed it. It also adds the audit, and it makes the automatic restart useful.

2. **Automatic restart after a failure.** If the process ends unexpectedly, the Service Control Manager starts it again after 5 seconds. Only an administrator can end the process. See `set_recovery()`.

To apply or remove these mechanisms yourself, use these commands:

```powershell
python -m pcmole harden      # apply the DACL and the restart (the installation already does this)
python -m pcmole unharden    # restore the default permissions (remove already does this)
sc.exe sdshow pcmole         # show the current descriptor
```

`python -m pcmole install --no-harden` installs the service without the DACL restriction. For the standalone version, use `install.ps1 -NoHarden`, and use `"C:\Program Files\PC Mole\pcmole.exe"` in place of `python -m pcmole`.

The standalone installer puts the program in `C:\Program Files\PC Mole` intentionally. The service runs as LocalSystem, so its executable must be in a folder that only administrators can change.

## The data folder

`C:\ProgramData\PC Mole` contains `config.yaml` (with the tokens and the parent PIN), the database and the service log. By default, each user can read the folders under `ProgramData`. Thus the installer, `harden` and each start of the service give access only to Administrators and LocalSystem (`secure_data_dir()` in `pcmole/hardening.py`).

At the same time, each other account that the folder names in its own permissions loses its access. Windows Explorer adds such an entry when an administrator under UAC opens the folder and clicks **Continue**. All items in the folder then inherit the entry, and that account can read `config.yaml` without elevation.

Edit `config.yaml` in an editor that runs as administrator. The agent of each session writes its own log to `%LOCALAPPDATA%\PC Mole\logs`.

### If the data folder is not safe

**If the service cannot make the data folder safe, the installer installs nothing and the service does not start.**

Before the installation, each user can make items in `C:\ProgramData`. This includes a *junction* with the name `PC Mole` that points to a folder of that user. Then `config.yaml` is in a folder that the user controls. With `commands:`, that user then controls the full PC as LocalSystem.

Thus the installer, `init-config`, `harden` and each start of the service check two conditions (`ensure_data_dir()`):

- the data folder is a real folder;
- the restriction of the access worked.

If a condition is not true, they stop with an error. For the service, this means: no time limits until an administrator examines the folder. This is intentionally the smaller risk. A service that does not run is easy to see. The Services console shows it as stopped, Home Assistant shows it as unavailable, and the Windows event log shows an error. The other choice is a service that runs each command that a limited user writes into its configuration.

After the restriction, a standard user cannot bring the folder back into such a state. Thus a limited user cannot use this to switch off the limits. Windows starts the service again every few seconds, so a short problem goes away automatically.

To recover, run `rmdir "C:\ProgramData\PC Mole"`. This command removes the link, not the folder that it points to. Then run the installer again.

### Files from other accounts

The service does not take over files that were in the folder before the restriction and that belong to a different account. Examples are a `config.yaml`, or a `pcmole.db` with limits and bonus time. The standalone installer lists such files before any part of PC Mole uses the folder, and waits for you.

When the folder becomes protected for the first time, the service moves these items into a `quarantine-<date>-<time>` folder in the data folder:

- each item that does not belong to LocalSystem, to the Administrators group or to a member of that group;
- each link and each hard link.

The service does not use the moved items. The quarantine folder has the same restriction as the data folder. The service log tells what the service moved. Examine the items, then delete them, or move back the items that you know.

If the service cannot move an item (for example, a file that a different program keeps open), it does not use the folder, as above. In a folder that already has the restriction, the service moves nothing: only administrators can put items there. The service takes over the ownership and the permissions.

### If config.yaml does not load

**A configuration that does not load does not switch off the limits.** At each start, the service keeps its configuration as `config.last-good.yaml`. If `config.yaml` does not load at a later start, the service runs with that copy. It reports the error in the service log, in the Windows event log and with a `config_invalid` event, until you correct the file.

## What the service trusts from the agent

The agent runs as the limited user, so that user can change each report of the agent. Thus the service:

- uses the reports of the agent (idle time, the app in front, the website) for the time count and the rules;
- never uses these reports for file names or commands. For example, the service can store a screenshot only as `.jpg` or `.png` in the screenshots folder;
- continues to count the time when a user ends the agent. If the agent did not lock a session, the service disconnects the session to lock it;
- accepts only one program on the agent port. The service uses the port exclusively, so no other program can listen on it while the service runs;
- accepts only one agent for each session. The agent identifies itself with a random token that the service makes for each start.

### Without an agent

Without an agent, the time limits continue. But no part closes a blocked program, reads the website or applies focus mode. A user can end the agent again and again. A user can also stop the agent from a connection with a program that takes all places for new agents. The service sees the two cases (`agent_killed`, `agent_silent`).

An agent can tell the service that Windows ends its session (a sign-out). The service lets that agent go without a tamper warning, and does not start a new agent there for up to five minutes. A user who sends this message and then ends the agent gets no more than these minutes. `agent.required` still applies to the seat.

With `agent.required: lock` (or `logoff`), the service also acts. It locks or signs out the seat of a limited user whose agent has not reported for `agent.required_after_seconds`. This applies only to a user with rules, blocked items or focus mode. The default wait is 120 seconds, longer than the time that the watchdog needs to replace a silent agent. The user gets a message with the reason. The default of `agent.required` is `off`.

### A changed agent

[PRESENCE.md](PRESENCE.md#what-a-changed-agent-can-do) describes what a changed agent *can* do:

- report idle time, if the limits do not count idle time;
- report a different program name to the rules for programs;
- report a different website.

Program rules and the block list find programs by their file name. They do not find a renamed executable.

The `site_unknown` flag marks a web app window whose address the agent could not read. This flag can only make focus mode stricter. A changed agent that omits the flag gets nothing that it cannot get with a report of a different website.

### Websites known only from the window title

Sometimes the agent knows a website only from the window title. Possibly the agent could not read the address bar yet, or UI Automation pauses after a failure. Such a website is enough for a block list, but never for an allowed list.

- **With `url_method: uia`**, focus mode does not accept such a page as an allowed website, because a page can put each name into its title. `focus.allow_unknown_sites` changes this.
- **With `url_method: title`**, the title is the only data. This is the documented limit of that method.

## The parent PIN

- **Use `parent_pin_hash` or `parent_pin`.** `pcmole pin-hash` asks for the PIN and shows the salted value. The service also reads the older `parent_pin_sha256`.
- **Put the PIN in quotes in YAML** (`parent_pin: "0123"`). Without quotes, a leading zero changes the PIN. The service logs a warning in this case.
- **The service asks for the PIN for each change that gives a user more.** This includes more minutes and a higher or removed limit (today, weekday, weekend, weekly, for each rule). It also includes your own allowed list for focus mode, the end of a pause or of focus mode, and a later bedtime. A screenshot, the removal of a block list entry, and a limit or rule switched off also need the PIN.
- **To also protect the "Parent at home" switch**, add `parent_present` to `time_limits.pin_required_for`.
- A lower limit, or the same value again, needs no PIN. It also does not start the grace period again.
- After `pin_max_attempts` (5) wrong attempts, the service locks the PIN for `pin_lockout_seconds` (300 seconds). A restart of the service does not end this time.
- The service never writes the PIN to the log. For a command that it cannot read, the log records only the size, not the text.

## Self-update

With `updates.allow_install` (the default), the service can replace itself with a release from `updates.repository` on GitHub. It does this when Home Assistant asks for it, or automatically with `updates.auto_install`.

> [!WARNING]
> **Protect the GitHub account of the repository.** The service runs as LocalSystem. Thus a person who can publish a release in that repository can run code on the PC, unless the releases have a signature (see below).

The service always checks these conditions:

- the download uses HTTPS to GitHub only. The service refuses redirects to other servers;
- the file agrees with the SHA-256 checksum that GitHub publishes;
- the archive unpacks into its staging folder only, and it contains a PC Mole package;
- the package is the announced version and newer than the installed version. The `VERSION` file tells the version, and the signed catalog covers this file. Thus nobody can supply an old release with known faults under a new name, and no update goes back to an earlier version.

Do these steps:

- Keep the default `repository`, unless you publish your own builds.
- Protect that GitHub account with two-factor authentication.
- To only get a message about new versions, set `allow_install: false`.

The service sends a `github_token` for a private repository only to `api.github.com`.

An update that fails does not leave the PC without limits. The installer keeps the previous version until the new version runs, and puts it back otherwise ([INSTALL.md](INSTALL.md#how-the-installer-replaces-a-running-version)). The **PC Mole update** entity shows the failure, and the service does not try that version again automatically.

### Code signature of an update

Before any part of a download runs, the service reads its Authenticode signatures with the tools of Windows (`pcmole/codesign.py`).

**A signed copy stays with its publisher.** When the installed `pcmole.exe` has a valid signature, the service installs an update only if these conditions are true:

- `pcmole.exe`, `pcmole-agent.exe`, the installer script `install.ps1` and the catalog `pcmole.cat` of the package have valid signatures of the same certificate. The update runs `install.ps1` as LocalSystem.
- Each file in the package is exactly what the catalog lists. The catalog covers the bundled runtime (Python and its libraries). The runtime comes from other publishers and cannot have the PC Mole signature.

Thus a person who takes over the GitHub account cannot send code to the PC without the signing key. You do not have to configure this.

After a renewal, the service also accepts a certificate with these properties:

- it has the same subject;
- its issuer is the same intermediate certificate authority: the same CA certificate, or one with the same name and key;
- its chain ends in the same root certificate.

The name alone is not enough, because each certificate authority can issue it. The root alone is also not enough, because a public certificate authority shares its root with all its customers. For a renewal from a different issuing CA, use `updates.trusted_signers`.

More rules:

- `updates.trusted_signers` (a list of certificate thumbprints) pins the certificate. Only these certificates can sign, whatever the signature of the installed copy is.
- `updates.require_signature: true` refuses unsigned updates, also when the installed copy has no signature.
- The service always refuses a signature that is present but broken, and a package that is different from its catalog.

**If the service cannot read a part, it refuses the update.** Examples: a file whose signature the service could not check, a catalog that is not a catalog, PowerShell that does not answer.

The service writes the publisher of the installed copy at its first start (`signer.json` in the data folder). After that, only a different valid publisher can replace it. An executable that reads as unsigned, or that the service cannot read, never changes a signed installation into one that accepts unsigned updates.

- **To go back to unsigned builds intentionally**, install one by hand and delete `signer.json`.
- **A self-signed certificate is its own root.** After you replace it, add the new thumbprint to `updates.trusted_signers`.

An **unsigned** copy has nothing to compare with. It accepts unsigned updates, unless `require_signature` is set. Then the warning about the GitHub account applies fully.

The release workflow signs the executables and makes the signed catalog when the repository has a code-signing certificate (`SIGN_PFX_BASE64` and `SIGN_PFX_PASSWORD`). Without a certificate, the releases have no signature.

- The signing runs in a separate job, only for a release, in the GitHub environment `release-signing`.
- This job runs nothing from PyPI or from the repository before it removes the certificate again. Keep the two secrets in that environment, and give the environment required reviewers.
- The build installs its tools from `packaging/requirements-lock.txt` (exact versions with hashes, from `packaging/make_lock.py`), if that file exists. It uses the pip of the pinned `setup-python` action and does not update pip from PyPI.

Windows counts a certificate that it does not trust (a self-signed certificate) as no signature, until you install the certificate as trusted on the PC. The service log and the `signature` attribute of the **PC Mole update** entity show the result of the last check. A refusal is also in `error`.

## The local API

PC Mole connects to no broker and to no cloud service. The local API is its only network interface, together with the outgoing update check and the mDNS announcement.

> [!WARNING]
> **Keep the token as secret as an administrator password.** Each person with the token can control the PC. That person can shut down the PC, run the configured `commands:` and start programs in the session of a user (`launch`). With `api.allow_config_edit` (off by default), that person can also change `config.yaml`, which includes `commands:` that run as LocalSystem.

- **Token length**: a token that the network can try (an `api.host` other than this PC) must have at least **12 characters**. A shorter token is a configuration error. `setup-api` and `api-token` make tokens of 32 characters. A PC that ran with a shorter token before version 0.8.0 still starts with it, and reports a *Service problem* until you replace the token. A service that does not start applies no limits.
- **Who asked**: the event log records the token and the address of each change through the local API (`origin`: "admin token from 192.168.1.20"). For a request from the "My time" page, it records the user. Thus the question "who gave Kevin two hours" has an answer.
- **Limits of the values**: the service limits the minutes from the local API where it stores them. The limit is one day for daily figures and one week for weekly figures.

### Separate the normal control from the administration

Use `api.admin_token`. Then these requests need the admin token, and `api.token` (the token in Home Assistant) cannot do them ([API.md](API.md#authentication)):

- the configuration and its reload;
- your own commands;
- the installation of a PC Mole update;
- `launch` with a command line of its own (`"command"`). The agents run it through the shell in each active session, also in the session of an administrator.

To start an app from `apps:` by its name stays a normal control. A person who gets the normal token can then give time (with the parent PIN), but cannot run programs or remove the PIN.

### The user simulator relay

The **user simulator relay** ([API.md](API.md#user-simulator-relay)) is a test tool.

- It is off until you switch it on, and it switches itself off after 8 hours.
- To switch it on, and to send each request through it, the admin token is necessary.
- While it is on, the admin token can control a [user simulator](../tools/usersim/README.md) that a person started in the session of a user: input, programs, sign-out. It reaches nothing where no simulator runs.
- The relay sends no token. The simulator accepts a connection without a token only if Windows reports that the PC Mole service owns it.
- The event log records the relayed requests. In workplace mode, the relay sends no screenshot.

### More protection of the local API

- **Use HTTPS when the local API is open to the network** (`pcmole make-cert`, [API.md](API.md#https)). Over plain HTTP, each device on the network that can listen reads the token. Home Assistant pins the fingerprint of the certificate.
- **Use a long token.** After ten wrong tokens, the service locks out that address for a minute, with 429 and `Retry-After`. The PC itself counts as one address, whatever `127.x` or `::1` address it uses. An IPv6 address counts by its /64 prefix. A short token is still weak: use the token of `pcmole api-token`.
- **Connections**: the number of connections has a limit in total and for each address, and the PC itself counts as one address. Some places are only for connections with a valid token. Thus a flood of connections without a token cannot lock out Home Assistant.
- **The port**: no other program on the PC can take the port of the local API. The service uses it exclusively, also on `[::1]` next to `127.0.0.1` (or on `[::]` next to `0.0.0.0`), because `localhost` can point there. The firewall rule of the installers is only for the program of PC Mole. `scripts/install-service.ps1` makes no rule if it cannot find that program. Otherwise, a program of a limited user that listens on that port can receive the token of Home Assistant.
- **Web pages**: a web page in a browser on the PC cannot read the local API. The service answers requests without a token only for a host name of this PC. This is an IP address, `localhost`, the PC name, or a name in `api.allowed_hosts`. The service refuses WebSocket connections from other websites, and no web page can show the setup page in a frame.
- **The setup page** is available to each client that can reach the port. It contains no data and asks for the token. It keeps the token only for that browser tab (session storage, which goes away when you close the tab). **Forget token** removes it immediately.
- **Reads on the PC**: by default, reads from the PC itself need no token. Thus each user on the PC can see who is signed in and what the other users do. To stop this, set `api.read_token` ([API.md](API.md#authentication)). This token can only read. With it, a read on the PC also needs this token or the main token.
- **New addresses**: the integration never follows a discovery announcement to a new address for a PC that it already knows.
- **Shared budgets**: with `time_limits.shared_budget`, the usage on the other PCs comes from Home Assistant (the `peer_usage` command). This command needs the token, but not the parent PIN. The service ignores invalid and negative values. Thus a person with the token can report less usage on *other* PCs, but never less usage on this PC. The service keeps figures that stop to arrive.

## What keeps the service running

- **The main loop has a watchdog.** The service isolates each step of a round against errors. But a call into Windows that never returns stops the time count and the limits for all users, while the local API continues to answer. If a round does not end after `time_limits.watchdog_seconds` (five minutes), the service writes the state of each thread to its log and ends itself. Windows starts it again a few seconds later.
- **Account changes do not stop the loop.** A sign-in block can take many seconds (`net.exe`, a slow domain controller). It runs on a separate thread, and the loop and each API call continue.
- **The service makes a backup of the database each day** (`storage.backups`: three copies next to it). If the service finds the database corrupt, it moves the database to a different name and uses the newest good copy. This copy includes the data that only Home Assistant set: rules, the block list, limit changes and the bonus minutes.
- **If the database does not open, the service still runs.** It applies the limits of `config.yaml` from memory, reports itself as degraded with the reason, and tries the file again every minute. It adds the time that it counted in the meantime.
- **If `config.yaml` stops to load, you lose only the last edit, not the limits.** This applies at the start of the service and while it runs. Home Assistant gets a message in the two cases.

## Why the service is not impossible to stop

A service that even an administrator cannot stop needs methods that look like malware. Each method also causes a serious problem for the owner of the PC:

| Method | Why PC Mole does not use it |
|---|---|
| A "critical" process (`RtlSetProcessIsCritical`) | An end of the process **stops Windows with a blue screen** (`CRITICAL_PROCESS_DIED`). This is dangerous for the user. |
| A block of Task Manager or the Services console | This stops the normal administration. An administrator can remove the block easily. |
| A hidden process or a rootkit | This is malware behavior, and **antivirus programs then report PC Mole**. |
| Two watchdog processes that start each other again | Antivirus programs look for this pattern specifically. |

Also, each of these methods prevents the owner from an update, a change of the configuration or a removal of the software. A critical process can make the PC unable to start. The standard user boundary reaches the real goal (the limited user cannot go around the limits) without these risks.

## Checklist for a tamper-resistant setup

1. **Set `time_limits.time_zone`** (for example `Europe/Budapest`). The clock and the time zone of the PC decide the day. By default, a standard user can change the **time zone** (not the clock). With `time_limits.time_zone`, the days, allowed hours and bedtimes use that zone, whatever Windows uses.

   The installer and `init-config` set this line to the zone of the PC at that time, and `check-config` shows it. If the zone was unknown, the file tells you, and you must add it. The installer never changes a configuration from an earlier version: add the line yourself.
2. **As an alternative to step 1**, remove *Users* from "Change the time zone" in the local security policy (`secpol.msc` → Local Policies → User Rights Assignment).
3. **Give each limited user a standard account** (Settings → Accounts). `net localgroup Administrators` must **not** list the user.
4. **Keep a separate administrator account**, with a password that the limited users do not know.
5. **Install the service with the hardening** (the default).
6. **Use `block_method: logon_hours`** (the default) **or `disable_account`.** Thus a user cannot sign in again after a sign-out.
7. **If you use rules, a block list or focus mode, set `agent.required: lock`.** Thus a seat whose agent a user keeps away does not stay usable.
8. **Optional: set a BIOS or UEFI password and disable the start from USB.** Thus nobody can reset the account offline. This is outside the scope of PC Mole, but it is part of the same threat model.

If a limited user is a local administrator, no software in user space can control that user reliably. The correct answer is a standard account for that user, not methods that hide the software.
