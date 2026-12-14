# Review of December 2026: issues

This is the record of the fourth full review of PC Mole (0.7.1, commit `6b16118`). For the meaning of the terms, see [TERMS.md](TERMS.md).

The review read the service (`pcmole/`), the agent, the integration (`custom_components/pcmole/`), the installer and the workflows. It reproduced each candidate before it wrote it down, and confirmed each issue below with a run. Nothing here is a guess. The ideas for improvements and new features are in [REVIEW-2026-12-SUGGESTIONS.md](REVIEW-2026-12-SUGGESTIONS.md).

## Summary

| | |
|---|---|
| Issues confirmed | 32 |
| Fixed in the review itself (with a regression test each) | 15 |
| Recorded then, fixed later (*Fixed later* below) | 17 |
| Open | 0 |
| Tests before the review / after it / now | 950 / 1161 / see *How the review checked the results* at the end |
| Result | The two test suites pass |

The severity is what the issue costs when it occurs:

- **high**: the service does not run, or a limit does not apply;
- **medium**: something does the wrong thing, with a visible result;
- **low**: cosmetic, robustness, or only with an unusual configuration.

The review committed nothing. Its own fixes are small, and each stands alone (7 source files, about 200 lines). The later work (the seventeen issues that the review only recorded, and the suggestions that the project took up) is a much larger change. [REVIEW-2026-12-SUGGESTIONS.md](REVIEW-2026-12-SUGGESTIONS.md) tells what the project did with each suggestion.

## Fixed in the review

### R4-01 (high) A sensor pattern that is not a regular expression stops the start of the service

`hardware_sensors.include` and `exclude` take regular expressions, and the configuration did not check them. `exclude: ['*fan']` (or a number) loaded without a warning, and became `config.last-good.yaml`. Then `HardwareSensors()` raised an error while the service started (`build_orchestrator`).

The service did not start. Windows started it again after five seconds, again and again. The service counted no time and applied no limits until somebody read the log. A hot reload accepted the same file ("restart needed for: hardware_sensors"), so the failure came only with the next restart.

The rule is: "a typing error in config.yaml costs the last edit, not the time limits". This is the only case that the review found where the rule did not apply.

- **Fix:** the configuration checks the patterns like `activity.game_title_patterns` (`ConfigError`). Thus the service uses the last good configuration at the start, and a hot reload refuses the file. `SensorFilter` leaves out a pattern that it cannot compile, and does not raise an error (`pcmole/config.py`, `pcmole/hwsensors.py`).
- **Tests:** `test_r4_01_*` (15) in `tests/test_review4_fixes.py`.

### R4-15 (medium) The service ignores a setting name with a spelling error without a message

`daily_limit_minuts: 60` for a user gives no limit at all, and nothing reported it: not the log, not `check-config`. The same applied to a rule (`bloked: true`), to `time_limits.default_policy` and to the top level of the file (`tim_limits:`: no users at all).

Each other section already logs "ignoring unknown keys". These four places read key by key, and never looked at the remaining keys. For a program whose purpose is a limit, a limit that is silently not there is the most important mistake.

- **Fix:** a warning that names the setting, its place, and the probable correct name. Example: "user 'kevin': 'daily_limit_minuts' is not a setting and is ignored - did you mean 'daily_limit_minutes'?". It is a warning, not an error: a file that loads today continues to load (`TOP_LEVEL_KEYS`, `USER_KEYS`, `RULE_KEYS` in `pcmole/config.py`).
- **Tests:** `test_r4_15_*` (4). One of them compares the three lists with the names that the parsers really read.
- **Next step** (suggestions): show these warnings in Home Assistant. The person who made the mistake looks at the log last.

### R4-06 (medium) `pcmole pin-hash remove` removes the service

The command line took a service command at *any* position as a service command (`any(a in SERVICE_COMMANDS for a in argv)`), before it looked at the other commands. Thus it ran the argument of a different command as a service command when the argument was one of `install remove update start stop restart debug harden unharden`:

- `pcmole pin-hash remove` (a PIN that is a word) stopped and removed the service, unblocked each account, and showed no hash;
- `pcmole pin-hash stop` stopped the service;
- `pcmole check-config --config start` started the service, and did not check a file with the name `start`.

- **Fix:** the command line handles its own commands first (`OWN_COMMANDS` in `pcmole/__main__.py`). `--startup auto install` and similar commands still reach the service handler.
- **Tests:** `test_r4_06_*` (20).

### R4-13 (medium) `pcmole.notify` with the level *error* arrives like *info*

The Home Assistant action offers the levels `info`, `warning` and `error`. The PC knows `info`, `warning` and `critical`. `error` was unknown on the PC, and unknown meant "info" in all places. Thus it showed the info icon, and no message box while a full-screen game keeps toasts off the screen. There was also no fallback when the agent did not confirm the message. Thus the most urgent level was the least reliable.

- **Fix:** the service reads `error` as `critical`, and each other unknown word as `info` (`notify_level` in `pcmole/core.py`). Nothing changes in the integration, so older and newer versions of the two work together.
- **Tests:** `test_r4_13_*` (12) in `tests/test_review4_usecases.py`.

### R4-12 (low) The setup page says "Restart the service for:" after each save

`r.restart_needed ? ... : ""`: in JavaScript, an empty list is true, and the service always answers with a list. Each save without a necessary restart ended with "Saved and reloaded. Restart the service for: " and nothing after it.

- **Fix:** the page checks the length (`pcmole/webui.py`).
- **Test:** `test_setup_page_edits_the_configuration` in `tests/test_review4_gui.py`. The review found the issue with a run of the script of the page, not by reading it.

### R4-10 (low) Each tray update reports an error in pywin32

Three message handlers of the tray window gave back nothing: tooltip update, balloon and close. Then pywin32 reports `WNDPROC return value cannot be converted to LRESULT` and `TypeError: WPARAM is simple, so must be an int object (got NoneType)`, for each status change and each message. The agent has no window and no error output, so nobody saw it. `pcmole.exe agent` in a console shows it each time.

- **Fix:** the handlers give back 0 (`pcmole/agent/tray.py`).
- **Test:** `test_r4_10_tray_messages_are_answered_with_a_number` (a real tray icon; Windows with a desktop only).

### R4-11 (low) A second tray icon in the same process answers with the handlers of the first icon

The window class kept the message map of the first `TrayIcon`. An icon made later in the same process got a window of that class, so the process never called its own callbacks. One agent has one icon. Thus this shows only when the agent makes the tray two times: a restart of the tray in the agent, or tests.

- **Fix:** the icon unregisters the class when its message loop ends.
- **Test:** `test_r4_11_a_second_icon_in_the_same_process_gets_its_own_handlers`.

### R4-08 (low) An interval of 0 makes a thread run without a pause

- `hardware_sensors.interval_seconds: 0` (or negative): the sensor thread read without a pause. The review measured 66 reads a second, whatever a read costs.
- `agent.relaunch_backoff_seconds: 0`: the wait doubles from 0 to 0. Thus a seat whose agent cannot start got a new process on each tick (40 in four seconds in the test).

- **Fix:** the service raises the two values to one second, with a warning in the log, as it already does for `tick_seconds` and `retention_days` (`_effective_values`). An existing file continues to load.
- **Tests:** `test_r4_08_*` (12).

### R4-02 (low) `users: kevin` becomes five users

Text is a sequence of letters. Thus the service read `time_limits.users: kevin` as the users `k`, `e`, `v`, `i` and `n`. `users: anna` failed with "duplicate user 'n'".

- **Fix:** a `ConfigError` that tells how to write users. A list and a mapping work as before.
- **Tests:** `test_r4_02_*` (6).

### R4-03 (low) The mode does not change in a config.yaml that starts with a byte order mark

A file saved as "UTF-8 with BOM" (an option of Notepad, and the output of `Set-Content -Encoding UTF8` in PowerShell) loads. But `set_mode` and the **PC Mole mode** select answered "mode: could not be changed safely in config.yaml (is it there twice?)".

- **Fix:** the mark stays in its place, and the rest works as usual (`text_with_mode`).
- **Tests:** `test_r4_03_*` (4).

### R4-04 (low) A config.yaml with a time stamp in the future does not reload

The rule was "changed less than two seconds ago: the file is still being written". It also applied to a file with a time stamp after the clock. Such a file was saved while the clock was wrong, or copied from a different PC. The service did not read it until the clock reached that time.

- **Fix:** only `0 <= age < 2 s` waits (`_check_config_reload`).
- **Tests:** `test_r4_04_*` (2).

### R4-05 (low) A program without its prefix removes the full state of a user

The state split each program name at `app:` or `game:` and took the second part. A name without a prefix raised `IndexError`, which removed that user from each push for the rest of the day. The weekly summary already takes such a name as a program. No version ever wrote one (the review checked the history), so this needs a row from a different source. But one row was enough.

- **Fix and test:** `split(":", 1)[-1]`; `test_r4_05_*`.

### R4-07 (low) `unblock-all` answers a missing configuration with a traceback

- **Fix and tests:** a message and the exit code 2, like `check-config`; `test_r4_07_*` (2).

### R4-09 (low) The setup page does not escape its state "pills"

`pill()` wrote its text into the page unchanged. The states are fixed words of the service today, so nobody could inject anything. But the page escapes all other values, and no part must depend on this. The content security policy of the page would also stop a script.

- **Fix and tests:** the page escapes them. The hostile-value tests of `tests/test_review4_gui.py` now put markup into each field, the states included.

### R4-14 (low) "Time used this week" of a user without a limit names attributes that do not exist

The sensor exists for each user, but its attributes (`weekly_details`) exist only in the state of a limited user. Thus, for a parent, and for each user in workplace mode, the catalog pointed at nothing. `test_every_entity_reads_something_the_state_really_has` found it. That test now compares each entity of the catalog with the state that the service publishes.

- **Fix:** the catalog names the attributes only for limited users (`pcmole/entities.py`).

## Fixed later

The review first recorded these issues without a change. Each issue is either a decision about the behavior of PC Mole, or more than a small fix. The project then fixed all seventeen. The **Done** line of each tells how. `tests/test_review5_issues.py` has a group of tests for each issue (D-06: `tests/test_review5_reliability.py`).

### D-01 (medium) Focus mode closes the full browser when a user opens a new tab

In focus mode, a browser window without a website is not an allowed website. This is correct. Examples: a new tab, the settings of the browser, a tab whose address the user still types. But the service closes it as a **program**, not as a tab, because `close_tab` is set only when the domain is known (`pcmole/rules.py`).

With the example configuration (`allow_sites: [khanacademy.org]`, no browser in `allow_apps`), a user who does homework and presses Ctrl+T loses each tab, also the allowed tabs. The same applies to a rule on a website *category* when the window has no website. The review reproduced this with the orchestrator: allowed page, nothing; new tab, `close` with `tab: false`.

- **Proposal:** treat each browser window as a tab for the closure (Ctrl+W), with the existing next step to the program after 30 seconds. Also tell in the documentation that a browser in `focus.allow_apps` allows its empty tabs. The review did not do this, because it changes how the limits apply.
- **Done:** the service closes each browser window as a tab (Ctrl+W), also a window without a website. This applies to focus mode and to a rule on a website category. The next step to the program after 30 seconds does not change. The example configuration tells what a browser in `focus.allow_apps` allows (`Activity.browser`, `pcmole/rules.py`).

### D-02 (medium) Home Assistant does not hear of a config.yaml that stops to load while the service runs

A failed hot reload writes to the log and to the event list (`config_reload_failed`), and nothing more. The service pushes no event, `config_problem` stays empty, and the PC is not `degraded`. A parent who makes a typing error sees nothing in Home Assistant, and the old settings stay in force without a message. At the next restart, the service starts from the last good file, and only *then* fires `config_invalid`.

- **Proposal:** set `config_problem` (and fire `config_invalid`) when a reload of the file fails. Clear it with the next reload that works.
- **Done:** a failed reload of the file sets `config_problem`, switches on **Service problem**, and fires `config_invalid` (once for each problem). In Home Assistant, it also shows a repair with the reason. The next file that loads clears it (`_reload_failed`, `pcmole/reloading.py`).

### D-03 (low) `PUT /api/config` can change the file and answer with an error

The service checks the text, writes it, and then applies it. When the application fails after the write (the second stage of `reload_config`), the answer is an error, but the file on disk is already new. This is rare, because the check uses the same code. But the answer and the file must agree.

- **Proposal:** do the check "can the service apply it" before the service replaces the file.
- **Done:** all that can fail when the service applies a configuration runs before it replaces the file (`_prepare_config`, `_apply_config`).

### D-04 (low) Numbers from the local API have no upper or lower limit

The service stored `bonus_today = -1e9`, `bonus_today = 1e300`, `limit_today = 1e300` and `add_minutes = 1e12` unchanged (a 300-digit integer in the settings table). The entities and actions of Home Assistant limit these values, but a script that uses the local API directly does not. Nothing breaks (the service refuses `nan` and `inf`), but a typing error can become a limit of a googol minutes.

- **Proposal:** limit the values to what the entities allow: one day for daily figures, one week for weekly figures.
- **Done:** the service limits them where it stores them. A bonus is at most 1440 minutes in the two directions for each day. Daily limits and bedtime extensions are at most 1440, and weekly limits at most 10080. The service still refuses `inf` and `nan` (`pcmole/timekeeper.py`, `pcmole/rules.py`).

### D-05 (low) While the address of a page is unknown, its title can name the website

The agent takes the domain from the window title until it read the address bar. This applies for the first seconds of a new title, and for 10 minutes to 4 hours while UI Automation pauses after a failure. During this time, a page with the title "khanacademy.org - ..." counts as that website. It is allowed in focus mode, and its time counts under that name. This is the documented limit of `url_method: title`. With `uia`, the period is short.

- **Proposal:** in focus mode, do not accept a domain from the title as an allowed website. The service already does this for web app windows with an unknown address (`site_unknown`).
- **Done:** with `url_method: uia`, a domain without an address is a guess (`Activity.site_guessed`). Focus mode treats it like an unknown website: after the usual five seconds, it closes the window (as a tab), unless `focus.allow_unknown_sites` is set. A block rule still uses the guess. With `url_method: title`, the documented limit stays.

### D-06 (low) Each program on the PC can stop the agents from a connection

The agent port takes 32 connections that have not sent their hello yet, each for up to ten seconds. A program that keeps these 32 places full keeps the real agents out. The result is the same as an end of the agent. The time limits continue, but the rules for apps and focus mode have nothing to act on. The service flags the user (`agent_silent`). Thus it is not a new gap, but it needs no rights at all.

- **Proposal:** see "Agent required" in the suggestions.
- **Done:** `agent.required: lock | logoff` (default `off`). The service locks or signs out the seat of a limited user whose agent did not report for two minutes. This applies to users with rules, blocked items or focus mode. The user gets a message, and the service fires the `agent_required` event.

### D-07 (low) A grant that is not enough still starts the grace period again

Bonus minutes that leave the user out of time on the daily or weekly limit started the 60 seconds again. All such grants need the parent PIN, so the user cannot use this. The review recorded it because the comment in the code says that it cannot occur.

- **Done:** a grant starts the grace period again only when the user is no longer out of time after it. Two older tests that fixed the previous behavior changed with it (`tests/test_feat_logic.py`, `tests/test_review3_time.py`).

### D-08 (low) The database calculates its cache limit in the local date of the PC

`_cached_day`, `_evict` and the defaults of `purge` and `history` use `date.today()`. The rest of the service uses its own clock (`time_limits.time_zone`). The review checked that the totals are correct in each case: the service reads a day outside the cache limit from the database. Only the data in memory is different, for a few hours around midnight.

- **Done:** the database has its own `today`, which the orchestrator sets to its clock.

### D-09 (low, speed) Two `icacls` processes for each file at each start of the service

`secure_data_dir` takes the ownership of each entry of the data folder and resets it, one by one. With 50 files (logs, screenshots, the database), this is 100 processes before the service starts to count.

- **Proposal:** do it once for each folder (`/T`), or skip entries whose owner and inheritance are already correct.
- **Done:** the service skips an entry that Administrators already own, that has no own permissions, and whose inherited permissions name only Administrators and SYSTEM (`already_secured`). When the service protects a folder for the first time, it still examines each entry.

### D-10 (low, speed) The service sorts the website categories for each window

`ActivityClassifier.site_category` sorts `activity.site_categories` by length on each call. With ten entries, nobody notices it. With a few hundred entries, it is measurable.

- **Proposal:** sort once, when the service makes the classifier.
- **Done:** the service sorts them once, when it makes the classifier.

### D-11 (low) A stream of commands makes the main loop run without a pause

Each API command wakes the loop. A wake during a tick starts the next tick immediately. Thus a person with the token can keep a CPU core busy. The agents cannot do this, because they report a change at most once for each poll.

- **Proposal:** at least 0.2 seconds between two ticks, whatever woke the loop.
- **Done:** at least 0.2 seconds between the end of a tick and the start of the next tick (`MIN_TICK_PAUSE`).

### D-12 (low) Smaller gaps in the check of config.yaml

All these values loaded, and did something unexpected:

| Setting | What happened |
|---|---|
| `api.port: 47392.9` (each whole-number setting) | Cut to 47392 without a message |
| `power.wol_port: 99999` | Accepted; the command then fails |
| `hardware_sensors.max_sensors: -1` | The service left out the last sensor |
| `telemetry.devices_interval_seconds`, `printers_interval_seconds`, `agent.audio_poll_seconds` < 0 | Accepted |
| `display_name: 7` or a list | Kept as a number or a list |
| `commands: {x: {command: null}}` | Accepted; the button then does nothing |
| `warn_at_minutes: "5,1"` | "invalid literal for int() with base 10: ','" |

- **Done:**
  - a fraction in a whole-number setting gives a warning that names the setting;
  - `power.wol_port` must be 1-65535, and the service refuses negative intervals;
  - `max_sensors: -1` means no limit;
  - the service reads `display_name` as text, and refuses a list;
  - the service refuses a command without a command line;
  - the service reads `warn_at_minutes: "5,1"` as `[5, 1]`. A value that is not a list of minutes gives an error that says so.

### D-13 (low) The firewall rule is only for private networks

`install.ps1` opens the port of the local API with `-Profile Private`. If Windows set the network to *Public* (the default for a new network), Home Assistant cannot reach the PC, and nothing tells why.

- **Proposal:** show the profile of the active network when it is not private, with the one line that changes it.
- **Done:** the installer lists the networks that Windows treats as public, with the line that makes each one private.

### D-14 (low) Three events have no device trigger

The service fires `pcmole_update_available`, `blocklist_changed` and `rules_changed` as `pcmole_event`. But they are not in `USER_TRIGGERS` or `PC_TRIGGERS`, so the automation editor does not offer them.

- **Done:** the three events have triggers. A test compares each event that the service announces with the trigger lists.

### D-15 (low) `setup_logging` removes log handlers without a close

CPython frees them immediately. The test of this review (two setups on one folder, then a rollover) passes on Windows. A different Python interpreter keeps the file open and blocks the rollover.

- **Done:** the service closes the handlers when it removes them.

### D-16 (low) The documentation names Python 3.13 for the newest Home Assistant

`docs/DEVELOPMENT.md` said that the tests of the newest Home Assistant use Python 3.13. The workflow uses 3.14, and tells why. The table was one release behind.

- **Done:** the table names 3.14, and a test compares it with the workflow.

### D-17 (low) A locked seat is "away" when only the agent reports the lock

`user_status` uses the lock flag of Windows. When the flag says "not locked" and the agent reports a lock, the presence is "away" (reason: locked), but the status is not "locked". In practice, the two disagree only for a moment, because multiseat seats have no flag and use the report of the agent. Thus this is a note for the readers of the two fields.

- **Done:** the status is "locked" when the flag of Windows or the agent of the seat says so. The time count still uses only the flag of Windows, because a user can change a report.

## How the review checked the results

- **Before:** `pytest -q` in the virtual environment of the project (Python 3.14.5, Windows 11): 950 passed, 1 skipped.
- **After:** 1161 passed, 1 skipped (the same test). The Home Assistant suite (`tests_ha`, 112 tests, Home Assistant 2026.10.4 in a separate environment, prepared as `docs/DEVELOPMENT.md` describes for Windows) passes before and after.
- **Method:** the review first reproduced each fixed issue with a small script against the unchanged code. Then it covered the issue with a test, and then it fixed the issue.
- **The new tests** (`tests/test_review4_*.py`):

  | File | Tests | Contents |
  |---|---|---|
  | `test_review4_fixes.py` | 62 | One group for each fixed issue (R4-01 ... R4-08, R4-15) |
  | `test_review4_database.py` | 70 | The schema, the data after a restart, a flush that fails half-way, hostile names, eight threads at the same time, a random comparison with a model, the purge, the speed |
  | `test_review4_gui.py` | 48 | The two web pages in Node.js against scripted API answers (seven kinds of hostile text in each field, the buttons, the token, the configuration editor, the "My activity" link), and the real tray icon on Windows |
  | `test_review4_usecases.py` | 31 | A school day from the sign-in to the next morning, a random afternoon against a plain count, a working day in workplace mode, and the agreement of the catalog, the state, the commands, the actions of the integration and the documentation |

- **After the fixes of the recorded issues and the suggestions:** 1445 passed, 1 skipped in `tests/` (the same test). 122 passed in `tests_ha/` (Home Assistant 2026.10.4, Python 3.14, on Windows with the stand-ins that `docs/DEVELOPMENT.md` describes). `ruff check .` and `mypy` reported nothing. The new tests:

  | File | Tests | Contents |
  |---|---|---|
  | `test_review5_issues.py` | 79 | One group for each recorded issue (D-01 ... D-17) |
  | `test_review5_reliability.py` | 46 | Backups and restore, a start without the database, changed rows only, who asked, the watchdog of the loop, account changes off the loop, `agent.required`, partial states |
  | `test_review5_features.py` | 81 | The timed pause, profiles by date, the lines of the tray, "My time", codes, the schedule, the export |
  | `test_review5_texts_and_tools.py` | 43 | Translations, configuration warnings, the minimum token length, the schema, diagnostics |
  | `test_review5_gui.py` | 19 | The "My time" page in Node.js, with hostile values |
  | `test_review5_quality.py` | 16 | The names of the state, the example configuration, Python versions, static checks, the split of `core.py` |
  | `tests_ha/test_review5.py` | 10 | Partial states, the fields of the pause, the repairs |

- **A test that failed once:** `tests/test_usersim.py::test_server_needs_the_token` failed once in a full run, with a connection that Windows aborted. It passed in each run alone and in each later full run. It looks like a test that depends on the timing under load. Nothing of this work changes it.
- **Not checked** (this needed what the review session did not have):
  - the installation of the service and the paths of the installer (administrator rights);
  - UI Automation against real browsers, Core Audio, a signed update;
  - the integration against the oldest supported Home Assistant (2024.3; the workflow runs it);
  - of the later work: the permission check of the data folder against the real ACLs of an installed service;
  - the new tray menu entries in a real notification area, and the note of the installer about a public network;
  - the new jobs of the workflow (they had not run yet), and the translations by native speakers.
