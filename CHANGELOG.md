# Changelog

All notable changes to this project are listed here. Versions follow
[semantic versioning](https://semver.org/). The release workflow publishes the
section of the version being tagged as the release notes.

## [Unreleased]

## [0.9.2] - 2026-12-14

From the user simulator's run of 0.9.1 on the laptop (a console seat and a Hydra Multi-Seat seat),
and a review of the service and the integration.

### Install

- **Standalone Windows version:** update from the *PC Mole update* entity in
  Home Assistant - or download `pcmole-0.9.2-windows-x64.zip` below, right-click it,
  choose **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** nothing in the integration changed but its version number; updating it is
  optional. The PC and the integration can be updated in either order.

### Fixed

- **No "login unblocked" at every start.** Every start of the service wrote `login_unblock` to the
  event log for every limited user, and Home Assistant got a *login unblocked* event (and its
  device trigger fired), also when the account had been open all along: 55 of the laptop's 70
  such lines were starts. The first block or unblock after a start now reads the account first;
  one that already is as wanted is no change - neither a line in the log nor an event.
- **Uninstalling unblocks every account PC Mole blocked.** `pcmole remove` reopened only the users
  of `time_limits`: not those workplace mode sets aside (which `unblock-all` did), and neither an
  account `manage_unknown_users` had blocked nor one taken out of `config.yaml` while blocked -
  such an account stayed locked out without PC Mole. `remove` and `unblock-all` now reopen the
  same accounts: those of `config.yaml` and every one the event log says was blocked and not
  unblocked since (read without changing the database), with the logon hours it had before
  given back. An account that could not be unblocked is named, no longer passed over in silence.
- **Logon hours an administrator once set do not come back by mistake.** When an account that
  was open at all hours was blocked, what was remembered from an earlier block (whose restore
  had failed, or from before a reinstall) stayed, and the next unblock put those old hours back.

- **The last install shown is the one that just finished.** After an update the *PC Mole update*
  entity's `last_install` still named the update before, until the next restart: the installer
  writes its result only once the new version runs, and that version had read the file at its
  start. The service now reads the file again whenever it changed (on its next round, about a
  minute after the start).
- **Focus mode says "this page" of a page.** A browser tab it closed was told and recorded as
  "Focus mode is on - this app is not allowed right now." It now says "this page is not allowed
  right now" (also in Hungarian, German, French and Spanish; a `focus.message` of your own is
  still said of both). A page closed before PC Mole read its address - one still loading, or a
  new tab - is recorded under the browser's name, as before: the window title is not taken.
- **The user simulator (`tools/usersim`, 1.2.3):** `focus` and `blocked_site` accept a tab
  recorded under the browser's name, closed after the page opened, as the reason in the state:
  `focus` warned when PC Mole closed a page before it had read its address.

## [0.9.1] - 2026-12-14

From the first full run of the user simulator on the laptop (both modes, a console seat and a
Hydra Multi-Seat seat).

### Install

- **Standalone Windows version:** update from the *PC Mole update* entity in
  Home Assistant - or download `pcmole-0.9.1-windows-x64.zip` below, right-click it,
  choose **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** nothing in the integration changed but its version number; updating it is
  optional. The PC and the integration can be updated in either order.

### Fixed

- **A locked Hydra seat is no longer signed out.** On a Hydra seat the agent read its desktop as
  unlocked while the seat showed its lock screen, so the service took the lock for one that failed
  and logged the locked seat off (`multiseat.lock_fallback`) half a minute later - the seat then
  stayed dark until the PC was restarted. The agent now also counts Windows' announcement of a
  lock to its session (`WM_WTSSESSION_CHANGE`); it can only add a lock, so an ordinary session
  is judged as before.
- **The data folder takes back access given to an account by name.** Windows Explorer gives an
  administrator under UAC who opens `C:\ProgramData\PC Mole` and clicks *Continue* access to it by
  name, everything inside inherits it, and `/grant:r` left that entry: the account read
  `config.yaml` (the API token) without elevation. Every start of the service now removes any
  account but Administrators and LocalSystem from the folder's own permissions, and logs it.
- **The user simulator (`tools/usersim`, 1.2.2):**
  - `blocked_app` can be started again: its `name=` (the program) was taken for the name of the
    scenario, so `call scenario blocked_app name=x.exe` asked for a scenario called `x.exe`. A
    scenario is now named by `scenario` in `POST /scenario` (`name` still works without it), and
    the client sends both unless the scenario has a `name` of its own.
  - `blocked_app` is a `skip`, not a failure, when its program never came to the front (after a
    restart the laptop's on-screen display kept it): PC Mole closes what is in use.
  - `blocked_site hold_shift=true` is a `skip` when only the tab went and the window stayed: the
    browser did not see the Shift held either (with Shift, Ctrl+W closes the window), which is what
    a Hydra seat does with the simulator's input. It was a failure of PC Mole's.
  - The README asked workplace mode's idle check for five idle minutes out of five without input;
    the first two (`activity.idle_seconds`) are not idle yet, and count as other time.

## [0.9.0] - 2026-12-13

Sign-in hours: a start and an end per child, outside which signing in is blocked and at whose end
the child is warned and signed out - in place of a scheduled task that signs everybody out at a
fixed time. A sign-out is no longer taken for tampering, and the user simulator tests the sign-in
hours on a real PC.

### Install

- **Standalone Windows version:** update from the *PC Mole update* entity in
  Home Assistant - or download `pcmole-0.9.0-windows-x64.zip` below, right-click it,
  choose **Properties**, tick **Unblock**, extract it and run **install.cmd**. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** update the integration and restart Home Assistant: the *sign-in from* and
  *sign-out at* entities (the new `time` platform) and the `pcmole.set_sign_in_hours` action are
  in the integration. The PC and the integration can be updated in either order.
- **Sign-in hours** are set per child in `config.yaml` (`sign_in_hours: 07:00-20:00`, see
  [Sign-in hours](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/HOMEASSISTANT.md#sign-in-hours));
  a scheduled task that signs everybody out can then go, unless it is meant for the parents'
  accounts too: PC Mole never signs out an unlimited account.

### Added

- **Sign-in hours.** `sign_in_hours: 07:00-20:00` in a limited user's block (per day like
  `allowed_hours`, and in profiles): signing in is blocked outside them, and at their end the user
  is warned and **signed out** - also when the user's `action` only locks, and also when the day's
  limit locked the user earlier. It replaces a scheduled task that signs everybody out at a fixed
  time, with warnings first, a login block until the next start, and nothing for unlimited
  accounts. The child sees them as allowed hours (tray, warnings, *My time*).
- **Sign-in hours from Home Assistant.** Two `time` entities per limited user, **sign-in from** and
  **sign-out at** (today's start and end): setting one makes the two the sign-in hours of every
  day, in place of `config.yaml`'s, until `pcmole.clear_overrides`. The action
  `pcmole.set_sign_in_hours` (`start`, `end`; neither: `config.yaml`'s) and the JSON command
  `set_sign_in_hours` (`hours`, written as in `config.yaml`) do the same. Wider hours need the
  parent PIN. The integration now sets up the `time` platform.
- **The user simulator tests the sign-in hours** (`tools/usersim`, 1.2.0). The scenario
  `sign_in_hours` closes signing in today a few minutes ahead for a few minutes (only narrower
  hours: no PIN) and expects a warning, then a sign-out - not a lock, whatever the user's
  `action`. The sign-out ends the simulator: as Windows ends the session it records how and puts
  the hours back; what fails then is done at its next start with a token (or
  `sign_in_hours_finish pin=`), with what PC Mole's event log says (`sign_in_hours_result`).
  Signing in is open again after the closed minutes in any case.

### Tests

- `tests/test_sign_in_hours.py` and `tests_ha/test_sign_in_hours.py`: the sign-in hours, from
  `config.yaml` to the sign-out, the entities, the commands and the action. The scenario
  `sign_in_hours` runs against the service on a simulated PC (`tests/test_usersim_scenarios.py`).

### Fixed

- **A sign-out is no tampering.** When Windows ended a session - a sign-out a scheduled task
  started, or a shutdown - its agent went with it, the service took that for an agent that was
  killed, flagged tampering ("the agent in session 1 exited 3 times in 10 minutes") and kept
  starting new agents into the session while it was signing out (found with Hydra Multi-Seat,
  where both seats then stayed on "Signing out" for minutes). The agent now tells the service that
  its session ends; the service neither
  counts that end nor starts a new agent there while the session goes (five minutes at most; a
  cancelled sign-out is said too, and a new logon under the same session number gets its agent at
  once). `agent.required` is not affected.
- **The event log says who drove the user simulator.** A request the relay passed on to a
  simulator was logged as `usersim` without `origin`; it now names the token and the address, like
  a command.
- **The user simulator (`tools/usersim`, 1.1.3), after its first runs on a real PC with 0.8.0 and
  Hydra Multi-Seat:**
  - `focus` allows the simulator itself in the focus period it starts: focus mode closed the
    simulator's own window when it came to the front between the steps, and the run was lost.
    Where a parent PIN is set, that needs `pin=`; without it, focus mode starts as before and a
    note says so.
  - `multiseat` tells the first seat by the station "Console": Hydra answers the console's session
    per seat, so a further seat was called the first. When the program it starts does not come
    to the front, the check is a `skip` that says what kept it, and "the same user at two seats"
    is said only when it is so.
  - A program that cannot be brought to the front says what kept it (`why_not_focused`), not only
    when that window runs as administrator.
  - Ids go on across runs, as the timeline does: `measure` took the close of an earlier run's
    program for its own.
  - `blocked_site hold_shift=true` holds Shift from before the page opens (in Firefox, whose
    Troubleshoot Mode Shift would open, once its window is there): PC Mole had closed the tab
    before Shift went down, and the scenario passed without testing Shift. It now checks that
    Shift was down before PC Mole acted (`skip` otherwise) and that PC Mole closed the browser or
    locked the seat instead of sending Ctrl+W. The page is the one the window showed first, not
    the one it shows after the close; a lock ends the wait too.
  - `classify` judges a program only while PC Mole still sees it in front (`skip` when a window
    nobody asked for took the front), and records a check for a website and for a browser that
    is not installed.
  - `delta_push` is a `skip`, not a failure, when its program never came to the front.
  - `presence` skips "passive while sound plays" on a muted seat.
  - `activity` no longer makes a second input in the same moment as its first, which Windows
    did not tell apart: every scenario began with "Windows refused the input".
  - A Ctrl+W that PC Mole sends again, after one that did not close the tab, is no longer taken
    for somebody using the PC.
  - A request it refuses (no token) has its body read first: on Windows the client got a reset
    connection instead of the 401 now and then (and a test failed one run in five).

## [0.8.0] - 2026-12-12

From the fourth full review: every defect it found is fixed, and most of what it suggested is
done (`docs/REVIEW-2026-12-ISSUES.md`, `docs/REVIEW-2026-12-SUGGESTIONS.md`). Python 3.11 is now the
oldest supported version.

### Install

- **Standalone Windows version:** update from the *PC Mole update* entity in
  Home Assistant - or, on a PC that still runs PC Link, from its *PC Link
  update* entity (`PCLink-0.8.0-windows-x64.zip` below is the package under
  the name PC Link's updater looks for) - or download
  `pcmole-0.8.0-windows-x64.zip` below, right-click it, choose **Properties**,
  tick **Unblock**, extract it and run **install.cmd**. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** update the integration through HACS and restart Home
  Assistant: the repairs, the *Configuration warnings* sensor, a pause with an
  end and the lighter connection are in the integration. The PC and the
  integration can be updated in either order.
- **Before you update**, read the
  [upgrade notes](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/HOMEASSISTANT.md#upgrade-notes):
  an API token shorter than 12 characters keeps working but is reported until
  it is replaced, and limited users get a "My time" page in the tray.

### Added

- **A pause that ends by itself.** `pcmole.block` takes `minutes` or `until` (a time): "off until
  dinner is over" comes back without anybody remembering to end it. The *access paused* switch
  shows when. Making a pause in force end sooner needs the parent PIN, like ending it.
- **Profiles by date.** `profile_schedule` names the days a profile is in force by itself - dates,
  ranges of dates (without a year: every year), days of the week. A profile chosen by hand stays
  until the calendar changes.
- **"My time".** A limited user opens a page from the tray with what is left today and this week,
  the day's open hours, bedtime, the rules with their limits, the last seven days - and asks for
  more time there. On `127.0.0.1` only, behind a link made for the user's own session
  (`time_limits.my_time`).
- **Why something was closed.** The last five closing decisions per user ("16:42 youtube.com: Your
  daily time for YouTube (30 min) is used up.") are in the tray menu, on "My time" and in the
  attributes of the *activity* sensor.
- **Codes for more time without Home Assistant.** One secret per amount in any authenticator app
  (`time_limits.offline_codes`; `pcmole.exe offline-code` makes one); the six digits are typed into
  "My time" and checked offline. Each code works once.
- **Languages.** Everything the person at the PC is shown - warnings, the tray, "My time" - in
  English, Hungarian, German, French or Spanish (`language:`), and single texts in a family's own
  words (`messages:`).
- **`agent.required: lock | logoff`.** The seat of a limited user with rules, blocked items or
  focus mode whose agent has not reported for two minutes is locked or logged off: without an
  agent nothing closes a blocked program, and a user can end it - or keep it from connecting.
- **Configuration warnings where the mistake is looked for.** What `config.yaml` is warned about
  - a misspelt setting, a limit written as `off` - is a sensor in Home Assistant (*Configuration
  warnings*) and part of `check-config`, which fails on warnings with `--strict`.
- **Repairs in Home Assistant** for what needs a person, each with what to do: the service is not
  working properly (with the reason), a monitored account is an administrator, tampering is
  suspected.
- **The day as a schedule** (`GET /api/users/<user>/schedule`: open, bedtime, outside the hours,
  when the time left runs out, when the day opens again) and **an export**
  (`GET /api/users/<user>/export`, JSON or CSV; a *Download* button on "My activity").
- **`pcmole.exe diagnostics`**: one zip for a problem report - the configuration without its
  secrets, the last logs, what `check-config` and `selftest` say, the health figures.
- **A JSON Schema for `config.yaml`** (`config.schema.json`, `pcmole.exe schema`): with the first
  line of the example configuration an editor completes setting names and underlines a misspelt
  one.
- **Who asked.** Events made by a command through the API record which token it came with and
  from which address (`origin` in `GET /api/events`).
- Device triggers for `pcmole_update_available`, `blocklist_changed` and `rules_changed`: every
  event the PC announces has one now.
- **The user simulator tests what is new** (`tools/usersim`, 1.1.0). Scenarios for a multiseat
  seat (`multiseat`: what Windows says about the sessions next to what PC Mole makes of them -
  for ASTER and Hydra Multi-Seat), a pause that ends by itself (`pause`), the "My time" page with
  a code from a secret (`my_time`), the day's schedule and the export (`reports`), focus mode
  (`focus`), `agent.required` (`agent_required`), the bounds of minutes (`bounds`), pushes with
  changes only (`delta_push`) - and a long run of up to twelve hours that watches the service's
  health, its counting and its agent (`soak`). `smoke`, `blocked_app`, `blocked_site` and
  `security` look at what 0.8.0 added. The scenarios themselves are run by the test suite against
  the service on a simulated PC.
- `{"action": "my_page_link", "user": ...}` makes a link to a user's "My time" / "My activity"
  page for a token that may send commands (for tests that drive the page), and the service info
  says what `agent.required` is set to.

### Reliability

- **The database is backed up every day** (`storage.backups`, three copies) and the newest sound
  copy takes the place of a database that is found corrupt - with it what was set from Home
  Assistant and lives nowhere else: rules, the block list, limit overrides, the bonus.
- **A database that cannot be opened no longer keeps the service from starting.** The limits of
  `config.yaml` are enforced from memory, the service is "degraded" and says why, and the file is
  tried again every minute; what was counted meanwhile is added to it.
- **A watchdog for the main loop.** A round that has not finished after five minutes (a call into
  Windows that never returns) ends the process, with every thread's position in the log; Windows
  starts the service again (`time_limits.watchdog_seconds`).
- **Account changes no longer hold the loop up.** Blocking a login (`net.exe`, up to 20 seconds)
  runs on a thread of its own; the limits of everybody else and the API go on meanwhile.
- **A `config.yaml` that stops loading while the service runs is reported** like one that does
  not load at the start: *Service problem*, the `config_invalid` event, a repair - until a file
  that loads is there. The settings from before stay in force.
- **An update never keeps the service from starting over a setting the new version refuses.**
  What earlier versions accepted and this one does not - a short API token, a port that is none,
  a command without a command line - is refused when the file is checked or edited, but at the
  start of the service it is let through and reported (*Service problem*, with the settings
  named): after an update the "last good" copy is the same file, and a service that does not
  start enforces nothing.

### Changed

- **In focus mode a new tab costs the tab, not the browser.** A browser window without a website
  (a new tab, the settings) was closed as a program, with every allowed page in it. The same for a
  rule on a site category.
- **A website known only from a window title is not an allowed site** in focus mode (with
  `url_method: uia`): the address bar could not be read, and a page can call itself anything.
  `focus.allow_unknown_sites` keeps such pages.
- **A token that can be tried from the network must be at least 12 characters long**; a shorter
  `api.token`, `read_token` or `admin_token` on a non-loopback `api.host` is a configuration
  error. (`setup-api` and `api-token` make 32.) A PC that was running with a shorter one keeps
  running after the update and reports it - see *Reliability*.
- **Minutes that come through the API are bounded where they are stored**: a bonus to a day
  either way, a daily limit and a bedtime extension to a day, a weekly limit to a week.
- **A grant that is not enough no longer restarts the minute of grace**: a user who is still out
  of time after it is logged off when the countdown that was running ends.
- **The tray says why nothing is left**: "This week's time is used up", "Today's time is used
  up", "25 min left this week" - not "0 min left today".
- **Less traffic to Home Assistant.** The integration asks for changes only
  (`/api/ws?delta=1`): a part of the state is sent when it changed, the whole state once a minute.
  A flush of the database writes the rows that changed, not every program and website of the day.
- **`PUT /api/config` no longer changes the file and answers with an error**: what could fail when
  applying a configuration is checked before the file is replaced.
- The service's start is faster on a data folder with many files: an entry that is already
  secured gets no `icacls` processes. The site categories are sorted once, not for every window.
  Between two rounds of the main loop there is always a short pause, whatever woke it.
- `core.py` is split: the main loop stays, the rest of the orchestrator is in `commands.py`,
  `payloads.py`, `agentlink.py`, `closing.py`, `reloading.py` and `mytime.py`. The names of the
  state exist once (`statekeys.py`) for the entity catalog and for what builds the state.

### Fixed

- **A sensor pattern that is no regular expression no longer stops the
  service from starting.** `hardware_sensors.include` / `exclude` were not
  checked: `exclude: ['*fan']` loaded, was kept as the last good configuration,
  and the service then failed while starting - again after every restart. The
  patterns are now checked with the rest of the configuration, and a pattern
  that cannot be used is left out instead of ending the start.
- **A misspelt setting is named in the log.** `daily_limit_minuts: 60` in a
  user's block was no limit at all, without a word; the same in a rule, in
  `time_limits.default_policy` and at the top level (`tim_limits:`). Each is
  now a warning that says what was probably meant. The file still loads.
- **`pcmole.exe pin-hash remove` hashes the PIN.** A service command anywhere
  on the line was taken for one, so a PIN (or a file name given to `--config`)
  that reads `remove`, `stop`, `start` ... was run as that command.
- **`pcmole.notify` with level `error` is as urgent as it says.** The PC knows
  `info`, `warning` and `critical`; `error` was shown like `info`, without a
  message box over a full-screen game and without the service's own message
  when the agent did not answer. It is now read as `critical`.
- **The setup page** no longer ends every save with "Restart the service for:"
  and nothing after it.
- **`users: kevin`** (text instead of a list) is an error that says how users
  are written; it used to become the users `k`, `e`, `v`, `i` and `n`.
- **The mode can be switched** from Home Assistant in a `config.yaml` that
  starts with a byte order mark ("UTF-8 with BOM").
- **A `config.yaml` whose time stamp is ahead of the clock** is reloaded at
  once, not when the clock has caught up with it.
- **`hardware_sensors.interval_seconds: 0`** no longer makes the sensor thread
  read without a pause, nor `agent.relaunch_backoff_seconds: 0` start an agent
  that cannot start on every tick: both are at least one second (a warning says
  so).
- **The tray icon** answers every window message with a number: each tooltip
  update, balloon and close made pywin32 report an error ("WNDPROC return value
  cannot be converted to LRESULT"), unseen under the windowless agent. A second
  icon made in the same process gets its own handlers.
- **`unblock-all`** says what is wrong with a configuration it cannot read
  instead of a traceback.
- A program recorded without its `app:` / `game:` prefix no longer takes a
  user's whole state out of the pushes; *time used this week* of a user without
  a limit no longer names attributes that do not exist; the state "pills" of
  the setup page are escaped like everything else on it.
- A seat that only its agent reports as locked shows the status "locked" (it was "away").
- Validation of `config.yaml`: a fraction in a whole-number setting is said (`api.port: 47392.9`),
  `power.wol_port` must be a port, negative intervals are refused, `display_name` is text,
  a command needs a command line, `warn_at_minutes: "5,1"` is read as it was meant, and
  `hardware_sensors.max_sensors: -1` means no limit instead of dropping the last sensor.
- The installer says when the active network is *Public*: its firewall rule is for private
  networks, and nothing else explained why Home Assistant could not reach the PC.
- The store reckons "today" by the service's clock (`time_limits.time_zone`), not the PC's local
  date; `setup_logging` closes the log handlers it replaces.

### Development

- The workflow runs the service tests on Windows too (Python 3.12, what the standalone build
  ships), on Linux with Python 3.11, 3.13 and 3.14, with a coverage report as an artifact, and a
  `lint` job with `ruff` and `mypy` (settings in `pyproject.toml`).
- Tests hold the example configuration against the settings that exist (both ways), the schema
  against the reader, every translation against the English texts, and the documentation's Python
  versions against the workflow.

### Tests

- `tests/test_review4_*.py`: 211 tests - the database on its own, the two web pages run under
  Node.js with hostile values, the tray icon for real on Windows, whole days from login to the
  next morning, and the agreement of the entity catalog, the published state, the commands and the
  documentation.
- `tests/test_review5_*.py` and `tests_ha/test_review5.py`: the tests of everything above.

## [0.7.1] - 2026-12-12

### Install

- **Standalone Windows version:** update from the *PC Mole update* entity in
  Home Assistant - or, on a PC that still runs PC Link, from its *PC Link
  update* entity (`PCLink-0.7.1-windows-x64.zip` below is the package under
  the name PC Link's updater looks for) - or download
  `pcmole-0.7.1-windows-x64.zip` below, right-click it, choose **Properties**,
  tick **Unblock**, extract it and run **install.cmd**. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change; updating it is optional.
  Coming from PC Link: see the notes of 0.7.0.

### Fixed

- **Taking PC Link over, every user's agent folder is taken along.**
  `%LOCALAPPDATA%\PCLink` (the agent's log, the notice it has shown) stayed
  where it was, because the new agents had made `%LOCALAPPDATA%\PC Mole`
  before the installer looked. The folders are now renamed while no agent
  runs, and renamed back when the installer goes back to PC Link. A PC that
  was taken over by 0.7.0 keeps the old folder; it can be deleted.

## [0.7.0] - 2026-12-12

**PC Link is now called PC Mole.** It does what it did; what changed is the
name, everywhere. The sections below this one are of the versions that were
published as PC Link and name things as they were called then.

### Install

- **A PC that runs PC Link** updates itself as before: from its *PC Link
  update* entity in Home Assistant, or by itself with `updates.auto_install`.
  This release carries a second download for that,
  `PCLink-0.7.0-windows-x64.zip`: the same package under the name PC Link's
  updater looks for. By hand: download `pcmole-0.7.0-windows-x64.zip` below,
  right-click it, choose **Properties**, tick **Unblock**, extract it and run
  **install.cmd**. Either way the installer takes PC Link over: see
  *Changed*. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration is a new one, `pcmole`; Home Assistant
  cannot rename an integration that is set up. Update the PCs first, then
  remove the PC Link entries and the `custom_components/pclink` folder, install
  PC Mole (`custom_components/pcmole`), restart and add the PCs again, with the
  tokens they have. The entities come back under the names they had, except
  the few with the product's name in them (`..._pc_link_update` is now
  `..._pc_mole_update`, `sensor.pc_link_all_pcs_...` is
  `sensor.pc_mole_all_pcs_...`). Automations that call `pclink.*` actions or
  wait for `pclink_event` need the new names.
  [Home Assistant guide](https://github.com/cslehel/home-assistant-pc-mole/blob/main/docs/HOMEASSISTANT.md).
- **A Python install** is not taken over: remove the service with the old
  version (`python -m pclink remove`), move `%ProgramData%\PCLink` to
  `%ProgramData%\PC Mole`, rename `pclink.db` in it to `pcmole.db`, correct the
  paths in `config.yaml`, and install the service again
  (`python -m pcmole install`).

### Changed

- **The name.** On the PC: the service is `pcmole` (shown as *Home Assistant
  PC Mole*), the program is `C:\Program Files\PC Mole\pcmole.exe` with
  `pcmole-agent.exe`, and settings, statistics and logs are in
  `C:\ProgramData\PC Mole` (`pcmole.db`, `logs\pcmole.log`); every user's
  agent log is in `%LOCALAPPDATA%\PC Mole`. The firewall rule is *PC Mole
  API*. The Python package and its command are `pcmole`, the environment
  variable for another configuration file is `PCMOLE_CONFIG`.
- **In Home Assistant:** the integration's domain, its actions and its event
  are `pcmole`, `pcmole.*` and `pcmole_event`. The PC announces itself as
  `_pcmole._tcp`. The entities of the program's own update and mode have the
  keys `pcmole_update`, `pcmole_update_check`, `pcmole_update_install` and
  `pcmole_mode`, and every entity's unique id begins with `pcmole_`.
- **Releases** are `pcmole-<version>-windows-x64.zip`, with a `pcmole` folder
  in it, from the repository `cslehel/home-assistant-pc-mole` (GitHub passes
  requests for the old address on).
- **The installer takes PC Link over.** With PC Link installed and PC Mole
  not, it stops the PC Link service, copies its data folder to
  `C:\ProgramData\PC Mole` (the database and the log under their new names,
  and the paths in `config.yaml` that pointed into the old folder corrected),
  installs and starts the `pcmole` service, and only then removes the PC Link
  service, its program folder, its firewall rule and its data folder. Windows
  Defender exclusions made for PC Link are made for PC Mole. The API's token
  and certificate stay the same, so Home Assistant reaches the PC as before.
  When the new service does not start, everything of PC Mole is removed again
  and PC Link is started as it was.
- **The integration does not set up a PC that still runs PC Link:** it says
  that the service is too old, instead of making every entity a second time
  under its new id.

### Fixed

- The user state's `administrator` (0.6.7) is `null` for an account PC Mole
  does not check, such as a parent, instead of `false`, which read as "not an
  administrator".

## [0.6.7] - 2026-12-04

### Install

- **Standalone Windows version:** update from the *PC Link update* entity in
  Home Assistant, or download `PCLink-0.6.7-windows-x64.zip` below,
  right-click it, choose **Properties**, tick **Unblock**, extract it and run
  **install.cmd**. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change; updating it is optional.
  The new sensor comes from the PC.

### Added

- **A warning when a child's account is an administrator.** Such an account
  can stop PC Link with one "Yes" in a UAC prompt, whatever PC Link does. The
  PC's new **Monitored account is an administrator** problem sensor turns on
  and names the accounts in its `accounts` attribute; each user's state says
  `administrator`, and the event log records `admin_account`. The accounts PC
  Link manages are checked (in workplace mode: the ones it records) every 10
  minutes and after a configuration reload. Make them standard accounts.

### Fixed

- **A blocked site or program could stay up to 5 seconds longer than needed.**
  The service looked at what the agent reported only on its next round; now a
  report with another program or website in front is looked at once.
- **A hidden window could become the child's program.** Some vendor tools (a
  laptop's on-screen display) take the front with a window nobody sees and keep
  it until the next click; it showed as the current app and top app of the day.
  The window last in front that can be seen is reported instead.
- **The block message said "It will be closed"** while the tab was already
  closing: the message and the close arrive together. It now says "It is being
  closed."

### Changed

- **User simulator** 1.0.1 (`tools/usersim`, for testing): the smoke check
  reads PC Link's health with the token where every read needs one (workplace
  mode); no new message within PC Link's 30 seconds between repeats of the same
  message is reported as such, not as a warning.

## [0.6.6] - 2026-12-04

### Install

- **Standalone Windows version:** update from the *PC Link update* entity in
  Home Assistant, or download `PCLink-0.6.6-windows-x64.zip` below,
  right-click it, choose **Properties**, tick **Unblock**, extract it and run
  **install.cmd**. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change; updating it is optional.
  The new *PC Link mode* select comes from the PC: enable it under the PC's
  entities to use it.

### Added

- **Switch between parental and workplace mode from Home Assistant**: the PC's
  new *PC Link mode* select, and the API command
  `{"action": "set_mode", "mode": "workplace"}`. The select is disabled until
  you enable it, and choosing a mode needs the admin token (`api.admin_token`;
  without one, `api.token`), because workplace mode switches all parental
  control off. The PC changes only the `mode:` line of its `config.yaml`, so
  the file always says which mode is in force, and applies it as after an edit
  by hand. See
  [Switching modes](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/WORKPLACE.md#switching-modes).

### Fixed

- **A blocked site's tab was closed, then the whole browser was ended and the
  seat locked**, all within a fraction of a second (found with the user
  simulator on a real PC). Each answer of PC Link's agent wakes the service at
  once, and those extra rounds asked the agent to close the window again on its
  report from before the close. The window was already gone, so the agent
  answered "nothing closed", which counted as a failure: tab, then browser,
  then lock. A close is now asked again only after the agent has had time to
  report the window gone. A window that really stays is still escalated as
  before.

### Changed

- **User simulator** (`tools/usersim`, for testing): input that Windows drops
  (a window in front that runs as administrator) is reported as such, with the
  reason, instead of as sent; PC Link's own Ctrl+W no longer reads as somebody
  using the PC; and a scenario waits a few seconds for PC Link's message after
  a close.

## [0.6.5] - 2026-12-04

### Install

- **Home Assistant:** update PC Link (HACS custom repository, or replace
  `custom_components/pclink`), then restart Home Assistant. On Home Assistant
  2026 this repairs a *PC Link (all PCs)* entry that 0.6.4 could not set up.
- **Standalone Windows version:** nothing changed on the PC; updating it is
  optional (`PCLink-0.6.5-windows-x64.zip` below). Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).

### Fixed

- **The "PC Link (all PCs)" entry failed to set up on Home Assistant 2026**
  ("Error setting up entry"), and the all-PCs entities stayed unavailable. In
  Home Assistant 2026 a device belongs to a single config entry, so the older
  versions' all-PCs device had become one device per PC; moving the second one
  into the new entry collided with the first. Now one device stays (the one
  with the entities, keeping an area set on any of them), the others are
  removed, and the entities move to it with their entity ids. A failure there
  no longer stops the entry from setting up.

## [0.6.4] - 2026-12-04

### Install

- **Home Assistant:** update PC Link in HACS (or the Marketplace), then
  restart Home Assistant. The *PC Link (all PCs)* entry appears by itself and
  takes over the all-PCs device and its entities.
- **Standalone Windows version:** nothing changed on the PC; updating it (the
  *PC Link update* entity, or `PCLink-0.6.4-windows-x64.zip` below with
  **install.cmd**) is optional. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).

### Changed

- **The "PC Link (all PCs)" device has an entry of its own** on the
  integration's page, listed once (Home Assistant sorts the entries by title),
  and every PC's entry holds that PC's device only. Until now it belonged to the
  entry of one of the PCs - whichever was set up first, so after a few
  restarts it was listed under every PC, and each PC had two devices to
  expand. Its entities move to the new entry by themselves and keep their
  entity ids and history. The entry is made when a second PC is set up and
  goes when fewer than two are left; disable it to do without the all-PCs
  entities.

## [0.6.3] - 2026-12-04

### Install

- **Standalone Windows version:** download `PCLink-0.6.3-windows-x64.zip`
  below, right-click it, choose **Properties**, tick **Unblock**, extract it
  and run **install.cmd**, or update from the *PC Link update* entity in Home
  Assistant. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change; updating it is optional.

### Fixed

- **An update download that the server ends early is resumed too.** A
  connection closed cleanly before the end of the file ended the update with
  "does not match the checksum" in 0.6.1 and 0.6.2; it is now noticed (fewer
  bytes than GitHub announced) and tried again from where it stopped, like a
  stalled one.

## [0.6.2] - 2026-12-04

### Install

- **Standalone Windows version:** download `PCLink-0.6.2-windows-x64.zip`
  below, right-click it, choose **Properties**, tick **Unblock**, extract it
  and run **install.cmd**, or update from the *PC Link update* entity in Home
  Assistant. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change; updating it is optional.

### Changed

- Nothing in the program. This release is the first update a PC with 0.6.1
  downloads with the new download, which is tried again by itself when it
  stalls; it was made to try that on a real PC. Skipping it loses nothing.

## [0.6.1] - 2026-12-04

### Install

- **Standalone Windows version:** download `PCLink-0.6.1-windows-x64.zip`
  below, right-click it, choose **Properties**, tick **Unblock**, extract it
  and run **install.cmd**. An installed copy is upgraded in place and keeps
  its configuration; a PC with 0.4.x or newer updates itself (the *PC Link
  update* entity in Home Assistant). The download of *this* update is still
  made by the version you have: if it stalls, choose *Install* again.
  Details: [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** the integration did not change; updating it is optional.

### Fixed

- **An update download that stalls no longer fails the update.** A download
  that stops (no data for 30 seconds, a dropped connection, a busy server) is
  tried again by itself, up to five times within the download's 45 minutes,
  and goes on where it stopped instead of starting over. The *PC Link update*
  entity's `retry` attribute says when it does. What another try cannot mend -
  a wrong checksum, a redirect away from GitHub, a certificate that does not
  verify, a missing file - still ends the update at once.

## [0.6.0] - 2026-12-04

### Install

- **Standalone Windows version:** download `PCLink-0.6.0-windows-x64.zip`
  below, right-click it, choose **Properties**, tick **Unblock**, extract it
  and run **install.cmd**. An installed copy is upgraded in place and keeps
  its configuration; a PC with 0.4.x or 0.5.0 updates itself (the *PC Link
  update* entity in Home Assistant). Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** update PC Link in the Marketplace or HACS, then restart
  Home Assistant. The `pclink.set_workplace` action needs the new
  integration; the new entities come from the PC.

### Added

- **Workplace mode** (`mode: workplace`): activity statistics of employees
  instead of parental control. Per employee and day, the time at the work
  programs, websites and site categories declared in the new `workplace:`
  section, at other ones, and idle, away and locked time. Optionally only
  within `work_hours`, and never for `exclude_users`. Nothing is limited, no
  screenshots are taken, and window titles, page addresses and media titles
  are dropped by the agent before they leave the employee's session (and again
  by the service). The tray icon always shows that activity is recorded, with
  a notice once a day. **My activity** in its menu opens the employee's own
  figures, served on `127.0.0.1` only (`workplace.my_data_port`) behind a
  link that only that employee's agent gets. New entities *work time today* and
  *non-work time today*, a *Mode* sensor and the `mode_changed` device trigger.
  The local API needs a token for every read in this mode. Switching to it
  gives the accounts that were blocked in parental mode their logins back.
  What counts as work and the work hours can be changed from Home Assistant
  (admin level): the action `pclink.set_workplace` and the PC's entities *Work
  hours*, *Add / Remove work program or website*, *Reset work settings* and
  *Work programs and websites*. The changes are stored on the PC over
  config.yaml, logged, and raise the `workplace_changed` trigger. The tray
  tells employees when their hours change. `work_hours` may also be one line,
  such as `"mon-fri 08:00-17:00; sat off"`. See
  [Workplace mode](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/WORKPLACE.md).
- **User simulator** (`tools/usersim`, for testing): a portable
  `pclink-usersim.exe` that runs in a test account's session and does what a
  person would there - programs of any name, websites, input or none, sound,
  locking, tampering with the agent - while it records what that person
  experiences: programs and tabs closed, notifications, message boxes, lock and
  log off. Scenarios compare that with PC Link's API in parental and in
  workplace mode. The PC's new **User simulator relay** switch (disabled until
  enabled in Home Assistant; switching it on needs the admin token; off again
  after 8 hours) lets it be driven through PC Link's API, over its HTTPS and
  with its admin token: `/api/usersim/<user>/...`, also the command
  `usersim_relay`. Relayed requests are written to the event log.

## [0.5.0] - 2026-11-27

### Install

- **Standalone Windows version:** download `PCLink-0.5.0-windows-x64.zip`
  below, right-click it, choose **Properties**, tick **Unblock**, extract it
  and run **install.cmd**. An installed copy is upgraded in place and keeps
  its configuration; a PC with 0.4.x updates itself (the *PC Link update*
  entity in Home Assistant). Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** update PC Link in the Marketplace (Home Assistant
  2026.11 and newer) or HACS, then restart Home Assistant. The new device
  trigger needs the new integration.

### Added

- **Hydra Multi-Seat** ([hydramultiseat.com](https://hydramultiseat.com)) is
  supported next to ASTER. While Hydra is on (its flag file or its running
  service), every disconnected session with a user is taken for a seat in
  use. New section `multiseat:` with `mode: auto | aster | hydra | off`; the
  Service sensor's attributes show what was detected (`multiseat`). Not yet
  tested on a live Hydra PC; see
  [Multiseat](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/MULTISEAT.md),
  also for the *Switch user* caveat.
- Device trigger and event **"… had a seat that could not be locked"**
  (`lock_failed`).
- The agent tells the service whether locking its session worked.

### Fixed

- **A seat that could not be locked stayed usable.** On an ASTER PC a
  child's seat was not locked when time ran out (`action: lock`), and the
  fallback - disconnecting the session - does nothing to an ASTER seat (and
  makes Hydra repair a seat). When the lock enforces a limit and the agent
  could not lock the seat, or it still reads unlocked at the next try, the
  seat is now **logged off** after a notice (`multiseat.lock_fallback:
  logoff`, the default; `none` only reports it). A lock pressed in Home
  Assistant never logs a seat off. Ordinary sessions keep the disconnect
  fallback.
- **"Last boot"** no longer changes by a few seconds without a reboot (the
  boot time was worked out from the clock, which Windows keeps adjusting).

### Changed

- **"Time used" of users without a limit** (not listed, or `unlimited: true`)
  counts time in use only. It used to count every minute of an unlocked
  session, so a PC left on overnight showed the whole day since midnight.
  Idle time beyond the idle threshold, away and locked time no longer count
  for them (the same as `count_idle: false`); a listed user can set
  `count_idle: true` to count it again. Users with a limit are unchanged.
- A session that is already locked is no longer asked to lock again every
  30 seconds while its user is out of time.
- Repository ready for the Home Assistant Marketplace (HACS default
  catalog): HACS validation without ignored checks, current hassfest,
  `hacs.json` without the retired `render_readme`.

## [0.4.1] - 2026-10-20

### Install

- **Standalone Windows version:** download `PCLink-0.4.1-windows-x64.zip`
  below, right-click it, choose **Properties**, tick **Unblock**, extract it
  and run **install.cmd**. An installed copy is upgraded in place and keeps
  its configuration; a PC with 0.4.0 updates itself (the *PC Link update*
  entity in Home Assistant). Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).

### Fixed

- Right after installing, the service could stop again at once: Windows
  refused its first "service started" message for the event log, and the
  service took that as a fatal error. The installer then reported a failed
  installation and did not add the firewall rule for the local API. A
  message the event log refuses is now only noted in PC Link's own log.

## [0.4.0] - 2026-10-20

### Install

- **Standalone Windows version:** download `PCLink-0.4.0-windows-x64.zip`
  below, right-click it, choose **Properties**, tick **Unblock**, extract it
  and run **install.cmd**. An installed copy is upgraded in place and keeps
  its configuration. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Updating:** PC Link now updates itself from these releases (the *PC Link
  update* entity in Home Assistant; `updates.auto_install: true` installs new
  releases without being asked). Version 0.3.0 cannot do that yet: a PC that
  runs 0.3.0 is upgraded by hand once, as above. A private repository needs
  `updates.github_token`.
- **Home Assistant:** update PC Link in HACS, or copy
  `custom_components/pclink` into your configuration again.

### Removed

- **MQTT:** PC Link no longer talks to an MQTT broker. The local API (`api:`;
  `pclink.exe setup-api` sets it up) with the
  PC Link integration is the only way Home Assistant reaches the PC - no
  broker credentials on the PC, no broker that can take every PC offline, one
  dependency (`paho-mqtt`) less. Gone with it: MQTT discovery and device
  triggers, the MQTT availability sensor, the command topics, retained
  screenshot images (the camera reads `GET /api/users/<user>/screenshot`) and
  the MQTT fleet roll-up (the integration's "PC Link (all PCs)" device
  replaces it; shared budgets work through the integration). Removed settings:
  `mqtt:`, `fleet.publish_rollup`, `fleet.device_name`, `screenshots.retain`;
  the `test-mqtt` command; `mqtt_connected` in `GET /api/health`; the `fleet`
  key of the PC state.

### Added

- **One-step connection to Home Assistant:** `pclink.exe setup-api` turns the
  local API on for the LAN, creates a token and a certificate for HTTPS and
  writes them into `config.yaml` (the rest of the file stays as it is),
  restarts the service and prints the token. A token and certificate that are
  there already are kept. The standalone installer runs it by itself when the
  API is not set up - on a new install the configuration comes with it - and
  ends by showing the token (`setup-api --show`), so adding a discovered PC in
  Home Assistant only takes the token.
- **Rules can be edited from Home Assistant:** `pclink.set_rule` creates a
  per-app / per-site rule for a user or changes one (also one from
  `config.yaml`): programs, websites, limits per day, allowed hours, blocked.
  `pclink.remove_rule` removes it or restores the configured rule. A change
  that allows more needs the parent PIN; making or tightening a rule does not.
- **Weekly budgets per rule:** `weekly_limit_minutes` on a rule, with a
  *remaining this week* sensor and a *weekly limit* number;
  `pclink.rule_limit` takes `scope: weekly`.
- **"PC Link (all PCs)" in the integration:** with two or more PCs set up, the Home
  Assistant integration works out the roll-up device itself (PCs online and
  in use, per user the total time today, status and the PCs they are on).
- **Shared budgets through the integration:** with
  `time_limits.shared_budget: true` the integration passes each PC the usage
  of the other PCs, so one daily / weekly limit spans all of them.
- **Display switch per user:** turn the monitor of a user's seat off and on
  from Home Assistant (`pclink.display`, `agent.display_control`).
- **`time_limits.time_zone`:** days, allowed hours and bedtimes can be
  reckoned in a fixed time zone instead of the PC's own setting. A Python
  install needs the `tzdata` package (now in `requirements-windows.txt`).
- **Update PC Link from Home Assistant:** a *PC Link update* entity shows the
  installed and the latest released version and installs the update on the PC
  (standalone build); `updates.auto_install: true` does it unattended.
- **Block apps and websites from Home Assistant:** per-user *block* /
  *unblock* text entities, a *blocked apps and websites* sensor and the
  actions `pclink.block_item` / `pclink.unblock_item`.
- **Idle and away time:** sensors *idle time today* / *away time today*, and
  active / passive / idle / away / locked minutes in the usage report.
- **Usage report:** a per-user sensor *usage in the last 10 h* listing the
  applications, games and websites used in that window, the action
  `pclink.usage_report` for any other window and
  `GET /api/users/<user>/report`. Usage is now also recorded per hour.
- Now playing reads Windows' media controls in the standalone build, so music
  or video in a background browser tab is reported; Firefox's address bar is
  read correctly.
- **Wake up** button in the Home Assistant integration (Wake-on-LAN), which
  also works after Home Assistant restarted while the PC was off.
- The integration ships its own icon, and the executables have a new one.
- The integration loads from its last known state when the PC is switched off
  at Home Assistant start, instead of waiting for the PC.
- **Ask for more time:** the tray icon's menu offers "Ask for more time"
  (`time_limits.time_requests`: amounts, cooldown, expiry, daily maximum). The
  parent approves or denies from Home Assistant (`pclink.answer_time_request`,
  approve / deny buttons, the `time_requested` trigger); approving honours the
  parent PIN.
- **Profiles:** named sets of limit, allowed-hours and bedtime overrides
  (`time_limits.profiles`, per-user `profiles`), switched with a *profile*
  select or `pclink.set_profile`, per child or for everyone. Switching to a
  looser one needs the parent PIN.
- **Weekly summary:** a *time last week* sensor with minutes per day, the
  busiest day, top apps, games and websites, how often time ran out and the
  bonus granted, plus a `weekly_summary` trigger.
- **Tamper warning** per child (sensor, reason, trigger, *clear* button): the
  agent was killed or went silent, sent forged reports, or the PC's clock or
  time zone was changed.
- **Service problem** sensor: the service reports when a step keeps failing, a
  part could not start (it retries every minute) or it had to start from the
  last working configuration.
- With a shared budget, **bonus minutes and bedtime extensions** granted on
  one PC count on the others.
- **Store apps** (Calculator, Minecraft for Windows, Netflix) are recognised
  as themselves, so rules and limits work for them.
- Time warnings are shown **on top of a full-screen game** or with "do not
  disturb" on, and notifications arriving together no longer replace each
  other.
- Home Assistant integration: events missed while Home Assistant was
  restarting or disconnected are **replayed** (`replayed: true`); the
  "PC Link (all PCs)" device can be the target of actions, and actions accept
  `target:`; new hardware sensors and disks appear without a reload; the
  update entity shows install progress and release notes; switches, numbers
  and texts show a new value at once; a repair is offered when a PC announces
  itself at a new address.
- A new configuration made by `init-config` is tied to the PC's time zone
  (`time_limits.time_zone`).

### Security

- **Signed updates:** a copy of PC Link that is code-signed only installs an
  update whose executables and installer script are signed by the same
  publisher, and whose signed catalog (`pclink.cat`, made by the release
  workflow when a certificate is configured) lists exactly the files in the
  download. `updates.trusted_signers` pins
  certificates, `updates.require_signature` refuses unsigned updates. An
  update with a broken signature is always refused. Why an update failed or
  was refused is shown in the attributes of the *PC Link update* entity.
- **`api.read_token`:** a token that can only read. Once set, reading the
  local API from the PC itself needs a token too, so other users logged in on
  the PC can no longer look at it.
- With `time_limits.time_zone`, changing the PC's time zone no longer moves
  the day boundary.
- The data folder (`C:\ProgramData\PCLink`: configuration with the API token
  and parent PIN, database, logs) is now restricted to
  administrators and SYSTEM at install and at every service start. The agent
  logs to `%LOCALAPPDATA%\PCLink\logs` instead.
- A screenshot reply from the agent can no longer choose the file name the
  service saves it under.
- Parent PIN: no longer written to the service log; the lockout survives a
  restart; raising a weekly / weekday / weekend / per-app limit, removing one
  with a negative value, and starting focus mode with a custom allow-list now
  need the PIN; re-sending a limit no longer restarts the grace period.
  `parent_present` can be added to `pin_required_for`.
- Shared budgets no longer fail open on a malformed message from another PC.
- The local API refuses cross-origin WebSocket connections, and a client that
  stops reading can no longer stall the service.
- Home Assistant no longer follows an mDNS announcement to a new address
  without checking that the same PC answers there.
- A forged or malformed report from an agent can no longer stop time
  counting; it is rejected and raises the tamper warning. What an agent sends
  is limited in size, rate and number of distinct names.
- One failing step of the main loop no longer stops the others or the saving
  of usage.
- **Self-update:** the signature check fails closed (an update whose
  signatures cannot be read is refused, and the installed publisher is
  recorded at first start), a download must be the announced version and
  newer than the installed one, and an upgrade that does not start is rolled
  back.
- **Local API:** `api.admin_token` separates configuration changes, custom
  commands and update installs from everyday control; optional HTTPS
  (`api.tls_cert` / `api.tls_key`, `pclink make-cert`) with the certificate's
  fingerprint pinned by the integration; wrong tokens are throttled; the port
  is bound exclusively and the firewall rule is limited to the program;
  requests without a token are only answered under the PC's own names
  (`api.allowed_hosts` adds more); connection limits; `GET /api/auth`.
- The service and the installers refuse a data folder that is a link or
  cannot be restricted to administrators.
- A `config.yaml` that no longer loads does not stop enforcement after a
  restart: the service starts from the last working copy and reports it.
- Starting a focus period that pauses the time budget needs the parent PIN
  (kind `focus`), and a focus period is at most 24 hours.
- Shared budgets: usage on other PCs is remembered across restarts and cannot
  be reduced by an offline network or lower figures.
- Parent PIN: stored as a salted hash (`parent_pin_hash`, from
  `pclink pin-hash`; `parent_pin_sha256` still works); repeated lockouts get
  longer; a PIN passed inside a command authorises that command only.
- Programs named `python.exe`, `pclink.exe`, `pclink-agent.exe` or
  `taskmgr.exe` are no longer exempt from rules and focus mode.
- The integration checks that the PC answering is the one that was added; a
  different PC at that address is ignored and reported as a repair. Its
  diagnostics download redacts every free text.
- The build installs hash-pinned dependencies and signs in a separate,
  protected job; workflow actions are pinned to commits.
- **The agent and the service prove themselves to each other** by
  challenge-response over the per-launch token, which is no longer sent. An
  agent obeys nothing (`run`, close, screenshot, lock) from a program that took
  the agent port while the service was not running, and it exits when its
  service ends. The agent port is bound before anything slow starts.
- `launch` with a free command line needs the admin token when
  `api.admin_token` is set; in Home Assistant `pclink.command`, `pclink.launch`
  and `pclink.reload_config` are admin-only actions.
- Without `time_limits.time_zone` the service keeps the time zone it first ran
  in (`time_zone_pinned`): changing Windows' time zone no longer moves the day,
  bedtime or allowed hours.
- The first securing of the data folder moves files, links and hard links of
  other accounts into `quarantine-<time>` instead of adopting them, and the
  installer lists them before anything touches the folder.
- The API also listens on `[::1]` (or `[::]`), so no other program can take
  that address; all PC-local addresses count as one for wrong-token throttling
  and connection caps, and a reserve of connections is kept for clients with a
  token (others get 503).
- Home Assistant: the "PC moved" repair and Reconfigure send the stored token
  to a new address only while the pinned certificate stays; an announcement
  can no longer change HTTPS or the fingerprint; the forms show the
  fingerprint (or "HTTP, not encrypted"); the add form no longer shows the
  typed token again after an error.
- A renewed signing certificate must come from the same issuing CA (otherwise
  list it in `updates.trusted_signers`); the update download has an overall
  deadline; the build no longer upgrades pip.
- The setup page keeps the token per browser tab and has a "Forget token"
  button. `install-service.ps1` no longer makes a firewall rule for the port
  alone; `defender-exclusion.ps1` only excludes a Python only administrators
  can change.
- A warning is logged for LibreHardwareMonitor older than 0.9.5, which loads
  the WinRing0 driver.
- Home Assistant gets the web address without query string and fragment, and
  window titles cut to 160 characters; fast-changing attributes are kept out of
  its recorder.

### Changed

- `api.allow_config_edit` is off by default.
- With `action: lock`, "time is up" is logged and announced once per
  lock-out instead of every 30 seconds; "app closed" fires once per window.
- A blocked app that will not close is escalated: the tab, then the program,
  then the session is locked (`app_close_failed`).
- A child's `shutdown` action logs off instead while anyone else is logged
  in, including on a disconnected session.
- `retention_days` below 8 and `tick_seconds` above 60 are corrected with a
  warning; two users whose names give the same Home Assistant id are rejected.
- The login-blocked sensor reads on / off; the roll-up "total time today"
  sensors are totals that reset at midnight.
- Bonus and approved minutes also extend the weekly limit. While allowed
  hours, bedtime or a pause apply, the tray offers no time requests and
  approving one returns an error to the parent; open requests expire at
  midnight.
- "Bedtime +N" after bedtime (also after midnight) extends from now; with a
  shared budget it adds to the longest extension any PC granted.
- A user whose time status cannot be worked out is enforced from the last
  known status, or is out of time after three ticks.
- Rules and focus apply to every seat of a user, not only the main one.
- Yes/no settings given as text mean what they say (`unlimited: "false"` was
  true); anything else is a configuration error.
- New checks: `activity.idle_seconds` / `away_seconds` at least 10 (away not
  below idle), `history_days` at most 60, `storage.flush_seconds` at most 300,
  `logging.max_bytes` at least 100000, no negative grace or break settings;
  `24:00` can no longer start a window; rules whose Home Assistant entities
  would get the same id ("YouTube" and "YouTube weekly") are refused.
- `pclink.set_limit` / `pclink.rule_limit` accept `minutes: unlimited`; an empty
  value goes back to the configured limit (the texts said "unlimited").
- Actions sent to several PCs return the results of the PCs that took them
  alongside per-PC errors; `target:` accepts floors and labels.
- Home Assistant: entities stay unavailable after a reconnect until fresh
  state arrives; a throttled (429) or busy (503) PC is retried after its
  `Retry-After`, reconnects have jitter and pause while a new token is asked
  for.
- mDNS announces addresses that change, leaves out virtual and VPN adapters
  and no longer publishes the version.
- One screenshot at a time, at most 3840 pixels wide (`max_width: 0` too).
- Hardware sensors with the same name are told apart by their
  LibreHardwareMonitor identifier (their entity ids change).
- Site rules, block lists and focus allow-lists also apply to installed web
  apps and `--app` windows of Chrome, Edge, Brave and Firefox (the address is
  read from the page itself). During focus, a browser window whose site cannot
  be read is closed like a tab once it has stayed unknown for 5 seconds - also
  when the browser is in `allow_apps`; `focus.allow_unknown_sites` allows such
  windows. New activity attributes `site_unknown` and `app_id`.
- A grant made while allowed hours, bedtime or a pause keep the user off
  (bonus, earned minutes, a higher limit, a profile) no longer restarts the
  grace period; the minutes count once that no longer applies.
- Home Assistant: when a PC asks it to wait (too many wrong tokens), commands
  and polls to that PC stop until the time is up, and actions fail at once
  with "asked to wait N s"; action responses carry `retry_after` per PC.

### Upgrade notes

- PCs that used MQTT: run the installer (or `pclink.exe setup-api`), add the PC with
  the PC Link integration and delete the old MQTT device in Home Assistant.
  Entity ids follow the same pattern, but names, areas and long-term
  statistics of the MQTT entities do not carry over. The `mqtt:` section can
  be deleted from `config.yaml`.
- Put the parent PIN in quotes. An unquoted PIN that YAML alters (a leading
  zero, for example) now stops the configuration from loading.
- Set `api.allow_config_edit: true`, or an `api.admin_token`, if the setup
  page should still edit the configuration.
- Add `focus` to a custom `pin_required_for` if starting focus should need
  the PIN (it is in the default list).
- Users whose names have no ASCII form, and users whose ids collided, get a
  new Home Assistant id.
- The updater refuses releases without a `VERSION` file (every release built
  by this version's workflow has one).
- For signed builds, move the certificate secrets into the GitHub environment
  `release-signing`.
- With a shared budget, the *bonus today* and *bedtime extension* numbers
  show what this PC granted.
- A PC moved to another time zone keeps the zone it was pinned to: set
  `time_limits.time_zone` there.
- A bedtime without `wake_time` now ends the night at 06:00 (with a warning)
  instead of at midnight; set `wake_time` if you want another hour.
- Run `check-config` after updating: settings that used to be accepted (see
  *Changed*) can now stop the configuration from loading.
- Agents of the previous version are refused by the new service and replaced
  by it automatically.

### Fixed

- **ASTER multiseat:** only the first seat was reported. ASTER lists every
  further workplace to the service as a *disconnected* session named
  "Multiseat", so those users got no agent, showed as disconnected with
  unknown app, website, volume and display, and their screen time was neither
  counted nor limited. Such a session is now taken as the active seat it is;
  whether it is locked comes from its agent. Agents are also told how many
  other seats are in use, since inside an ASTER workplace Windows lists none,
  so one seat's game controller no longer keeps another seat "active".
- PC sensors froze at their first value for the Home Assistant integration.
- Agents of sessions with an unchanging status reconnected every 95 seconds.
- A configuration error during a hot reload could make ticks fail; wrong value
  types are now reported by `check-config`.
- Allowed hours that wrap past midnight (`fri: "16:00-01:00"`) now continue
  into the next day's morning.
- A bedtime extension granted after midnight applies to the running night.
- Warnings are shown again after Explorer restarts (tray icon is re-created).
- Commands that did nothing (wrong PIN, disabled power action, unknown or empty
  user) now report an error instead of success.
- `daily_limit_minutes: off` was read as 0 minutes; it now means no limit.
- Site rules written as `www.youtube.com`, `https://...` or a single host
  such as `docs.google.com` never matched; international domain names and IP
  addresses could not be limited.
- A night without a bedtime ended at midnight when the next day had one.
- Ending focus during a scheduled window cancelled the rest of the day's
  windows.
- Setting a weekly limit to 0, or a limit to "no limit", from Home Assistant
  restored the configured value.
- A hung agent was never restarted, which switched app rules off for that
  seat; the agent now also restarts itself when its sampling hangs.
- The tray icon stayed grey after a reconnect.
- The web address was not updated for a new page with the same title, and
  could be taken from text being typed.
- Changing the PC's clock could stall publishing, agent restarts and the
  configuration reload.
- A configuration that could not be applied was left half-applied; removed
  rules, apps and users kept their entities.
- "Install updates" could freeze the service for two minutes; "top process"
  showed the idle process; telemetry, device and GPU readings delayed the
  main loop.
- GPU load on non-English Windows; an integrated GPU added to a graphics
  card; "restart required" triggered by pending file renames alone.
- Wake-on-LAN used the wrong adapter with virtual network adapters installed,
  and assumed a /24 network.
- A UAC prompt was reported as a locked session; two lock requests in a row
  disconnected the session.
- `logoff_only` wrote an event every few minutes; logon hours an account had
  before a block were lost after it.
- A corrupt database stopped the service; it is now moved aside and replaced.
- Screenshots too large to transfer dropped the agent's connection.
- The install scripts opened the firewall for the wrong port.
- Home Assistant: an empty catalog could remove every entity; roll-up totals
  dropped after a restart while a PC was off; a failed send to a PC was
  retried without pause; `parent_present` had no PIN field.
- A bedtime without `wake_time` ended at midnight; "00:30" locked the user out
  all day and "00:00" was never enforced.
- Suspending the agent during focus mode could put off the logoff forever.
- Switching limits back on logged off at once, without a grace period.
- Notepad, Paint, Terminal, Calculator, Photos and other built-in Windows apps
  counted as games, and full-screen media players as gaming.
- A rule `message` that is not text, or a malformed rule duration, stopped all
  of that user's rules.
- A rule with only allowed hours closed the program without a warning; focus
  schedules past midnight stopped at midnight.
- Break reminders never noticed a real break.
- Shared budgets: a negative bonus on another PC was ignored, and a huge
  number from one PC dropped the figures of the others.
- `activity.idle_seconds: 0` made everything idle, switching rules and focus
  off.
- A clock set far ahead made the daily purge delete real history; old days
  stayed in memory.
- One Windows session that could not be read hid every other session.
- A weekly summary that failed was not retried; an empty week raised an event.
- A time request approved after midnight credited the new day.
- On nights the clocks change, warnings came an hour off (now also on a PC
  whose time zone cannot be identified).
- Update signatures could not be read for files in a folder with non-ASCII
  characters in its name, which refused every update installed there.
- mDNS announced the address of an OpenVPN (TAP) or other VPN adapter with a
  generic name, which Home Assistant could pick instead of the LAN address.
- Junctions in the data folder were left out of the list of foreign files.
- Older Home Assistant versions (2024.3): removing the second-to-last PC left the
  "all PCs" device behind, and shared-budget usage could be sent late.
- A slow or stuck command (closing a program, a malformed request) blocked the
  agent's connection or went unanswered; a failing audio or presence reading
  lost the whole report; the first report after a reconnect waited 15 s.
- A drifting controller stick kept the seat active; turning the monitor on
  from Home Assistant made the seat look used.
- Reading the browser address could fall back to titles for good, and searched
  web content (turning on browsers' accessibility trees).
- Hardware sensors and disk usage delayed the service start and the main
  loop; the GPU counter query is rebuilt every 6 hours.
- `time_limits.enabled` was not applied on a configuration reload.
- Home Assistant: re-adding a PC over HTTP kept its old HTTPS settings; the
  "different PC answers" repair stayed after a Reconfigure; unloading could add
  entities to unloaded platforms; the roll-up counted minutes of another day;
  a refused shared-budget update was retried without pause; a message the PC
  refused was shown as set.

## [0.3.0] - 2026-09-28

First public release.

### Install

- **Standalone Windows version, no Python needed:** download
  `PCLink-0.3.0-windows-x64.zip` below, right-click it, choose **Properties**,
  tick **Unblock**, extract it and run **install.cmd**. The first run creates
  the configuration and opens it in Notepad; run **install.cmd** again after
  saving it. Details:
  [installation guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/INSTALL.md).
- **Home Assistant:** add this repository to HACS as a custom *Integration*
  repository and install **PC Link**, or copy `custom_components/pclink` into
  your Home Assistant configuration. Then add the PC under Settings → Devices
  & services. See the
  [Home Assistant guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/HOMEASSISTANT.md).
  Requires Home Assistant 2024.3 or newer.

### Screen-time control

- Per-user daily, weekday, weekend and weekly limits, allowed hours, a
  separate bedtime, and rollover of unused minutes.
- Warnings in the tray, a grace countdown, then log off, lock or shut down.
- Login blocking while a user is out of time, through logon hours or by
  disabling the account.
- Per-app, per-website and per-category limits and blocklists, focus
  (homework) mode, and earned bonus minutes.
- Optional parent PIN for anything that loosens a limit.
- Every seat of an ASTER multiseat PC is tracked and limited separately.

### Monitoring

- CPU, memory, disk, network, GPU and battery metrics; temperatures, fans and
  power through LibreHardwareMonitor.
- Time spent gaming and browsing, the current app and website, top apps and
  sites, and a 7-day history.
- Webcam-free presence detection, now playing, USB devices, printers and
  Windows Update status.

### Control from Home Assistant

- Shut down, reboot, sleep, hibernate, lock, log off, messages, volume,
  launch or close apps, Wake-on-LAN and custom commands.
- Native integration with UI setup, auto-discovery, device triggers and
  actions; MQTT discovery as an alternative.
- Time limits keep working when Home Assistant or the network is down, and
  everything resyncs on reconnect.

### Security

- The service auto-restarts and only administrators can stop or change it.
  Monitored users must be standard accounts.
- The standalone build is unsigned. If your antivirus flags it, see the
  [antivirus guide](https://github.com/cslehel/home-assistant-pc-link/blob/main/docs/ANTIVIRUS.md).
