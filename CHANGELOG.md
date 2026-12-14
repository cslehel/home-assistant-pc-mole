# Changelog

This file lists all important changes of the project. The versions follow [semantic versioning](https://semver.org/). The release workflow publishes the section of the tagged version as the release notes. For the meaning of the terms, see [TERMS.md](docs/TERMS.md).

## [Unreleased]

## [0.9.2] - 2026-12-14

This version contains the results of a review of the service and the integration. It also contains the results of the user simulator run of 0.9.1 on the laptop (a console seat and a Hydra Multi-Seat seat).

### Install

- **Standalone version for Windows:** update from the **PC Mole update** entity in Home Assistant. Or download `pcmole-0.9.2-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** only the version number of the integration changed. The update of the integration is optional. You can update the PC and the integration in each order.

### Fixed

- **No "login unblocked" at each start.** Each start of the service wrote `login_unblock` to the event log for each limited user. Home Assistant got a *login unblocked* event, and its device trigger fired, also when the account was always open. On the laptop, 55 of 70 such lines came from starts. Now the first block or unblock after a start reads the account first. If the account already has the wanted state, there is no change: no line in the log and no event.
- **An uninstallation unblocks each account that PC Mole blocked.** `pcmole remove` opened the sign-in only for the users of `time_limits`. It missed the users that workplace mode puts aside (`unblock-all` did not miss them). It also missed an account that `manage_unknown_users` blocked, and an account that somebody removed from `config.yaml` while it was blocked. Such an account stayed blocked without PC Mole.
- **`remove` and `unblock-all` now open the same accounts.** These are the accounts of `config.yaml`, and each account that the event log reports as blocked and not unblocked since. The commands read the database without a change, and give back the logon hours that the account had before. If an account cannot be unblocked, the command names it.
- **Logon hours from an earlier block do not come back by mistake.** When PC Mole blocked an account that was open at all hours, an older memory of logon hours stayed. This memory came from an earlier block whose restore failed, or from before a reinstallation. The next unblock then put those old hours back.
- **The last installation that the entity shows is the one that just finished.** After an update, the `last_install` attribute of the **PC Mole update** entity still named the previous update, until the next restart. The installer writes its result only when the new version runs, and that version read the file at its start. Now the service reads the file again when it changes, on its next round, about a minute after the start.
- **Focus mode says "this page" for a page.** Focus mode closed a browser tab with the message "Focus mode is on - this app is not allowed right now." The record said the same. Now they say "this page is not allowed right now", also in Hungarian, German, French and Spanish. A `focus.message` of your own still applies to the two cases.
- **A page closed before PC Mole read its address stays recorded under the name of the browser**, as before. Examples are a page that still loads, or a new tab. The service does not take the window title.
- **The user simulator (`tools/usersim`, 1.2.3):** `focus` and `blocked_site` accept a tab recorded under the name of the browser as the reason in the state. The tab must have closed after the page opened. Before, `focus` warned when PC Mole closed a page before it read the address.

## [0.9.1] - 2026-12-14

This version contains the results of the first full run of the user simulator on the laptop. The run used the two modes, a console seat and a Hydra Multi-Seat seat.

### Install

- **Standalone version for Windows:** update from the **PC Mole update** entity in Home Assistant. Or download `pcmole-0.9.1-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** only the version number of the integration changed. The update of the integration is optional. You can update the PC and the integration in each order.

### Fixed

- **The service no longer signs out a locked Hydra seat.** On a Hydra seat, the agent read its desktop as unlocked while the seat showed its lock screen. The service took the lock for a failed lock and signed out the locked seat (`multiseat.lock_fallback`) half a minute later. The seat then stayed dark until a restart of the PC. Now the agent also counts the lock message of Windows to its session (`WM_WTSSESSION_CHANGE`). This message can only add a lock, so the service judges a normal session as before.
- **The data folder removes access that an account got by name.** When an administrator under UAC opens `C:\ProgramData\PC Mole` and clicks **Continue**, Windows Explorer gives that account access by name. All items in the folder inherit this access, and `/grant:r` left the entry. Thus the account could read `config.yaml` (with the token) without elevation. Now each start of the service removes all accounts except Administrators and LocalSystem from the own permissions of the folder, and logs it.
- **The user simulator (`tools/usersim`, 1.2.2):**
  - `blocked_app` can start again. The client took its `name=` (the program) for the name of the scenario. Thus `call scenario blocked_app name=x.exe` asked for a scenario with the name `x.exe`. Now `scenario` in `POST /scenario` names the scenario (`name` still works without it). The client sends the two, unless the scenario has its own `name`.
  - `blocked_app` is a `skip`, not a failure, when its program never came to the front. After a restart, the on-screen display of the laptop kept the front. PC Mole closes only what is in use.
  - `blocked_site hold_shift=true` is a `skip` when only the tab closed and the window stayed. In this case, the browser also did not see the held Shift key (with Shift, Ctrl+W closes the window). A Hydra seat does this with the input of the simulator. Before, the scenario counted it as a failure of PC Mole.
  - The README expected five idle minutes from the idle check of workplace mode, after five minutes without input. The first two minutes (`activity.idle_seconds`) are not idle yet, and count as other time.

## [0.9.0] - 2026-12-13

This version adds sign-in hours: a start and an end for each limited user. Outside these hours, the user cannot sign in. At their end, the service warns the user and signs the user out. The sign-in hours replace a scheduled task that signs out all users at a fixed time. A sign-out no longer counts as tampering, and the user simulator tests the sign-in hours on a real PC.

### Install

- **Standalone version for Windows:** update from the **PC Mole update** entity in Home Assistant. Or download `pcmole-0.9.0-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** update the integration and restart Home Assistant. The integration contains the *sign-in from* and *sign-out at* entities (the new `time` platform) and the `pcmole.set_sign_in_hours` action. You can update the PC and the integration in each order.
- **Sign-in hours:** set them for each limited user in `config.yaml` (`sign_in_hours: 07:00-20:00`, see [Sign-in hours](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/HOMEASSISTANT.md#sign-in-hours)). You can then remove a scheduled task that signs out all users. PC Mole never signs out an unlimited user. Thus keep the task if it must also sign out the accounts of the parents.

### Added

- **Sign-in hours.** Set `sign_in_hours: 07:00-20:00` for a limited user, for each day like `allowed_hours`, and also in profiles. Outside these hours, the user cannot sign in. At their end, the service warns the user and **signs the user out**. It does this also when the `action` of the user only locks, and also when the daily limit locked the user earlier.
- **Compared with a scheduled task**, the sign-in hours give warnings first, a sign-in block until the next start, and nothing for unlimited users. The user sees them as allowed hours (tray, warnings, **My time**).
- **Sign-in hours from Home Assistant.** Each limited user gets two `time` entities, **sign-in from** and **sign-out at** (the start and the end of today). A change of one of them makes the two values the sign-in hours of each day, in place of `config.yaml`, until `pcmole.clear_overrides`.
- **The action and the command.** The action `pcmole.set_sign_in_hours` (`start`, `end`; neither: the hours of `config.yaml`) and the JSON command `set_sign_in_hours` (`hours`, written as in `config.yaml`) do the same. Longer hours need the parent PIN. The integration now sets up the `time` platform.
- **The user simulator tests the sign-in hours** (`tools/usersim`, 1.2.0). The scenario `sign_in_hours` closes the sign-in today a few minutes from now, for a few minutes. Shorter hours need no PIN. It expects a warning, then a sign-out, not a lock, whatever the `action` of the user is.
- **The end of the scenario.** The sign-out ends the simulator. When Windows ends the session, the simulator records how, and puts the hours back. If that fails, the simulator does it at its next start with a token, or with `sign_in_hours_finish pin=`. It then records what the event log of PC Mole says (`sign_in_hours_result`). The sign-in opens again after the closed minutes in each case.

### Tests

- `tests/test_sign_in_hours.py` and `tests_ha/test_sign_in_hours.py`: the sign-in hours, from `config.yaml` to the sign-out, the entities, the commands and the action. The scenario `sign_in_hours` runs against the service on a simulated PC (`tests/test_usersim_scenarios.py`).

### Fixed

- **A sign-out is no tampering.** When Windows ended a session (a sign-out from a scheduled task, or a shutdown), its agent ended with it. The service took that for an agent that a user ended. It flagged tampering ("the agent in session 1 exited 3 times in 10 minutes"). It also started new agents in the session while the session signed out.
- **How this showed with Hydra Multi-Seat**: the two seats then stayed on "Signing out" for minutes. Now the agent tells the service that its session ends. The service does not count that end, and starts no new agent there while the session goes, for five minutes at most. The agent also reports a cancelled sign-out. A new sign-in under the same session number gets its agent immediately. `agent.required` does not change.
- **The event log tells who controlled the user simulator.** The event log recorded a request that the relay sent to a simulator as `usersim` without `origin`. Now it names the token and the address, like a command.
- **The user simulator (`tools/usersim`, 1.1.3), after its first runs on a real PC with 0.8.0 and Hydra Multi-Seat:**
  - `focus` allows the simulator itself in the focus period that it starts. Before, focus mode closed the window of the simulator when it came to the front between the steps, and the run failed. With a parent PIN, this needs `pin=`. Without it, focus mode starts as before, and a note tells you.
  - `multiseat` finds the first seat by the station "Console". Hydra answers the console session for each seat, so the scenario called an additional seat the first seat. When the program that it starts does not come to the front, the check is a `skip` that tells what kept it. The scenario says "the same user at two seats" only when this is true.
  - A program that cannot come to the front tells what kept it (`why_not_focused`), not only when that window runs as administrator.
  - IDs continue across runs, as the timeline does. Before, `measure` took the closure of a program of an earlier run for its own.
  - `blocked_site hold_shift=true` holds Shift from before the page opens. In Firefox, Shift opens the Troubleshoot Mode, so there the simulator waits for the window. Before, PC Mole closed the tab before Shift was down, and the scenario passed without a test of Shift.
  - `blocked_site hold_shift=true` now checks that Shift was down before PC Mole acted (otherwise `skip`). It checks that PC Mole closed the browser or locked the seat, and did not send Ctrl+W. The page is the first page of the window, not the page after the closure. A lock also ends the wait.
  - `classify` judges a program only while PC Mole still sees it in front. If a different window took the front, the check is a `skip`. It records a check for a website, and for a browser that is not installed.
  - `delta_push` is a `skip`, not a failure, when its program never came to the front.
  - `presence` skips "passive while sound plays" on a muted seat.
  - `activity` no longer makes a second input at the same time as its first input. Windows did not tell them apart, and each scenario started with "Windows refused the input".
  - The simulator no longer takes a second Ctrl+W from PC Mole (after one that did not close the tab) for a person at the PC.
  - The simulator reads the body of a request that it refuses (no token) first. Before, on Windows, the client sometimes got a reset connection in place of the 401, and a test failed in one of five runs.

## [0.8.0] - 2026-12-12

This version contains the results of the fourth full review. It corrects each fault that the review found, and does most of its suggestions (`docs/REVIEW-2026-12-ISSUES.md`, `docs/REVIEW-2026-12-SUGGESTIONS.md`). Python 3.11 is now the oldest supported version.

### Install

- **Standalone version for Windows:** update from the **PC Mole update** entity in Home Assistant. On a PC that still runs PC Link, update from its **PC Link update** entity. `PCLink-0.8.0-windows-x64.zip` below is the package under the name for the updater of PC Link. Or download `pcmole-0.8.0-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** update the integration through HACS and restart Home Assistant. The integration contains the repairs, the **Configuration warnings** sensor, a pause with an end and the lighter connection. You can update the PC and the integration in each order.
- **Before you update, read the [upgrade notes](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/HOMEASSISTANT.md#upgrade-notes).** A token shorter than 12 characters continues to work, but the PC reports it until you replace it. Limited users get a "My time" page in the tray.

### Added

- **A pause that ends at its time.** `pcmole.block` takes `minutes` or `until` (a time). Thus "off until dinner is over" comes back without help. The **access paused** switch shows the end. To make a current pause end earlier, you need the parent PIN, as for the end of a pause.
- **Profiles by date.** `profile_schedule` gives the days of each profile: dates, date ranges (without a year: each year) and days of the week. A profile that you selected by hand stays until the schedule changes.
- **"My time".** A limited user opens a page from the tray. It shows the time left today and this week, the open hours of the day and the bedtime. It also shows the rules with their limits and the last seven days. The user can also ask for more time there. The page is on `127.0.0.1` only, behind a link for the session of the user (`time_limits.my_time`).
- **Why the service closed something.** The tray menu, "My time" and the attributes of the *activity* sensor show the last five closures of each user. Example: "16:42 youtube.com: Your daily time for YouTube (30 min) is used up."
- **Codes for more time without Home Assistant.** A parent keeps one secret for each number of minutes in an authenticator app (`time_limits.offline_codes`; `pcmole.exe offline-code` makes a secret). The user types the six digits into "My time", and the service checks them without a network. Each code works once.
- **Languages.** All texts for the user (warnings, the tray, "My time") are in English, Hungarian, German, French or Spanish (`language:`). A family can replace single texts with its own words (`messages:`).
- **`agent.required: lock | logoff`.** The service locks or signs out the seat of a limited user whose agent has not reported for two minutes. This applies to users with rules, blocked items or focus mode. Without an agent, nothing closes a blocked program, and a user can end the agent or stop its connection.
- **Configuration warnings where you look for the mistake.** The warnings about `config.yaml` (a setting with a spelling error, a limit written as `off`) are a sensor in Home Assistant (**Configuration warnings**). `check-config` also shows them, and fails on warnings with `--strict`.
- **Repairs in Home Assistant** for problems that need a person, each with the steps to do. The service does not work correctly (with the reason), an account of a limited user is an administrator, or tampering is possible.
- **The day as a schedule** (`GET /api/users/<user>/schedule`): open, bedtime, outside the hours, when the time left ends, and when the day opens again.
- **An export** (`GET /api/users/<user>/export`, JSON or CSV; a **Download** button on "My activity").
- **`pcmole.exe diagnostics`**: one zip file for a problem report. It contains the configuration without its secrets, the last logs, the output of `check-config` and `selftest`, and the health figures.
- **A JSON Schema for `config.yaml`** (`config.schema.json`, `pcmole.exe schema`). With the first line of the example configuration, an editor completes setting names and marks a name with a spelling error.
- **Who asked.** Events from a command through the local API record its token and its address (`origin` in `GET /api/events`).
- **Device triggers** for `pcmole_update_available`, `blocklist_changed` and `rules_changed`. Now each event that the PC announces has a device trigger.
- **The user simulator tests the new features** (`tools/usersim`, 1.1.0). It has scenarios for these features:
  - a multiseat seat (`multiseat`: what Windows says about the sessions, next to what PC Mole makes of them, for ASTER and Hydra Multi-Seat);
  - a pause that ends at its time (`pause`);
  - the "My time" page with a code from a secret (`my_time`);
  - the day schedule and the export (`reports`);
  - focus mode (`focus`), `agent.required` (`agent_required`), the limits of minutes (`bounds`) and pushes with changes only (`delta_push`);
  - a long run of up to twelve hours that watches the health, the time count and the agent of the service (`soak`).
- **The existing scenarios** `smoke`, `blocked_app`, `blocked_site` and `security` also check the new parts of 0.8.0. The test suite runs the scenarios against the service on a simulated PC.
- **`{"action": "my_page_link", "user": ...}`** makes a link to the "My time" or "My activity" page of a user, for a token that can send commands. This is for tests of the page. The service information also shows the setting of `agent.required`.

### Reliability

- **The service makes a backup of the database each day** (`storage.backups`, three copies). If the service finds the database corrupt, the newest good copy replaces it. This copy contains the data that only Home Assistant set: rules, the block list, limit changes and the bonus minutes.
- **A database that does not open no longer stops the start of the service.** The service applies the limits of `config.yaml` from memory, reports "degraded" with the reason, and tries the file again every minute. It adds the time that it counted in the meantime.
- **A watchdog for the main loop.** If a round does not end after five minutes (a call into Windows that never returns), the watchdog ends the process. It writes the position of each thread to the log. Windows starts the service again (`time_limits.watchdog_seconds`).
- **Account changes no longer stop the loop.** A sign-in block (`net.exe`, up to 20 seconds) runs on a separate thread. The limits of the other users and the local API continue in the meantime.
- **The service reports a `config.yaml` that stops to load while the service runs**, like one that does not load at the start. It shows **Service problem**, fires the `config_invalid` event, and shows a repair, until a file that loads is there. The previous settings stay in force.
- **An update never stops the start of the service because of a setting that the new version refuses.** Examples are a short token, a port that is no port, or a command without a command line. The checks refuse such a setting when you check or edit the file.
- **At the start of the service, such a setting passes, and the service reports it** (**Service problem**, with the names of the settings). After an update, the "last good" copy is the same file, and a service that does not start applies no limits.

### Changed

- **In focus mode, a new tab costs the tab, not the browser.** Before, the agent closed a browser window without a website (a new tab, the settings) as a program, with all allowed pages in it. The same applies to a rule on a website category.
- **A website known only from a window title is not an allowed website** in focus mode (with `url_method: uia`). The agent could not read the address bar, and a page can give itself each name. `focus.allow_unknown_sites` keeps such pages.
- **A token that the network can try must have at least 12 characters.** A shorter `api.token`, `read_token` or `admin_token` with an `api.host` other than loopback is a configuration error. `setup-api` and `api-token` make tokens of 32 characters. A PC that ran with a shorter token continues to run after the update, and reports it (see *Reliability*).
- **The service limits the minutes from the local API where it stores them.** The limit is one day for a bonus (in the two directions), a daily limit and a bedtime extension. It is one week for a weekly limit.
- **A grant that is not enough no longer starts the grace period again.** If the user is still out of time after the grant, the service signs the user out when the current countdown ends.
- **The tray tells why no time is left.** Examples: "This week's time is used up", "Today's time is used up", "25 min left this week". Before, it showed "0 min left today".
- **Less traffic to Home Assistant.** The integration asks for changes only (`/api/ws?delta=1`). The service sends a part of the state when it changed, and the full state once a minute. A flush of the database writes the changed rows, not each program and website of the day.
- **`PUT /api/config` no longer changes the file and then answers with an error.** The service checks all that can fail before it replaces the file.
- **Faster start**: the service starts faster on a data folder with many files. It starts no `icacls` process for an entry that is already safe. The service sorts the website categories once, not for each window. Between two rounds of the main loop there is always a short pause, whatever woke the loop.
- **`core.py` is split.** The main loop stays. The rest of the orchestrator is in `commands.py`, `payloads.py`, `agentlink.py`, `closing.py`, `reloading.py` and `mytime.py`. The names of the state exist once (`statekeys.py`), for the entity catalog and for the code that makes the state.

### Fixed

- **A sensor pattern that is not a regular expression no longer stops the start of the service.** The service did not check `hardware_sensors.include` and `exclude`. `exclude: ['*fan']` loaded and became the last good configuration. Then the service failed at its start, also after each restart. Now the service checks the patterns with the rest of the configuration. It leaves out a pattern that it cannot use and continues the start.
- **The log names a setting with a spelling error.** `daily_limit_minuts: 60` for a user gave no limit at all, without a message. The same occurred in a rule, in `time_limits.default_policy` and at the top level (`tim_limits:`). Now each case is a warning that tells the probable name. The file still loads.
- **`pcmole.exe pin-hash remove` makes the hash of the PIN.** Before, the command line took each service command on the line as a command. Thus a PIN (or a file name for `--config`) such as `remove`, `stop` or `start` ran as that command.
- **`pcmole.notify` with the level `error` is as urgent as it says.** The PC knows `info`, `warning` and `critical`. Before, it showed `error` like `info`, without a message box above a full-screen game. The service also did not send its own message when the agent did not answer. Now the service reads `error` as `critical`.
- **The setup page** no longer ends each save with "Restart the service for:" and nothing after it.
- **`users: kevin`** (text in place of a list) is an error that tells how to write users. Before, it gave the users `k`, `e`, `v`, `i` and `n`.
- **You can change the mode** from Home Assistant also in a `config.yaml` that starts with a byte order mark ("UTF-8 with BOM").
- **A `config.yaml` with a time stamp later than the clock** loads immediately, not when the clock reaches that time.
- **`hardware_sensors.interval_seconds: 0`** no longer makes the sensor thread read without a pause. **`agent.relaunch_backoff_seconds: 0`** no longer starts an agent that cannot start on each tick. The two values are now at least one second, with a warning.
- **The tray icon** answers each window message with a number. Before, each tooltip update, balloon and closure made pywin32 report an error ("WNDPROC return value cannot be converted to LRESULT"). Nobody saw it, because the agent has no window. A second icon in the same process gets its own handlers.
- **`unblock-all`** tells what is wrong with a configuration that it cannot read, in place of a traceback.
- **More corrections:**
  - a program recorded without its `app:` or `game:` prefix no longer removes the full state of a user from the pushes;
  - *time used this week* of a user without a limit no longer names attributes that do not exist;
  - the setup page now escapes its state "pills" like all other values.
- **A seat that only its agent reports as locked** shows the status "locked". Before, it showed "away".
- **Checks of `config.yaml`**:
  - the check reports a fraction in a whole-number setting (`api.port: 47392.9`);
  - `power.wol_port` must be a port, and negative intervals are invalid;
  - `display_name` is text, and a command needs a command line;
  - the service reads `warn_at_minutes: "5,1"` as the user meant it;
  - `hardware_sensors.max_sensors: -1` means no limit. Before, it dropped the last sensor.
- **The installer tells you when the active network is *Public*.** Its firewall rule is for private networks. Before, nothing explained why Home Assistant could not reach the PC.
- **The database takes "today" from the clock of the service** (`time_limits.time_zone`), not from the local date of the PC. `setup_logging` closes the log handlers that it replaces.

### Development

- The workflow runs the service tests also on Windows, with Python 3.12 (the version of the standalone version). On Linux, it uses Python 3.11, 3.13 and 3.14. It keeps a coverage report as an artifact. A `lint` job runs `ruff` and `mypy` (settings in `pyproject.toml`).
- Tests compare the example configuration with the settings that exist, in the two directions. They also compare the schema with the reader, each translation with the English texts, and the Python versions of the documentation with the workflow.

### Tests

- `tests/test_review4_*.py`: 211 tests. They cover the database alone, the two web pages in Node.js with hostile values, and the real tray icon on Windows. They also cover full days from the sign-in to the next morning. Last, they check that the entity catalog, the published state, the commands and the documentation agree.
- `tests/test_review5_*.py` and `tests_ha/test_review5.py`: the tests of all changes above.

## [0.7.1] - 2026-12-12

### Install

- **Standalone version for Windows:** update from the **PC Mole update** entity in Home Assistant. On a PC that still runs PC Link, update from its **PC Link update** entity. `PCLink-0.7.1-windows-x64.zip` below is the package under the name for the updater of PC Link. Or download `pcmole-0.7.1-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change. The update is optional. For a move from PC Link, see the notes of 0.7.0.

### Fixed

- **The takeover of PC Link also moves the agent folder of each user.** `%LOCALAPPDATA%\PCLink` (the log of the agent, the notice that it showed) stayed in its place. The reason: the new agents made `%LOCALAPPDATA%\PC Mole` before the installer looked.
- **Now the installer renames the folders while no agent runs.** It renames them back when it goes back to PC Link. A PC that 0.7.0 took over keeps the old folder. You can delete it.

## [0.7.0] - 2026-12-12

**PC Link has the new name PC Mole.** It does the same as before. Only the name changed, in all places. The sections below this one are for the versions with the name PC Link, and use the names of that time.

### Install

- **A PC that runs PC Link** updates itself as before: from its **PC Link update** entity in Home Assistant, or automatically with `updates.auto_install`. For this, the release has a second download, `PCLink-0.7.0-windows-x64.zip`: the same package under the name for the updater of PC Link.
- **By hand**: download `pcmole-0.7.0-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. In the two cases, the installer takes over PC Link (see *Changed*). Details: [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration is a new integration, `pcmole`. Home Assistant cannot rename an integration that is set up. Do these steps:
  1. Update the PCs.
  2. Remove the PC Link entries and the folder `custom_components/pclink`.
  3. Install PC Mole (`custom_components/pcmole`) and restart Home Assistant.
  4. Add the PCs again, with their current tokens.
- **Entity names**: the entities keep their names. Only the names with the product name change: `..._pc_link_update` becomes `..._pc_mole_update`, and `sensor.pc_link_all_pcs_...` becomes `sensor.pc_mole_all_pcs_...`. Automations that call `pclink.*` actions or wait for `pclink_event` need the new names. See the [Home Assistant guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/HOMEASSISTANT.md).
- **A Python install**: the installer does not take it over. Do these steps:
  1. Remove the service with the old version (`python -m pclink remove`).
  2. Move `%ProgramData%\PCLink` to `%ProgramData%\PC Mole`.
  3. Rename `pclink.db` in it to `pcmole.db`.
  4. Correct the paths in `config.yaml`.
  5. Install the service again (`python -m pcmole install`).

### Changed

- **The name on the PC.** The service is `pcmole` (shown as *Home Assistant PC Mole*). The program is `C:\Program Files\PC Mole\pcmole.exe`, with `pcmole-agent.exe`. The settings, statistics and logs are in `C:\ProgramData\PC Mole` (`pcmole.db`, `logs\pcmole.log`). The agent log of each user is in `%LOCALAPPDATA%\PC Mole`.
- **More names on the PC.** The firewall rule is *PC Mole API*. The Python package and its command are `pcmole`. The environment variable for a different configuration file is `PCMOLE_CONFIG`.
- **The names in Home Assistant.** The domain, the actions and the event of the integration are `pcmole`, `pcmole.*` and `pcmole_event`. The PC announces itself as `_pcmole._tcp`. The entities of the update and the mode have the keys `pcmole_update`, `pcmole_update_check`, `pcmole_update_install` and `pcmole_mode`. The unique ID of each entity starts with `pcmole_`.
- **Releases** are `pcmole-<version>-windows-x64.zip`, with a `pcmole` folder in it, from the repository `cslehel/home-assistant-pc-mole`. GitHub sends requests for the old address on.
- **The installer takes over PC Link.** When PC Link is installed and PC Mole is not, the installer does these steps:
  1. It stops the PC Link service.
  2. It copies the data folder to `C:\ProgramData\PC Mole`. The database and the log get their new names, and the paths in `config.yaml` change to the new folder.
  3. It installs and starts the `pcmole` service.
  4. It removes the PC Link service, its program folder, its firewall rule and its data folder.
- **The result of the takeover.** The installer makes the Windows Defender exclusions of PC Link again for PC Mole. The token and the certificate of the local API stay the same, so Home Assistant reaches the PC as before. If the new service does not start, the installer removes PC Mole and starts PC Link again.
- **The integration does not set up a PC that still runs PC Link.** It reports that the service is too old. Before, it made each entity a second time under its new ID.

### Fixed

- **`administrator` in the user state (0.6.7) is `null` for an account that PC Mole does not check**, for example a parent. Before, it was `false`, which meant "not an administrator".

## [0.6.7] - 2026-12-04

### Install

- **Standalone version for Windows:** update from the **PC Link update** entity in Home Assistant. Or download `PCLink-0.6.7-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change. The update is optional. The new sensor comes from the PC.

### Added

- **A warning when the account of a limited user is an administrator.** Such an account can stop PC Link with one "Yes" in a UAC prompt, whatever PC Link does.
- **How the warning shows.** The new **Monitored account is an administrator** problem sensor of the PC comes on. It names the accounts in its `accounts` attribute. The state of each user says `administrator`, and the event log records `admin_account`.
- **When the check runs.** PC Link checks the accounts that it controls every 10 minutes, and after a reload of the configuration. In workplace mode, it checks the accounts that it records. Make these accounts standard accounts.

### Fixed

- **A blocked website or program could stay up to 5 seconds too long.** The service looked at the report of the agent only on its next round. Now it looks immediately at a report with a different program or website in front.
- **A hidden window could become the program of the user.** Some vendor tools (the on-screen display of a laptop) take the front with a window that nobody sees, and keep it until the next click. That window showed as the current app and the top app of the day. Now the agent reports the last visible window in front.
- **The block message said "It will be closed"** while the tab already closed, because the message and the closure arrive together. Now it says "It is being closed."

### Changed

- **User simulator** 1.0.1 (`tools/usersim`, for tests). The smoke check reads the health of PC Link with the token where each read needs one (workplace mode). PC Link repeats a message at most every 30 seconds. When no new message comes in that time, the simulator reports this as such, not as a warning.

## [0.6.6] - 2026-12-04

### Install

- **Standalone version for Windows:** update from the **PC Link update** entity in Home Assistant. Or download `PCLink-0.6.6-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change. The update is optional. The new **PC Link mode** select comes from the PC. To use it, enable it under the entities of the PC.

### Added

- **Change between parental mode and workplace mode from Home Assistant**: the new **PC Link mode** select of the PC, and the API command `{"action": "set_mode", "mode": "workplace"}`.
- **Protection of the select.** The select is disabled until you enable it. To select a mode, you need the admin token (`api.admin_token`; without one, `api.token`), because workplace mode switches off all parental control.
- **The change of config.yaml.** The PC changes only the `mode:` line of its `config.yaml`. Thus the file always shows the mode in force. The PC applies the file as after an edit by hand. See [Switching modes](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/WORKPLACE.md#switching-modes).

### Fixed

- **A blocked website: the tab closed, then the full browser ended, and the seat locked**, all in a fraction of a second. The user simulator found this on a real PC.
- **The cause.** Each answer of the agent wakes the service immediately. These extra rounds asked the agent to close the window again, on its report from before the closure. The window was already gone, so the agent answered "nothing closed". This counted as a failure: first the tab, then the browser, then the lock.
- **The correction.** Now the service asks for a closure again only after the agent had time to report that the window is gone. For a window that really stays, the next steps follow as before.

### Changed

- **User simulator** (`tools/usersim`, for tests). The simulator reports input that Windows drops (a window in front that runs as administrator) as dropped, with the reason. Before, it reported it as sent. The Ctrl+W of PC Link no longer looks like a person at the PC. After a closure, a scenario waits a few seconds for the message of PC Link.

## [0.6.5] - 2026-12-04

### Install

- **Home Assistant:** update PC Link (HACS custom repository, or replace `custom_components/pclink`), then restart Home Assistant. On Home Assistant 2026, this repairs a **PC Link (all PCs)** entry that 0.6.4 could not set up.
- **Standalone version for Windows:** nothing changed on the PC. The update is optional (`PCLink-0.6.5-windows-x64.zip` below). Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).

### Fixed

- **The "PC Link (all PCs)" entry failed on Home Assistant 2026** ("Error setting up entry"), and the all-PCs entities stayed unavailable.
- **The cause.** In Home Assistant 2026, a device belongs to one config entry only. Thus the all-PCs device of the older versions became one device for each PC. The move of the second device into the new entry collided with the first device.
- **The correction.** Now one device stays: the device with the entities. It keeps an area set on any of them. The integration removes the other devices, and moves the entities to the remaining device with their entity IDs. A failure there no longer stops the setup of the entry.

## [0.6.4] - 2026-12-04

### Install

- **Home Assistant:** update PC Link in HACS (or in the Marketplace), then restart Home Assistant. The **PC Link (all PCs)** entry shows automatically and takes over the all-PCs device and its entities.
- **Standalone version for Windows:** nothing changed on the PC. The update is optional (the **PC Link update** entity, or `PCLink-0.6.4-windows-x64.zip` below with **install.cmd**). Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).

### Changed

- **The "PC Link (all PCs)" device has its own entry** on the page of the integration. The page lists it once, because Home Assistant sorts the entries by title. The entry of each PC contains only the device of that PC.
- **Before**, the device belonged to the entry of one PC: the PC that Home Assistant set up first. After some restarts, it showed under each PC, and each PC had two devices.
- **The move.** The entities move to the new entry automatically, with their entity IDs and history. The integration makes the entry when you set up a second PC, and removes it when fewer than two PCs stay. To work without the all-PCs entities, disable the entry.

## [0.6.3] - 2026-12-04

### Install

- **Standalone version for Windows:** download `PCLink-0.6.3-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Or update from the **PC Link update** entity in Home Assistant. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change. The update is optional.

### Fixed

- **An update download that the server ends early also continues.** In 0.6.1 and 0.6.2, a connection that closed cleanly before the end of the file ended the update with "does not match the checksum". Now the service sees this (fewer bytes than GitHub announced). It tries again from the point where the download stopped, as for a download that stalls.

## [0.6.2] - 2026-12-04

### Install

- **Standalone version for Windows:** download `PCLink-0.6.2-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. Or update from the **PC Link update** entity in Home Assistant. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change. The update is optional.

### Changed

- **Nothing in the program changed.** A PC with 0.6.1 downloads this release as its first update with the new download, which tries again automatically when it stalls. The release was made to test that on a real PC. If you skip it, you lose nothing.

## [0.6.1] - 2026-12-04

### Install

- **Standalone version for Windows:** download `PCLink-0.6.1-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. The installer updates an installed copy in place, and keeps its configuration.
- **Self-update**: a PC with 0.4.x or later updates itself (the **PC Link update** entity in Home Assistant). The version that you have makes the download of *this* update. If it stalls, select **Install** again. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change. The update is optional.

### Fixed

- **An update download that stalls no longer stops the update.** A download that stops (no data for 30 seconds, a dropped connection, a busy server) tries again automatically. It tries up to five times in the 45 minutes of the download, and continues from the point where it stopped.
- **How you see it.** The `retry` attribute of the **PC Link update** entity shows when the download tries again. Some problems stop the update immediately, because another attempt cannot help. These are a wrong checksum, a redirect away from GitHub, a certificate that does not pass the check, or a missing file.

## [0.6.0] - 2026-12-04

### Install

- **Standalone version for Windows:** download `PCLink-0.6.0-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. The installer updates an installed copy in place, and keeps its configuration. A PC with 0.4.x or 0.5.0 updates itself (the **PC Link update** entity in Home Assistant). Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** update PC Link in the Marketplace or HACS, then restart Home Assistant. The `pclink.set_workplace` action needs the new integration. The new entities come from the PC.

### Added

- **Workplace mode** (`mode: workplace`): activity statistics of employees in place of parental control. For each employee and day, PC Link records the time at the work programs, websites and website categories of the new `workplace:` section. It also records the time at other programs and websites, and the idle, away and locked time.
- **Limits of the recording.** The recording can be limited to `work_hours`, and never applies to `exclude_users`. PC Link limits nothing and takes no screenshots. The agent drops window titles, page addresses and media titles before they leave the session of the employee, and the service drops them again.
- **The tray icon** always shows that PC Link records the activity, with a notice once a day. **My activity** in its menu opens the figures of the employee. The page is on `127.0.0.1` only (`workplace.my_data_port`), behind a link that only the agent of that employee gets.
- **New entities**: *work time today* and *non-work time today*, a *Mode* sensor and the `mode_changed` device trigger. In this mode, the local API needs a token for each read. The change to this mode lets the accounts that parental mode blocked sign in again.
- **Work settings from Home Assistant** (admin level): the action `pclink.set_workplace`. The PC also gets the entities *Work hours*, *Add / Remove work program or website*, *Reset work settings* and *Work programs and websites*.
- **What happens with the changes.** The PC stores them over `config.yaml`, logs them, and fires the `workplace_changed` trigger. The tray tells the employees when their hours change. `work_hours` can also be one line, for example `"mon-fri 08:00-17:00; sat off"`. See [Workplace mode](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/WORKPLACE.md).
- **User simulator** (`tools/usersim`, for tests): a portable `pclink-usersim.exe` that runs in the session of a test account. It does what a person does there: programs with any name, websites, input or no input, sound, a lock, and tampering with the agent.
- **What the simulator records.** It records what that person sees: closed programs and tabs, messages, message boxes, the lock and the sign-out. Scenarios compare that with the local API of PC Link, in parental mode and in workplace mode.
- **The relay.** The new **User simulator relay** switch of the PC lets a client control the simulator through the local API of PC Link. The client uses its HTTPS and its admin token (`/api/usersim/<user>/...`, also the command `usersim_relay`).
- **The relay switch.** The switch is disabled until you enable it in Home Assistant. To switch it on, you need the admin token. It goes off again after 8 hours. The event log records the relayed requests.

## [0.5.0] - 2026-11-27

### Install

- **Standalone version for Windows:** download `PCLink-0.5.0-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. The installer updates an installed copy in place, and keeps its configuration. A PC with 0.4.x updates itself (the **PC Link update** entity in Home Assistant). Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** update PC Link in the Marketplace (Home Assistant 2026.11 and later) or HACS, then restart Home Assistant. The new device trigger needs the new integration.

### Added

- **Hydra Multi-Seat** ([hydramultiseat.com](https://hydramultiseat.com)), next to ASTER. While Hydra is on (its flag file or its running service), PC Link counts each disconnected session with a user as a seat in use.
- **The `multiseat:` section** with `mode: auto | aster | hydra | off`. The attributes of the **Service** sensor show what PC Link found (`multiseat`). At that time, nobody had tested it on a real Hydra PC. See [Multiseat](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/MULTISEAT.md), also for the problem with *Switch user*.
- **Device trigger and event "… had a seat that could not be locked"** (`lock_failed`).
- **Lock result.** The agent tells the service if the lock of its session worked.

### Fixed

- **A seat that PC Link could not lock stayed usable.** On an ASTER PC, PC Link did not lock the seat of a limited user when the time ended (`action: lock`). The fallback disconnects the session. This does nothing on an ASTER seat, and makes Hydra repair a seat.
- **The correction.** The lock applies a limit, and sometimes the agent could not lock the seat, or the seat is still unlocked at the next attempt. PC Link now **signs out** such a seat after a message (`multiseat.lock_fallback: logoff`, the default; `none` only reports it). A lock from Home Assistant never signs out a seat. Normal sessions keep the disconnect as the fallback.
- **"Last boot"** no longer changes by a few seconds without a restart. PC Link calculated the boot time from the clock, which Windows adjusts continuously.

### Changed

- **"Time used" of users without a limit** (not in the list, or `unlimited: true`) counts only the time in use. Before, it counted each minute of an unlocked session. Thus a PC that stayed on overnight showed the full day since midnight.
- **What no longer counts for these users**: idle time after the idle threshold, away time and locked time (the same as `count_idle: false`). A user in the list can set `count_idle: true` to count it again. Users with a limit do not change.
- **No repeated lock.** While its user is out of time, PC Link no longer asks an already locked session to lock again every 30 seconds.
- **Ready for the Marketplace.** The repository is ready for the Home Assistant Marketplace (the HACS default list). It has HACS validation without ignored checks, the current hassfest, and `hacs.json` without the old `render_readme`.

## [0.4.1] - 2026-10-20

### Install

- **Standalone version for Windows:** download `PCLink-0.4.1-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. The installer updates an installed copy in place, and keeps its configuration. A PC with 0.4.0 updates itself (the **PC Link update** entity in Home Assistant). Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).

### Fixed

- **Directly after the installation, the service could stop again.** Windows refused its first "service started" message for the event log, and the service took that as a fatal error. The installer then reported a failed installation, and did not add the firewall rule for the local API. Now PC Link only notes a refused message in its own log.

## [0.4.0] - 2026-10-20

### Install

- **Standalone version for Windows:** download `PCLink-0.4.0-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. The installer updates an installed copy in place, and keeps its configuration. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Updates:** PC Link now updates itself from these releases. Use the **PC Link update** entity in Home Assistant, or set `updates.auto_install: true` for automatic installation. Version 0.3.0 cannot do this yet: update a PC with 0.3.0 once by hand, as above. A private repository needs `updates.github_token`.
- **Home Assistant:** update PC Link in HACS, or copy `custom_components/pclink` into your configuration again.

### Removed

- **MQTT:** PC Link no longer connects to an MQTT broker. The local API (`api:`; `pclink.exe setup-api` sets it up) with the PC Link integration is the only connection between Home Assistant and the PC.
- **The advantages**: no broker credentials on the PC, no broker that can take all PCs offline, and one dependency (`paho-mqtt`) less.
- **What went with MQTT**: MQTT discovery and device triggers, the MQTT availability sensor and the command topics. Retained screenshot images also went (the camera reads `GET /api/users/<user>/screenshot`), and the MQTT roll-up of all PCs. The "PC Link (all PCs)" device of the integration replaces the roll-up, and shared budgets work through the integration.
- **Removed settings and data**: `mqtt:`, `fleet.publish_rollup`, `fleet.device_name`, `screenshots.retain`, the `test-mqtt` command, `mqtt_connected` in `GET /api/health`, and the `fleet` key of the PC state.

### Added

- **A connection to Home Assistant in one step:** `pclink.exe setup-api` opens the local API for the network. It makes a token and an HTTPS certificate, and writes them into `config.yaml` (the rest of the file stays). It restarts the service and shows the token. It keeps an existing token and certificate.
- **The installer and setup-api.** The standalone installer runs `setup-api` itself when the local API is not set up. A new configuration already contains it. At the end, the installer shows the token (`setup-api --show`). Thus a discovered PC in Home Assistant needs only the token.
- **Rules from Home Assistant:** `pclink.set_rule` makes a rule for apps or websites for a user, or changes one (also one from `config.yaml`). A rule has programs, websites, limits for each day, allowed hours and a block. `pclink.remove_rule` removes it, or restores the configured rule. A change that allows more needs the parent PIN. A new or stricter rule does not.
- **Weekly limits for each rule:** `weekly_limit_minutes` on a rule, with a *remaining this week* sensor and a *weekly limit* number. `pclink.rule_limit` takes `scope: weekly`.
- **"PC Link (all PCs)" in the integration:** with two PCs or more, the integration calculates the roll-up device itself. It shows the PCs online and in use, and for each user the total time today, the status and the PCs of the user.
- **Shared budgets through the integration:** with `time_limits.shared_budget: true`, the integration sends each PC the usage on the other PCs. Thus one daily or weekly limit applies to all PCs.
- **A display switch for each user:** Home Assistant can switch the monitor of the seat of a user off and on (`pclink.display`, `agent.display_control`).
- **`time_limits.time_zone`:** the days, allowed hours and bedtimes can use a fixed time zone in place of the setting of the PC. A Python install needs the `tzdata` package (now in `requirements-windows.txt`).
- **Updates of PC Link from Home Assistant:** a **PC Link update** entity shows the installed version and the latest release. It installs the update on the PC (standalone version). `updates.auto_install: true` does it automatically.
- **Block apps and websites from Home Assistant:** *block* and *unblock* text entities for each user, and a *blocked apps and websites* sensor. The actions are `pclink.block_item` and `pclink.unblock_item`.
- **Idle time and away time:** the sensors *idle time today* and *away time today*. The usage report also gives the active, passive, idle, away and locked minutes.
- **Usage report:** a sensor *usage in the last 10 h* for each user, with the applications, games and websites of that period. The action `pclink.usage_report` gives other periods, and also `GET /api/users/<user>/report`. PC Link now also records the usage for each hour.
- **Media information.** In the standalone version, the media information comes from the media controls of Windows. Thus PC Link reports music or video in a browser tab in the background. The agent reads the address bar of Firefox correctly.
- **Wake up** button in the integration (Wake-on-LAN). It also works after a restart of Home Assistant while the PC was off.
- **Icons.** The integration has its own icon, and the executables have a new icon.
- **Start without the PC.** When the PC is off at the start of Home Assistant, the integration loads from its last known state. It no longer waits for the PC.
- **Requests for more time:** the menu of the tray icon shows "Ask for more time" (`time_limits.time_requests`: amounts, wait time, expiry, daily maximum). The parent approves or denies from Home Assistant (`pclink.answer_time_request`, approve and deny buttons, the `time_requested` trigger). An approval needs the parent PIN.
- **Profiles:** named sets of changes to limits, allowed hours and bedtime (`time_limits.profiles`, and `profiles` for each user). A *profile* select or `pclink.set_profile` changes the profile, for one user or for all users. A profile that allows more needs the parent PIN.
- **Weekly summary:** a *time last week* sensor with the minutes of each day, the busiest day, and the top apps, games and websites. It also shows how often the time ended and the bonus minutes. A `weekly_summary` trigger comes with it.
- **Tamper warning** for each limited user (a sensor, a reason, a trigger, a *clear* button). It comes on when a user ended the agent, or the agent stopped or sent false reports. It also comes on when a user changed the clock or the time zone of the PC.
- **Service problem** sensor: the service reports when a step continues to fail, or when a part could not start (it tries again every minute). It also reports when it had to start from the last configuration that worked.
- **Shared bonus.** With a shared budget, **bonus minutes and bedtime extensions** from one PC count on the other PCs.
- **Store apps** (Calculator, Minecraft for Windows, Netflix) are found as themselves, so rules and limits work for them.
- **Warnings above games.** Time warnings show **above a full-screen game**, or with "do not disturb" on. Messages that arrive together no longer replace each other.
- **Integration changes:**
  - the integration **replays** events from the restart or the disconnection of Home Assistant (`replayed: true`);
  - the "PC Link (all PCs)" device can be the target of actions, and actions accept `target:`;
  - new hardware sensors and disks show without a reload;
  - the update entity shows the progress of the installation and the release notes;
  - switches, numbers and texts show a new value immediately;
  - a repair shows when a PC announces itself at a new address.
- **Time zone of a new configuration.** `init-config` sets the time zone of the PC in a new configuration (`time_limits.time_zone`).

### Security

- **Signed updates:** a copy of PC Link with a code signature installs only an update from the same publisher. The signature must be on its executables and its installer script. The signed catalog (`pclink.cat`) must list exactly the files of the download. The release workflow makes the catalog when a certificate is configured.
- **More signature settings.** `updates.trusted_signers` pins certificates, and `updates.require_signature` refuses unsigned updates. PC Link always refuses an update with a broken signature. The attributes of the **PC Link update** entity show why an update failed or why PC Link refused it.
- **`api.read_token`:** a token that can only read. With it, reads of the local API on the PC itself also need a token. Thus other users on the PC can no longer read the data.
- **Time zone.** With `time_limits.time_zone`, a change of the time zone of the PC no longer moves the day boundary.
- **The data folder** (`C:\ProgramData\PCLink`) contains the configuration with the token and the parent PIN, the database and the logs. It is now limited to administrators and SYSTEM, at the installation and at each start of the service. The agent writes its log to `%LOCALAPPDATA%\PCLink\logs`.
- **Screenshots.** A screenshot answer of the agent can no longer select the file name that the service uses.
- **Parent PIN:**
  - the service no longer writes the PIN to its log;
  - the lockout continues after a restart;
  - a higher weekly, weekday, weekend or app limit now needs the PIN;
  - the removal of a limit with a negative value, and focus mode with your own allowed list, now need the PIN;
  - a limit sent again no longer starts the grace period again;
  - you can add `parent_present` to `pin_required_for`.
- **Shared budgets** no longer accept all usage after an invalid message from a different PC.
- **The local API** refuses WebSocket connections from other websites. A client that stops to read can no longer stop the service.
- **Discovery.** Home Assistant no longer follows an mDNS announcement to a new address without a check that the same PC answers there.
- **Agent reports.** A false or invalid report of an agent can no longer stop the time count. The service refuses it and shows the tamper warning. The service limits the size, the rate and the number of different names in the reports of an agent.
- **Steps of the main loop.** One failed step of the main loop no longer stops the other steps or the storage of the usage.
- **Self-update:**
  - the signature check refuses the update when it cannot read the signatures;
  - the service records the installed publisher at its first start;
  - a download must be the announced version, and newer than the installed version;
  - an update that does not start goes back to the previous version.
- **Local API:**
  - `api.admin_token` separates configuration changes, your own commands and update installations from the normal control;
  - optional HTTPS (`api.tls_cert`, `api.tls_key`, `pclink make-cert`), with the fingerprint of the certificate pinned by the integration;
  - the service slows down wrong tokens;
  - the service uses the port exclusively, and the firewall rule is only for the program;
  - the service answers requests without a token only under the names of the PC (`api.allowed_hosts` adds names);
  - connection limits, and `GET /api/auth`.
- **Data folder checks.** The service and the installers refuse a data folder that is a link, or that they cannot limit to administrators.
- **Last configuration.** A `config.yaml` that no longer loads does not stop the limits after a restart. The service starts from the last configuration that worked, and reports it.
- **Focus mode.** A focus period that pauses the time limit needs the parent PIN (kind `focus`). A focus period is at most 24 hours.
- **Shared budgets** keep the usage on other PCs after a restart. An offline network or lower figures cannot reduce it.
- **Parent PIN storage.** The PIN is stored as a salted hash (`parent_pin_hash`, from `pclink pin-hash`; `parent_pin_sha256` still works). Repeated lockouts become longer. A PIN in a command gives the permission for that command only.
- **No exceptions by name.** Programs with the names `python.exe`, `pclink.exe`, `pclink-agent.exe` or `taskmgr.exe` are no longer free from rules and focus mode.
- **Identity check.** The integration checks that the PC that answers is the PC that you added. It ignores a different PC at that address and reports it as a repair. Its diagnostics download removes all free text.
- **Build.** The build installs dependencies with pinned hashes, and signs in a separate, protected job. The workflow actions are pinned to commits.
- **The agent and the service prove their identity to each other** with challenge and response on the token of each start. The token no longer goes over the connection.
- **What the agent refuses.** An agent obeys nothing (`run`, close, screenshot, lock) from a program that took the agent port while the service did not run. It ends when its service ends. The service takes the agent port before all slow parts start.
- **Admin actions.** `launch` with a command line needs the admin token when `api.admin_token` is set. In Home Assistant, `pclink.command`, `pclink.launch` and `pclink.reload_config` are actions for administrators only.
- **Pinned time zone.** Without `time_limits.time_zone`, the service keeps the time zone of its first run (`time_zone_pinned`). A change of the time zone of Windows no longer moves the day, the bedtime or the allowed hours.
- **Quarantine.** When the service first protects the data folder, it moves files, links and hard links of other accounts into `quarantine-<time>`. It does not take them over. The installer lists them before any part of PC Link uses the folder.
- **IPv6.** The local API also listens on `[::1]` (or `[::]`), so no other program can take that address. All local addresses of the PC count as one for the limit of wrong tokens and for the connection limits. The service keeps some connections for clients with a token. Other clients get 503.
- **Token protection in Home Assistant:**
  - the "PC moved" repair and **Reconfigure** send the stored token to a new address only while the pinned certificate stays;
  - an announcement can no longer change HTTPS or the fingerprint;
  - the forms show the fingerprint (or "HTTP, not encrypted");
  - the add form no longer shows the typed token again after an error.
- **Renewed certificates.** A renewed signing certificate must come from the same issuing CA. Otherwise, add it to `updates.trusted_signers`. The update download has a total time limit. The build no longer updates pip.
- **The setup page** keeps the token for each browser tab, and has a "Forget token" button.
- **Scripts.** `install-service.ps1` no longer makes a firewall rule for the port only. `defender-exclusion.ps1` only excludes a Python that only administrators can change.
- **LibreHardwareMonitor.** The service logs a warning for LibreHardwareMonitor older than 0.9.5, which loads the WinRing0 driver.
- **Data for Home Assistant.** Home Assistant gets the web address without query string and fragment, and window titles cut to 160 characters. The recorder does not keep the attributes that change fast.

### Changed

- **`api.allow_config_edit`** is off by default.
- **Fewer events.** With `action: lock`, the service logs and announces "time is up" once for each lockout, not every 30 seconds. "App closed" fires once for each window.
- **Next steps for a blocked app.** If a blocked app does not close, the next steps follow: the tab, then the program, then a lock of the session (`app_close_failed`).
- **Shutdown with other users.** The `shutdown` action of a limited user becomes a sign-out while a different user is signed in, also in a disconnected session.
- **Corrected values.** The service corrects `retention_days` below 8 and `tick_seconds` above 60, with a warning. It refuses two users whose names give the same Home Assistant ID.
- **Sensors.** The login blocked sensor shows on and off. The "total time today" sensors of the roll-up are totals that reset at midnight.
- **Bonus minutes and requests.** Bonus minutes and approved minutes also extend the weekly limit. While the allowed hours, the bedtime or a pause apply, the tray offers no time requests, and an approval gives an error to the parent. Open requests expire at midnight.
- **Bedtime extension.** "Bedtime +N" after the bedtime (also after midnight) extends from now. With a shared budget, it adds to the longest extension of all PCs.
- **Unknown status.** If the service cannot calculate the time status of a user, it applies the last known status. After three ticks, the user is out of time.
- **All seats.** Rules and focus mode apply to each seat of a user, not only to the main seat.
- **Yes and no as text.** Yes and no settings written as text mean what they say (`unlimited: "false"` was true). Each other value is a configuration error.
- **New checks:**
  - `activity.idle_seconds` and `away_seconds` are at least 10, and away is not below idle;
  - `history_days` is at most 60, and `storage.flush_seconds` is at most 300;
  - `logging.max_bytes` is at least 100000, and grace and break settings cannot be negative;
  - `24:00` can no longer start a period;
  - the service refuses rules whose Home Assistant entities get the same ID ("YouTube" and "YouTube weekly").
- **Limits from Home Assistant.** `pclink.set_limit` and `pclink.rule_limit` accept `minutes: unlimited`. An empty value goes back to the configured limit. Before, the texts said "unlimited".
- **Several PCs.** Actions to several PCs give the results of the PCs that accepted them, next to the errors of each PC. `target:` accepts floors and labels.
- **Connections from Home Assistant.** The entities stay unavailable after a new connection until new state arrives. The integration tries a PC that is throttled (429) or busy (503) again after its `Retry-After`. New connections have a random delay, and pause while Home Assistant asks for a new token.
- **mDNS.** The announcement follows address changes, leaves out virtual and VPN adapters, and no longer publishes the version.
- **Screenshots.** One screenshot at a time, at most 3840 pixels wide (also with `max_width: 0`).
- **Hardware sensors with the same name.** Their LibreHardwareMonitor identifier tells them apart. Their entity IDs change.
- **Web apps.** Website rules, block lists and the allowed lists of focus mode also apply to installed web apps. They also apply to `--app` windows of Chrome, Edge, Brave and Firefox. The agent reads the address from the page itself.
- **Unknown websites in focus mode.** During focus mode, the agent closes a browser window with an unknown website like a tab, after 5 seconds. This also applies when the browser is in `allow_apps`. `focus.allow_unknown_sites` allows such windows. The new activity attributes are `site_unknown` and `app_id`.
- **Grants while the user cannot use the PC.** A grant while the allowed hours, the bedtime or a pause stop the user no longer starts the grace period again. This applies to bonus minutes, earned minutes, a higher limit and a profile. The minutes count when this stops.
- **Wait requests.** When a PC asks Home Assistant to wait (too many wrong tokens), the commands and polls to that PC stop until the time ends. Actions fail immediately with "asked to wait N s". Action responses contain `retry_after` for each PC.

### Upgrade notes

- **PCs with MQTT:** run the installer (or `pclink.exe setup-api`). Add the PC with the PC Link integration, and delete the old MQTT device in Home Assistant. The entity IDs follow the same pattern, but the names, areas and long-term statistics of the MQTT entities do not move. You can delete the `mqtt:` section from `config.yaml`.
- **Put the parent PIN in quotes.** If YAML changes a PIN without quotes (for example, a leading zero), the configuration no longer loads.
- **If the setup page must still edit the configuration**, set `api.allow_config_edit: true`, or an `api.admin_token`.
- **If the start of focus mode must need the PIN**, add `focus` to your own `pin_required_for`. It is in the default list.
- **New IDs.** Users whose names have no ASCII form, and users with the same ID, get a new Home Assistant ID.
- **VERSION file.** The updater refuses releases without a `VERSION` file. Each release from the workflow of this version has one.
- **For signed builds**, move the certificate secrets into the GitHub environment `release-signing`.
- **Shared budget numbers.** With a shared budget, the *bonus today* and *bedtime extension* numbers show what this PC gave.
- **Pinned time zone.** A PC that moved to a different time zone keeps the pinned zone. Set `time_limits.time_zone` there.
- **Wake time.** A bedtime without `wake_time` now ends the night at 06:00 (with a warning), not at midnight. Set `wake_time` for a different hour.
- **Run `check-config` after the update.** Settings that were accepted before (see *Changed*) can now stop the configuration from loading.
- **Old agents.** The new service refuses the agents of the previous version and replaces them automatically.

### Fixed

- **ASTER multiseat: the service reported only the first seat.** ASTER lists each additional seat to the service as a *disconnected* session with the name "Multiseat". Thus these users got no agent and showed as disconnected, with unknown app, website, volume and display. The service did not count or limit their screen time.
- **The correction for ASTER.** The service now takes such a session as the active seat that it is. Its agent reports if it is locked. The agents also get the number of other seats in use, because Windows lists none in an ASTER seat. Thus the game controller of one seat no longer keeps a different seat "active".
- **Frozen sensors.** The PC sensors stayed at their first value for the integration.
- **Reconnects.** Agents of sessions with an unchanged status connected again every 95 seconds.
- **Hot reload.** A configuration error during a hot reload could make ticks fail. `check-config` now reports wrong value types.
- **Allowed hours after midnight** (`fri: "16:00-01:00"`) now continue into the morning of the next day.
- **Bedtime extension after midnight.** A bedtime extension after midnight applies to the current night.
- **Explorer restart.** Warnings show again after Explorer restarts. The agent makes the tray icon again.
- **Commands without result.** Commands that did nothing (a wrong PIN, a disabled power action, an unknown or empty user) now report an error, not success.
- **`daily_limit_minutes: off`** gave 0 minutes. Now it means no limit.
- **Website rules.** Rules written as `www.youtube.com`, `https://...` or a single host such as `docs.google.com` never matched. International domain names and IP addresses could not have limits.
- **Bedtime on the next day.** A night without a bedtime ended at midnight when the next day had one.
- **Focus schedule.** The end of focus mode during a scheduled period cancelled the other periods of the day.
- **Limits from Home Assistant.** A weekly limit of 0, or a limit of "no limit", from Home Assistant restored the configured value.
- **Hung agents.** The service never restarted a hung agent, and this switched off the app rules for that seat. Now the agent also restarts itself when its samples hang.
- **Gray tray icon.** The tray icon stayed gray after a new connection.
- **Web address.** The agent did not update the web address for a new page with the same title. It could also take the address from text that the user typed.
- **Clock changes.** A change of the clock of the PC could stop the publication, agent restarts and the reload of the configuration.
- **Half-applied configuration.** A configuration that the service could not apply stayed half-applied. Removed rules, apps and users kept their entities.
- **Slow parts.** "Install updates" could freeze the service for two minutes. "Top process" showed the idle process. Readings of telemetry, devices and the GPU delayed the main loop.
- **GPU and restart readings.** The GPU load failed on Windows in other languages than English. An integrated GPU was added to a graphics card. File renames alone gave "restart required".
- **Wake-on-LAN** used the wrong adapter when virtual network adapters were installed, and expected a /24 network.
- **Locks.** A UAC prompt counted as a locked session. Two lock requests one after the other disconnected the session.
- **Logon hours.** `logoff_only` wrote an event every few minutes. The logon hours of an account before a block were lost after the block.
- **Corrupt database.** A corrupt database stopped the service. Now the service moves it to a different name and replaces it.
- **Large screenshots.** Screenshots too large for the connection dropped the connection of the agent.
- **Firewall port.** The install scripts opened the firewall for the wrong port.
- **Home Assistant:**
  - an empty catalog could remove all entities;
  - the totals of the roll-up dropped after a restart while a PC was off;
  - the integration tried a failed send to a PC again without a pause;
  - `parent_present` had no PIN field.
- **Bedtime edge cases.** A bedtime without `wake_time` ended at midnight. "00:30" blocked the user for the full day, and "00:00" never applied.
- **Suspended agent.** A suspended agent during focus mode could stop the sign-out permanently.
- **Limits on again.** A switch of the limits back on signed out the user immediately, without a grace period.
- **Built-in apps.** Notepad, Paint, Terminal, Calculator, Photos and other built-in Windows apps counted as games, and full-screen media players as games too.
- **Rule errors.** A rule `message` that is not text, or an invalid rule duration, stopped all rules of that user.
- **Rules with hours only.** A rule with only allowed hours closed the program without a warning. Focus schedules after midnight stopped at midnight.
- **Breaks.** Break reminders never saw a real break.
- **Shared budget values.** A negative bonus on a different PC had no effect, and a very large number from one PC dropped the figures of the other PCs.
- **Idle time of 0.** `activity.idle_seconds: 0` made all time idle, and switched off the rules and focus mode.
- **Purge after a clock change.** A clock set far ahead made the daily purge delete real history. Old days stayed in memory.
- **Unreadable session.** One Windows session that the service could not read hid all other sessions.
- **Weekly summary.** The service did not try a failed weekly summary again. An empty week fired an event.
- **Requests after midnight.** A time request approved after midnight gave the time to the new day.
- **Clock change nights.** On the nights when the clocks change, warnings came one hour too early or too late. This is also correct now on a PC with an unknown time zone.
- **Update signatures in folders with special names.** The service could not read the signatures for files in a folder with non-ASCII characters in its name. It then refused each update for an installation there.
- **VPN adapters.** mDNS announced the address of an OpenVPN (TAP) adapter or a different VPN adapter with a general name. Home Assistant could take that address in place of the network address.
- **Junctions.** The list of files from other accounts left out junctions in the data folder.
- **Home Assistant 2024.3:** the removal of the second-to-last PC left the "all PCs" device. The integration could send the shared budget usage late.
- **Slow commands.** A slow or stuck command (the closure of a program, an invalid request) blocked the connection of the agent, or got no answer. A failed audio or presence reading lost the full report. The first report after a new connection waited 15 seconds.
- **Controller drift.** A drifting controller stick kept the seat active. A monitor switched on from Home Assistant made the seat look used.
- **Address bar.** The read of the browser address could stay on titles permanently, and searched the web content. This switched on the accessibility trees of browsers.
- **Slow sensors.** Hardware sensors and disk use delayed the start of the service and the main loop. The service now makes the GPU counter query again every 6 hours.
- **`time_limits.enabled`** did not apply after a reload of the configuration.
- **Home Assistant (more):**
  - a new add of a PC over HTTP kept its old HTTPS settings;
  - the "different PC answers" repair stayed after **Reconfigure**;
  - an unload could add entities to unloaded platforms;
  - the roll-up counted the minutes of a different day;
  - the integration tried a refused shared budget update again without a pause;
  - a message that the PC refused showed as set.

## [0.3.0] - 2026-09-28

The first public release.

### Install

- **Standalone version for Windows, without Python:** download `PCLink-0.3.0-windows-x64.zip` below, right-click it, select **Properties**, tick **Unblock**, extract it and run **install.cmd**. The first run makes the configuration and opens it in Notepad. After you save it, run **install.cmd** again. Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** add this repository to HACS as a custom *Integration* repository and install **PC Link**. Or copy `custom_components/pclink` into your Home Assistant configuration. Then add the PC under **Settings → Devices & services**. See the [Home Assistant guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/HOMEASSISTANT.md). Home Assistant 2024.3 or later is necessary.

### Screen-time control

- Daily, weekday, weekend and weekly limits for each user, allowed hours, a separate bedtime, and rollover of unused minutes.
- Warnings in the tray, a grace countdown, then a sign-out, a lock or a shutdown.
- A sign-in block while a user is out of time, with the logon hours or a disabled account.
- Limits and block lists for apps, websites and categories, focus mode, and earned bonus minutes.
- An optional parent PIN for each change that makes a limit less strict.
- Separate time count and limits for each seat of an ASTER multiseat PC.

### Monitoring

- CPU, memory, disk, network, GPU and battery data; temperatures, fans and power through LibreHardwareMonitor.
- The time at games and websites, the current app and website, the top apps and websites, and a 7-day history.
- Presence without a camera, media information, USB devices, printers and the status of Windows Update.

### Control from Home Assistant

- Shutdown, restart, sleep, hibernate, lock, sign-out, messages, volume, start or close apps, Wake-on-LAN and your own commands.
- An integration with setup in the user interface, automatic discovery, device triggers and actions. MQTT discovery as a second way.
- The time limits continue when Home Assistant or the network is down. All data comes back when the connection comes back.

### Security

- The service restarts automatically, and only administrators can stop or change it. Limited users must have standard accounts.
- The standalone version has no signature. If your antivirus program reports it, see the [antivirus guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/ANTIVIRUS.md).
