# Review of December 2026: issues

The fourth full review of PC Mole (0.7.1, commit `6b16118`): the service
(`pcmole/`), the agent, the Home Assistant integration (`custom_components/pcmole/`),
the installer and the workflows were read, the candidates were reproduced before
anything was written down, and every issue below was confirmed by running it -
nothing here is a guess. Ideas for improvements and new features are in
[REVIEW-2026-12-SUGGESTIONS.md](REVIEW-2026-12-SUGGESTIONS.md).

## Summary

| | |
|---|---|
| Issues confirmed | 32 |
| Fixed in the review itself (with a regression test each) | 15 |
| Recorded then, fixed afterwards (*Fixed afterwards* below) | 17 |
| Open | 0 |
| Tests before the review / after it / now | 950 / 1161 / see *How it was verified* at the end |
| Result | both suites pass |

Severity is what the issue costs when it happens: **high** - the service does not
run or a limit is not enforced; **medium** - something does the wrong thing with a
visible consequence; **low** - cosmetic, robustness, or only with an unusual
configuration.

Nothing was committed. The fixes of the review itself are small and each stands
alone (7 source files, about 200 lines). What followed - the seventeen issues that
were first only recorded, and the suggestions that were taken up - is a much larger
change; [REVIEW-2026-12-SUGGESTIONS.md](REVIEW-2026-12-SUGGESTIONS.md) says what was
done with each suggestion.

## Fixed

### R4-01 (high) A sensor pattern that is no regular expression stops the service from starting

`hardware_sensors.include` / `exclude` take regular expressions, and the
configuration did not check them. `exclude: ['*fan']` (or a number) loaded without
complaint - and was kept as `config.last-good.yaml` - and then `HardwareSensors()`
raised while the service was being put together (`build_orchestrator`). The service
did not start, Windows started it again after five seconds, and so on: no time is
counted and nothing is enforced until somebody reads the log. A hot reload accepted
the same file ("restart needed for: hardware_sensors"), so the failure only arrived
with the next restart or reboot.

This is the one case found where "a typing error in config.yaml costs the last
edit, not the time limits" did not hold.

- **Fix:** the patterns are validated like `activity.game_title_patterns`
  (`ConfigError`, so the last good configuration is used at start and a hot reload
  refuses the file), and `SensorFilter` leaves out a pattern it cannot compile
  instead of raising (`pcmole/config.py`, `pcmole/hwsensors.py`).
- **Tests:** `test_r4_01_*` (15) in `tests/test_review4_fixes.py`.

### R4-15 (medium) A misspelt setting name is ignored without a word

`daily_limit_minuts: 60` in a user's block is no limit at all, and nothing said so:
not the log, not `check-config`. The same for a rule (`bloked: true`), for
`time_limits.default_policy` and for the top level of the file (`tim_limits:` - no
users at all). Every other section already logs "ignoring unknown keys"; these four
places are read key by key and never looked at what was left over. For a program
whose purpose is a limit, "the limit is silently not there" is the mistake that
matters most.

- **Fix:** a warning that names the setting, where it is, and what was probably
  meant ("user 'kevin': 'daily_limit_minuts' is not a setting and is ignored - did
  you mean 'daily_limit_minutes'?"). A warning, not an error: a file that loads
  today keeps loading (`TOP_LEVEL_KEYS`, `USER_KEYS`, `RULE_KEYS` in
  `pcmole/config.py`).
- **Tests:** `test_r4_15_*` (4), one of which holds the three lists against the
  names the parsers really ask for.
- **Next step** (suggestions): show these warnings in Home Assistant; the log is the
  last place the person who made the mistake will look.

### R4-06 (medium) `pcmole pin-hash remove` removes the service

A service command *anywhere* on the command line was taken for one
(`any(a in SERVICE_COMMANDS for a in argv)`), before the other commands were looked
at. So the argument of another command was run as a service command when it
happened to be one of `install remove update start stop restart debug harden
unharden`:

- `pcmole pin-hash remove` (a PIN that is a word) stopped and removed the service
  and unblocked every account, and printed no hash;
- `pcmole pin-hash stop` stopped it;
- `pcmole check-config --config start` started the service instead of checking a
  file called `start`.

- **Fix:** the commands of our own are dispatched first (`OWN_COMMANDS` in
  `pcmole/__main__.py`); `--startup auto install` and the like still reach the
  service handler.
- **Tests:** `test_r4_06_*` (20).

### R4-13 (medium) `pcmole.notify` with level *error* is delivered like *info*

The Home Assistant action offers the levels `info`, `warning` and `error`; the PC
knows `info`, `warning` and `critical`. `error` was an unknown word on the PC, and
unknown meant "info" everywhere: the info icon, no message box while a full-screen
game keeps toasts off the screen, and no fallback when the agent does not
acknowledge the message. The most urgent level was the least reliably shown.

- **Fix:** the service reads `error` as `critical` and any other unknown word as
  `info` (`notify_level` in `pcmole/core.py`). Nothing changes in the integration,
  so older and newer versions of the two fit together.
- **Tests:** `test_r4_13_*` (12) in `tests/test_review4_usecases.py`.

### R4-12 (low) The setup page says "Restart the service for:" after every save

`r.restart_needed ? ... : ""` - an empty list is true in JavaScript, and the service
always answers with a list. Every save that needed no restart ended in
"Saved and reloaded. Restart the service for: " with nothing after it.

- **Fix:** the length is looked at (`pcmole/webui.py`).
- **Test:** `test_setup_page_edits_the_configuration` in `tests/test_review4_gui.py`
  (found by running the page's script, not by reading it).

### R4-10 (low) Every tray update reports an error inside pywin32

Three of the tray window's message handlers (tooltip update, balloon, close)
returned nothing. pywin32 then reports `WNDPROC return value cannot be converted to
LRESULT` / `TypeError: WPARAM is simple, so must be an int object (got NoneType)` -
on every status change and every notification. The windowless agent has no error
output, so nobody saw it; `pcmole.exe agent` in a console prints it each time.

- **Fix:** the handlers answer 0 (`pcmole/agent/tray.py`).
- **Test:** `test_r4_10_tray_messages_are_answered_with_a_number` (a real tray icon;
  Windows with a desktop only).

### R4-11 (low) A second tray icon in the same process answers with the first one's handlers

The window class kept the message map of the first `TrayIcon`. An icon made later in
the same process got a window of that class, so its own callbacks were never
called. One agent has one icon, so this only shows when the tray is made twice (a
restart of the tray inside the agent, tests).

- **Fix:** the class is unregistered when the icon's message loop ends.
- **Test:** `test_r4_11_a_second_icon_in_the_same_process_gets_its_own_handlers`.

### R4-08 (low) An interval of 0 makes a thread spin

- `hardware_sensors.interval_seconds: 0` (or negative): the sensor thread read
  without a pause - 66 reads a second were measured here, whatever a read costs.
- `agent.relaunch_backoff_seconds: 0`: the wait doubles from 0 to 0, so a seat whose
  agent cannot start got a new process on every tick (40 in four seconds in the
  test).

- **Fix:** both are raised to one second with a warning in the log, like
  `tick_seconds` and `retention_days` already are (`_effective_values`); an existing
  file keeps loading.
- **Tests:** `test_r4_08_*` (12).

### R4-02 (low) `users: kevin` becomes five users

Text is a sequence of letters: `time_limits.users: kevin` was read as the users
`k`, `e`, `v`, `i` and `n` (and `users: anna` failed with "duplicate user 'n'").

- **Fix:** `ConfigError` that says how users are written. A list and a mapping work
  as before.
- **Tests:** `test_r4_02_*` (6).

### R4-03 (low) The mode cannot be switched in a config.yaml that starts with a byte order mark

Saved as "UTF-8 with BOM" (Notepad's option, PowerShell's `Set-Content -Encoding
UTF8`), the file loads - but `set_mode` / the *PC Mole mode* select answered "mode:
could not be changed safely in config.yaml (is it there twice?)".

- **Fix:** the mark stays where it is and the rest is handled as usual
  (`text_with_mode`).
- **Tests:** `test_r4_03_*` (4).

### R4-04 (low) A config.yaml with a time stamp in the future is not reloaded

"Changed less than two seconds ago: still being written" was also true for a file
whose time stamp is ahead of the clock (saved while the clock was wrong, or copied
from another PC). It was not read until the clock had caught up.

- **Fix:** only `0 <= age < 2 s` waits (`_check_config_reload`).
- **Tests:** `test_r4_04_*` (2).

### R4-05 (low) A program without its prefix takes a user's whole state away

The state payload split every program name at `app:` / `game:` and took the second
part; a name without a prefix raised `IndexError`, which removed that user from
every push for the rest of the day. The weekly summary already takes such a name
for a program. No version ever wrote one (checked in the history), so this needs a
row from somewhere else - but one row was enough.

- **Fix / test:** `split(":", 1)[-1]`; `test_r4_05_*`.

### R4-07 (low) `unblock-all` answers a missing configuration with a traceback

- **Fix / tests:** a message and exit code 2, like `check-config`;
  `test_r4_07_*` (2).

### R4-09 (low) The state "pills" of the setup page are not escaped

`pill()` wrote its text into the page as it came. The states are fixed words of the
service today, so nothing could be injected - but everything else on the page is
escaped and nothing should depend on that staying so. (The page's content security
policy would have stopped a script as well.)

- **Fix / tests:** escaped; the hostile-value tests of `tests/test_review4_gui.py`
  now put markup into every field, the states included.

### R4-14 (low) "Time used this week" of a user without a limit names attributes that do not exist

The sensor exists for every user, its attributes (`weekly_details`) only in the
state of a limited one - so for a parent, and for everybody in workplace mode, the
catalog pointed at nothing. Found by `test_every_entity_reads_something_the_state_really_has`,
which now holds every entity of the catalog against the state the service publishes.

- **Fix:** the attributes are named for limited users only (`pcmole/entities.py`).

## Fixed afterwards

These were first recorded without a change: each is either a choice about how PC
Mole should behave, or more than a small fix. All seventeen were then fixed; the
**Done** line of each says how, and `tests/test_review5_issues.py` has a group of
tests per issue (D-06: `tests/test_review5_reliability.py`).

### D-01 (medium) Focus mode closes the whole browser when a new tab is opened

In focus mode a browser window without a website - a new tab, the browser's
settings, a tab whose address is still being typed - is not an allowed site
(right), and is closed as a **program**, not as a tab (`close_tab` is only set when
a domain is known, `pcmole/rules.py`). With the example configuration
(`allow_sites: [khanacademy.org]`, no browser in `allow_apps`), a child doing
homework who presses Ctrl+T loses every tab, the allowed ones too. The same applies
to a rule on a site *category* when the window has no site.

Reproduced with the orchestrator: allowed page → nothing; new tab → `close` with
`tab: false`.

- **Proposal:** treat every browser window as a tab for closing (Ctrl+W), with the
  existing escalation to the program after 30 seconds; and say in the documentation
  that a browser in `focus.allow_apps` allows its empty tabs. Not done here because
  it changes what enforcement does.

- **Done:** every browser window is closed as a tab (Ctrl+W), also one without a website, for focus mode and for a rule on a site category; the escalation to the program after 30 seconds is unchanged. The example configuration says what a browser in `focus.allow_apps` allows. (`Activity.browser`, `pcmole/rules.py`)

### D-02 (medium) A config.yaml that stops loading while the service runs is not reported to Home Assistant

A failed hot reload writes to the log and the event list (`config_reload_failed`),
and that is all: no event is pushed, `config_problem` stays empty, the PC is not
`degraded`. A parent who makes a typing error sees nothing in Home Assistant - the
old settings stay in force silently - until the next restart, when the service
starts from the last good file and *then* raises `config_invalid`.

- **Proposal:** set `config_problem` (and raise `config_invalid`) when a reload of
  the file fails, clear it with the next one that works.

- **Done:** a reload of the file that fails sets `config_problem`, turns *Service problem* on, raises `config_invalid` (once per problem) and, in Home Assistant, a repair with the reason; the next file that loads clears it. (`_reload_failed`, `pcmole/reloading.py`)

### D-03 (low) `PUT /api/config` can change the file and answer with an error

The text is validated, written, and then applied. When applying fails after the
write (the second stage of `reload_config`), the answer is an error while the file
on disk is already the new one. Rare - the validation is the same code - but the two
should agree.

- **Proposal:** run the "can it be applied" part before the file is replaced.

- **Done:** everything that can fail when a configuration is applied runs before the file is replaced (`_prepare_config` / `_apply_config`).

### D-04 (low) Numbers from the API have no upper or lower bound

`bonus_today = -1e9`, `bonus_today = 1e300`, `limit_today = 1e300` and
`add_minutes = 1e12` are stored as they are (a 300-digit integer in the settings
table). Home Assistant's entities and actions bound them; a script that talks to the
API directly does not. Nothing breaks - `nan` and `inf` are refused - but a typing
error becomes a limit of a googol minutes.

- **Proposal:** clamp to what the entities allow (a day for daily figures, a week
  for weekly ones).

- **Done:** bounded where they are stored: a bonus to 1440 minutes either way per day, daily limits and bedtime extensions to 1440, weekly limits to 10080; `inf` and `nan` are still refused. (`pcmole/timekeeper.py`, `pcmole/rules.py`)

### D-05 (low) While a page's address is not known, its title can name the website

The agent takes the domain from the window title until the address bar was read:
for the first seconds of a new title, and for 10 minutes to 4 hours while UI
Automation "rests" after failing. A page titled "khanacademy.org - ..." is then
taken for that site: allowed in focus mode, counted under that name. This is the
documented limit of `url_method: title`; with `uia` it is a short window.

- **Proposal:** in focus mode, do not take a title-derived domain for an
  allow-listed site (as is already done for web-app windows whose address cannot be
  read: `site_unknown`).

- **Done:** with `url_method: uia`, a domain that comes without an address is marked as a guess (`Activity.site_guessed`) and focus mode treats it like an unknown site: after the usual five seconds it is closed (as a tab) unless `focus.allow_unknown_sites` is set. A block rule still takes the guess. With `url_method: title` the documented limit stays.

### D-06 (low) Any program on the PC can keep the agents from connecting

The agent port takes 32 connections that have not said hello yet, each for up to
ten seconds. A program that keeps those 32 places filled keeps the real agents out.
The result is what killing the agent gives: time limits go on, per-app rules and
focus mode have nothing to act on, and the user is flagged (`agent_silent`). So it
is not a new hole, but it needs no rights at all.

- **Proposal:** see "Agent required" in the suggestions.

- **Done:** `agent.required: lock | logoff` (default `off`): the seat of a limited user with rules, blocked items or focus mode whose agent has not reported for two minutes is locked or logged off, with a message and the `agent_required` event.

### D-07 (low) A grant that is not enough still restarts the grace period

A bonus that leaves the user out of time on the daily or weekly budget restarts the
60 seconds. All such grants are behind the parent PIN, so this cannot be used from
the child's side; it is noted because the comment in the code reads as if it could
not happen.

- **Done:** a grant restarts the grace period only when the user is no longer out of time after it. Two older tests that had fixed the previous behaviour were changed with it (`tests/test_feat_logic.py`, `tests/test_review3_time.py`).

### D-08 (low) The store reckons its cache horizon in the PC's local date

`_cached_day`, `_evict` and the defaults of `purge` / `history` use `date.today()`,
the rest of the service uses its own clock (`time_limits.time_zone`). Checked: the
totals are right either way (a day outside the horizon is read from the database),
only what is kept in memory differs for a few hours around midnight.

- **Done:** the store has a `today` of its own, which the orchestrator sets to its clock.

### D-09 (low, speed) Two `icacls` processes per file at every service start

`secure_data_dir` takes ownership of and resets every entry of the data folder
one by one: with 50 files (logs, screenshots, the database) that is 100 processes
before the service starts counting.

- **Proposal:** do it once per folder (`/T`), or skip entries whose owner and
  inheritance are already right.

- **Done:** an entry that is already owned by Administrators, has no permissions of its own and nobody but Administrators and SYSTEM in the inherited ones is skipped (`already_secured`); the first time a folder is secured everything is still gone through.

### D-10 (low, speed) The site categories are sorted for every window

`ActivityClassifier.site_category` sorts `activity.site_categories` by length on
every call. Unnoticeable with ten entries, measurable with a few hundred.

- **Proposal:** sort once when the classifier is made.

- **Done:** sorted once, when the classifier is made.

### D-11 (low) A stream of commands makes the main loop run without a pause

Every API command wakes the loop; a wake during a tick starts the next tick at once.
Somebody with the token can keep a core busy. (The agents cannot: they report a
change at most once per poll.)

- **Proposal:** at least 0.2 s between two ticks whatever woke the loop.

- **Done:** at least 0.2 s between the end of a tick and the start of the next (`MIN_TICK_PAUSE`).

### D-12 (low) Smaller gaps in the validation of config.yaml

All load today and do something unexpected:

| Setting | What happens |
|---|---|
| `api.port: 47392.9` (any whole-number setting) | cut to 47392 without a word |
| `power.wol_port: 99999` | accepted; the command then fails |
| `hardware_sensors.max_sensors: -1` | the last sensor is left out |
| `telemetry.devices_interval_seconds`, `printers_interval_seconds`, `agent.audio_poll_seconds` < 0 | accepted |
| `display_name: 7` / a list | kept as a number / a list |
| `commands: {x: {command: null}}` | accepted; the button then does nothing |
| `warn_at_minutes: "5,1"` | "invalid literal for int() with base 10: ','" |

- **Done:** a fraction in a whole-number setting is a warning that names it; `power.wol_port` must be 1-65535; negative intervals are refused; `max_sensors: -1` means no limit; `display_name` is read as text (a list is refused); a command without a command line is refused; `warn_at_minutes: "5,1"` is read as `[5, 1]` and what is no list of minutes gets an error that says so.

### D-13 (low) The firewall rule is for private networks only

`install.ps1` opens the API port with `-Profile Private`. A network that Windows
has set to *Public* (the default for a new one) leaves Home Assistant unable to
reach the PC, and nothing says why.

- **Proposal:** print the profile of the active network when it is not private, with
  the one line that changes it.

- **Done:** the installer lists the networks Windows treats as public, with the line that makes each private.

### D-14 (low) Three events have no device trigger

`pcmole_update_available`, `blocklist_changed` and `rules_changed` are fired as
`pcmole_event`, but are not in `USER_TRIGGERS` / `PC_TRIGGERS`, so the automation
editor does not offer them.

- **Done:** the three events have triggers, and a test holds every event the service announces against the trigger lists.

### D-15 (low) `setup_logging` removes log handlers without closing them

CPython frees them at once, and the test of this review (two set-ups on one folder,
then a rollover) passes on Windows; another interpreter would keep the file open and
block the rollover.

- **Done:** the handlers are closed when they are taken off.

### D-16 (low) The documentation names Python 3.13 for the newest Home Assistant

`docs/DEVELOPMENT.md` says the newest Home Assistant is tested with Python 3.13;
the workflow uses 3.14 (and says why). The table is one release behind.

- **Done:** the table names 3.14, and a test holds it against the workflow.

### D-17 (low) A locked seat is "away" when only the agent says it is locked

`user_status` goes by Windows' lock flag; when that says "not locked" and the agent
reports a lock, the presence is "away" (reason: locked) but the status is not
"locked". The two only disagree for a moment in practice (multiseat seats have no
flag and use the agent's), so this is a note for whoever reads the two fields.

- **Done:** the status is "locked" when Windows' flag or the seat's agent says so. What counts as time still goes by Windows' flag alone: a report can be forged by the user.

## How it was verified

- **Baseline:** `pytest -q` in the project's virtual environment (Python 3.14.5,
  Windows 11): 950 passed, 1 skipped.
- **After:** 1161 passed, 1 skipped (the same one). The Home Assistant suite
  (`tests_ha`, 112 tests, Home Assistant 2026.10.4 in a throw-away environment, set
  up as `docs/DEVELOPMENT.md` describes for Windows) passes before and after.
- Each fixed issue was first reproduced with a small script against the unchanged
  code, then covered by a test, then fixed.
- The new tests (`tests/test_review4_*.py`):

  | File | Tests | What |
  |---|---|---|
  | `test_review4_fixes.py` | 62 | one group per fixed issue (R4-01 ... R4-08, R4-15) |
  | `test_review4_database.py` | 70 | the schema, what survives a restart, a flush that fails half-way, hostile names, eight threads at once, a randomised comparison with a model, purging, speed |
  | `test_review4_gui.py` | 48 | the two web pages run under Node.js against scripted API answers (seven kinds of hostile text in every field, the buttons, the token, the configuration editor, the "My activity" link), and the tray icon for real on Windows |
  | `test_review4_usecases.py` | 31 | a school day from login to the next morning, a random afternoon against a plain count, a working day in workplace mode, and the agreement of catalog, state, commands, the integration's actions and the documentation |

- **After the issues recorded here were fixed and the suggestions taken up:** 1445 passed, 1 skipped in
  `tests/` (the same one), 122 passed in `tests_ha/` (Home Assistant 2026.10.4, Python 3.14, on Windows with
  the stand-ins `docs/DEVELOPMENT.md` describes); `ruff check .` and `mypy` report nothing. The new tests:

  | File | Tests | What |
  |---|---|---|
  | `test_review5_issues.py` | 79 | one group per issue recorded here (D-01 ... D-17) |
  | `test_review5_reliability.py` | 46 | backups and restore, a start without the database, changed rows only, who asked, the loop's watchdog, account changes off the loop, `agent.required`, partial states |
  | `test_review5_features.py` | 81 | the timed pause, profiles by date, the tray's lines, "My time", codes, the schedule, the export |
  | `test_review5_texts_and_tools.py` | 43 | translations, configuration warnings, the token minimum, the schema, diagnostics |
  | `test_review5_gui.py` | 19 | the "My time" page run under Node.js, hostile values included |
  | `test_review5_quality.py` | 16 | the names of the state, the example configuration, Python versions, static checks, the split of `core.py` |
  | `tests_ha/test_review5.py` | 10 | partial states, the pause's fields, the repairs |

  One test of the user simulator (`tests/test_usersim.py::test_server_needs_the_token`) failed once in a full
  run with a connection that Windows aborted, and passed in every run of its own and every later full run:
  it looks like a test that depends on timing under load, and nothing of this work touches it.
- **Not verified** (it needs what this session did not have): installing the service
  and the installer's paths (administrator rights), UI Automation against real
  browsers, Core Audio, a signed update, and the integration against the oldest
  supported Home Assistant (2024.3; the workflow runs it). Of the later work: the data
  folder's permissions check against real ACLs of an installed service, the tray's new
  menu entries in a real notification area, the installer's note about a public network,
  the workflow's new jobs (they have not run yet), and the translations by native speakers.
