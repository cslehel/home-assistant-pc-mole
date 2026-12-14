# Review of December 2026: suggestions

This is the list of suggestions of the fourth full review. The faults that the review found are in [REVIEW-2026-12-ISSUES.md](REVIEW-2026-12-ISSUES.md) (`R4-..` fixed in the review, `D-..` fixed later). This file is about a faster, safer and more reliable PC Mole, about code that is easier to change, and about new features. For the meaning of the terms, see [TERMS.md](TERMS.md).

Each item tells why, where the change goes, and its approximate size:

- **S**: an hour or two;
- **M**: a day;
- **L**: several days.

## What the project did with the suggestions

After the review, the owner of the project examined the suggestions one by one with the reviewer. The project took up all suggestions except one, and they are done. At that time, the code, the tests and the documentation of each were in the working tree, and nothing was committed.

| Suggestion | Status | Where |
|---|---|---|
| Tell Home Assistant when config.yaml stops to load (D-02) | Done | `reloading.py`: `_reload_failed`; a repair in Home Assistant |
| Configuration warnings in Home Assistant, `check-config --strict` | Done | `Config.warnings`, the **Configuration warnings** sensor |
| In focus mode, close the tab, not the browser (D-01); no allowed website from a window title (D-05) | Done | `rules.py`, `activity.py` |
| Back up the database, and restore it when it is corrupt | Done | `Store.backup`, `storage.backups` |
| A watchdog for the main loop | Done | `watchdog.py`, `time_limits.watchdog_seconds` |
| Agent required | Done (off by default) | `agent.required`, `agentlink.py` |
| Run the tests on Windows in the workflow | Done | `test.yml`: `service-windows` |
| A linter and a type checker | Done; mypy starts with easy rules | `pyproject.toml`, `test.yml`: `lint` |
| Limits for numbers from the local API (D-04) | Done | `timekeeper.py`, `rules.py` |
| A timed pause | Done | `pcmole.block` with `minutes` or `until` |
| A minimum length for a token that the network can reach | Done: 12 characters. An error when you check or edit the file. A PC that ran with a shorter token still starts after the update, and reports it. | `config.py`, `hardening.load_config_or_last_good` |
| Report who asks | Done | `events.origin`, `Store.said_by` |
| Keep the previous config.yaml when the local API replaces it | **Not done** (not selected) | |
| Account changes off the main loop | Done | `blockworker.py` |
| Start without the database | Done | `Store(fallback=True)`, `Store.reopen` |
| A pause between ticks (D-11) | Done | `MIN_TICK_PAUSE` |
| Push only what changed | Done; the integration asks for it | `/api/ws?delta=1`, `merge_users` |
| Write only what changed in a flush | Done | `Store._rows_to_write` |
| The data folder at each start (D-09) | Done | `hardening.already_secured` |
| Sort the website categories once (D-10) | Done | `activity.py` |
| Measure the test coverage | Done: a report as an artifact, no minimum. At that time, 84 % of `pcmole/`. The lowest coverage was in the Windows backends: Core Audio, the launcher, the service wrapper, screen capture. | `test.yml`, `[tool.coverage]` |
| Tests of the supported Python versions | Done: `requires-python` is 3.11; tests with 3.11, 3.13 and 3.14 on Linux, and 3.12 on Windows | `pyproject.toml`, `test.yml` |
| Split `core.py` | Done: 4,045 lines became about 1,300, with six mix-in modules | `commands.py`, `payloads.py`, `agentlink.py`, `closing.py`, `reloading.py`, `mytime.py` |
| One place for the names that the two sides use | Done for each name that the catalog uses | `statekeys.py` |
| Keep the facts of the documentation under test | Done | `tests/test_review5_quality.py` |
| A page for the user | Done | "My time": `mytime.py`, `webui.py` |
| Why the service closed something | Done | The tray menu, "My time", the *activity* sensor |
| A schedule for the day | Done | `GET /api/users/<user>/schedule`, `schedule.py` |
| Profiles by date | Done | `profile_schedule` |
| Codes for the time without Home Assistant | Done: one secret for each number of minutes | `offline_codes`, `totp.py`, `pcmole offline-code` |
| Repairs in Home Assistant | Done | Service problem, administrator account, tampering |
| More device triggers (D-14) | Done; each event has one | `entities.py` |
| Export | Done | `GET /api/users/<user>/export`, **Download** on "My activity" |
| A diagnostics file | Done | `pcmole diagnostics` |
| A schema for config.yaml | Done | `config.schema.json`, `pcmole schema` |
| Texts in other languages | Done: templates, and Hungarian, German, French and Spanish | `messages.py`, `messages_lang.py` |
| Smaller items (firewall note, log handlers, `max_sensors`, `check-config` in the first steps, the reason in the tray) | Done | |

Notes on the results:

- **mypy starts with easy rules.** It passes, and checks 40 of the 63 modules fully. For the other modules, `pyproject.toml` lists the kinds of findings that are off. Most of them are "this can be None" where the code knows that it is not. For the mix-ins of the orchestrator, they are attributes of the class that the mix-in belongs to. The list must become shorter.
- **Native speakers did not review the translations.** The German, French, Spanish and Hungarian texts are complete, and tests check their placeholders. A speaker of each language must read their wording. You can replace each text in `config.yaml` (`messages:`).
- **"My time" is on by default.** It listens on `127.0.0.1:47393` when a user has limits. If a different program uses the port, the service reports "degraded", as for the "My activity" page. `time_limits.my_time: false` or `my_time_port` solves this.
- **Not tested on a real PC:** stand-ins tested the parts that need administrator rights or hardware. These are the permissions of the data folder (`already_secured` against a stand-in for the Windows API) and the firewall note of the installer. They also include the new tray menu entries in a real notification area, and a database that Windows keeps locked.

The sections below are the suggestions as the review wrote them, before the work. They describe the state of PC Mole at that time.

## The first ten

| # | What | Why | Size |
|---|---|---|---|
| 1 | Tell Home Assistant when config.yaml stops to load while the service runs (D-02) | A typing error leaves the old settings in force without a sign | S |
| 2 | Show the warnings of the configuration in Home Assistant | "`daily_limit_minuts` is not a setting" is only in a log file that an administrator must open | S |
| 3 | In focus mode, close the tab, not the browser (D-01) | A new tab costs a user who does homework all open pages | S |
| 4 | Back up the database each night, and restore it when it is corrupt | The service moves a corrupt file away, and all data from Home Assistant is gone: rules, block list, limits, bonus | M |
| 5 | A watchdog for the main loop of the service | A tick that hangs (a Windows call that never returns) stops all limits, and nothing sees it | S |
| 6 | "Agent required": lock a seat whose agent stays away | Without an agent, the rules for apps, the block list and focus mode do nothing (D-06) | M |
| 7 | Run the tests on Windows in the workflow | The Windows-only tests (real sockets, signatures, the tray) run only on the computer of the owner | S |
| 8 | A linter and a type checker in the workflow | `pyflakes` finds unused and defined-again imports now; nothing checks types | S |
| 9 | Limits for numbers from the local API (D-04) | One wrong digit gives a limit of 10^300 minutes | S |
| 10 | A timed pause ("off until dinner is over") | The most frequent task that a parent does by hand two times | S |

## Safety

### Agent required (M)

The agent closes blocked programs, reads the website and applies focus mode. A user can end it again and again, and a program can stop its connection (D-06). The service sees this (`agent_killed`, `agent_silent`) and continues to count the time. But the rules have nothing to act on until a new agent is there.

Proposal: `agent.required: off | lock | logoff` (default `off`, so nothing changes). The service locks or signs out a seat without a report for a set time. This applies to a limited user with rules, blocked items or an active focus period. The time is for example two minutes, well after the restart by the watchdog. The user gets a message with the reason. The parts exist: `last_report` of the slot, `_lock_session(enforce=True)` with its fallback, and the tamper flag.

### Focus mode (S each)

- **Close the tab, not the browser**, for each browser window (D-01).
- **Do not take a website from a window title as an allowed website** (D-05). While focus mode is on, treat a domain that did not come from the address bar like `site_unknown`.
- **Tell in the example configuration** that a browser in `focus.allow_apps` allows its empty tabs. Now nothing explains why Ctrl+T ends the browser.

### Limits for the values from the local API (S)

Limit the values where the service stores them (`TimeKeeper`). The bonus minutes are ±1440 a day, the daily limits 0..1440, the weekly limits 0..10080 and the bedtime extensions 0..1440. Thus the limits apply for each caller. The entities already send nothing else.

### A minimum length for a token that the network can reach (S)

A short `api.token` on `0.0.0.0` is only a warning in the log now. A hard minimum of twelve characters (an error) costs nobody anything, because `setup-api` makes 32. A token of four letters on the network is a real risk, also with the limit on wrong tokens.

### Report who asks (S)

The event log records what changed, but not the token or the address. The `bonus`, `limit_today` and `rule_set` events can contain the level and the client address. Then, with a normal token and an admin token, "who gave Kevin two hours" has an answer.

### Keep the previous config.yaml when the local API replaces it (S)

`PUT /api/config` and the mode change replace the file. The only kept copy is "the last one that loaded", and the new file replaces it when it loads. Three previous versions (`config.yaml.1` ...) in the data folder answer "what did I change yesterday", and let you undo a bad edit.

## Reliability

### Back up the database, and restore it when it is corrupt (M)

`Store` checks the file when it opens it, and moves a corrupt file away. This is correct and tested. But the new database is empty. The usage history is gone, and also all data that a parent set from Home Assistant, which exists nowhere else. This data includes rules made or changed there, the block list, limit changes and the bonus of today. It also includes bedtime extensions, the pinned time zone and the PIN lockout.

Proposal: once a day, with the purge, run `VACUUM INTO pcmole.db.bak` (two or three copies in rotation). When the database is corrupt, try the newest backup that passes the check before an empty start. Tell which copy the service used (`recovered_from` already shows). SQLite makes the copy in one statement while the service runs.

### A watchdog for the main loop (S)

The service isolates each step of a tick against exceptions, but not against a call that *does not return*. `WTSEnumerateSessions`, `net.exe` (20 seconds), `NetUserGetInfo` and a send to an agent run on the thread of the loop. If one of them hangs, nothing counts and no limit applies. The local API continues to answer with the last state, and "degraded" never comes, because no tick ends.

Proposal: a small thread that watches the time of the last finished tick. After a few minutes without one, it writes the stacks of all threads to the log (`sys._current_frames`) and ends the process. The service manager restarts it after five seconds. The agent already protects its own loop this way (`Watchdog`).

### Account changes off the main loop (M)

A sign-in block and its removal run `net.exe` synchronously, up to 20 seconds, with the lock of the tick held. During this time, API calls also wait. A worker with a queue solves this: the tick only records the wanted state, and `_reassert_blocks` already compares it. Thus a slow domain controller or a busy SAM cannot stop the limits of all other users.

### Start without the database, not no start at all (M)

A database that does not open ends the start, and the service manager tries again without end. Examples: `OperationalError` because a backup program locks the file, or a read-only disk. In the meantime, the service can apply the limits in `config.yaml` from a store in memory, until the file opens. Home Assistant then shows "degraded" and the reason.

### A pause between ticks, whatever woke the loop (S)

See D-11. A minimum of 0.2 seconds costs nothing, and limits what a stream of commands can do.

### Report a failed reload (S)

See D-02. The parts are there: `config_problem`, the `config_invalid` event and the **Service problem** sensor. A failed `reload_config()` only has to use them.

## Speed

The review measured these times on Windows 11 with Python 3.14, in the test setup in memory with two users and three rules. A tick takes 1.8 ms, the state of a user 0.2 ms, and the entity catalog 2.2 ms. The service is far from a limit. The items below show where the service uses time or data without a need.

### Push only what changed (M)

In that setup, one state push was about 12 KB (two users), every five seconds, to each connected client. This is about 200 MB a day for each client. Home Assistant must examine all of it (143 entities there) to find the three values that changed.

Proposal: send the PC part and the part of each user only when its content changed. A hash for each part is enough. Send a full state every minute. This reduces the traffic and the work of Home Assistant by an order of magnitude. Readers that take each message as the full state of its parts continue to work.

### Write only what changed in a flush (S)

A flush writes each program and website of a day that got one second more. This is up to 300 + 300 rows for each user every 30 seconds. With a list of the *names* that changed (a set for each bucket), a flush writes only a few rows.

### The data folder at each start (S)

See D-09: two `icacls` processes for each file. One `icacls /T` for the folder solves this. A check of the owner and the inheritance before a change of an entry also solves it. On a folder with screenshots and logs, seconds become milliseconds.

### Sort the website categories once (S)

See D-10.

## Quality

### Run the service tests also on Windows (S)

`test.yml` runs `pytest` only on Ubuntu, and `build.yml` builds on Windows without the test suite. Thus the workflow never runs the Windows-only tests: the handshake over real sockets, the exclusive listeners, and the Authenticode and catalog checks through PowerShell. It also never runs the tests of junctions and hard links in the data folder, and the new tray icon test.

One more job closes this gap: `windows-latest`, `pip install -r requirements-dev.txt -r requirements-windows.txt`, `pytest -q`. Node.js is on the two images, so the page tests run on each.

### A linter and a type checker (S)

No job checks the code statically. Now `pyflakes` reports an unused import that `pcmole/service.py` defines again, and two unused imports in `pcmole/agent/tray.py`. These are harmless, but they are the type of finding that can hide a real fault.

Proposal: a fourth job with `ruff` (only the necessary rules) and `mypy` or `pyright` on `pcmole/`. The code has type annotations in all places.

### Measure the test coverage (S)

There are 1161 service tests, and nobody knows what they leave out. `pytest --cov` in the workflow, with the report as an artifact and no minimum at first, shows where the next test is useful. The probable gaps are the Windows backends, the download loop of the updater, and `winupdate`.

### Tests of the supported Python versions (S)

`pyproject.toml` says Python 3.9 and later, but the workflow tests 3.11 and 3.13. Add 3.9 (the oldest) and 3.14 (the version of the standalone version and of this PC). Or raise `requires-python` to the tested versions.

### Split `core.py` (L)

`core.py` has 4,000 lines and 150 methods in one class. It contains the tick, the control of the agents and two kinds of command dispatch. It also contains the state data, workplace mode, screenshots and the reload of the configuration. It is consistent and has good comments, but each change lands there.

Proposal: split it along the existing parts (`commands.py` for the two dispatchers, `payloads.py`, `agents.py`, `closing.py`), as mix-ins or helpers that take the orchestrator. This changes no behavior, and makes each part testable alone.

### One place for the names that the two sides use (M)

The catalog names keys of the state as text (`"weekly_details"`, `"rules.<slug>.state"`), and a different part of the code makes the state. This review found one mismatch this way (R4-14), and added a test that compares the two. Constants, or catalog entries next to the values that they read, make a mismatch impossible, not only detectable.

### Keep the facts of the documentation under test (S)

Two tests now read the documentation: each `"action"` in `docs/API.md` and `docs/HOMEASSISTANT.md` must be known to the service. The same idea can cover the setting tables and the Python versions:

- each setting in `config.example.yaml` exists, and each setting that exists is in the example;
- the Python versions in `docs/DEVELOPMENT.md` agree with the workflow (D-16).

## New features

### Configuration warnings in Home Assistant (S)

All warnings of the configuration reader go to the log. Examples: an unknown setting, a limit written as `off`, a bedtime without a wake time, a website that never matches. Collect the warnings of the last load and publish them. Use a "Configuration warnings" sensor (the number, with the texts as attributes), and also the output of `check-config`. The parent who edits the file must see "did you mean `daily_limit_minutes`?", and that parent probably never opens a log.

### `check-config --strict` (S)

Exit code 1 when the configuration has warnings. This is for persons who keep the file in a repository, or who want the installer to stop.

### A timed pause (S)

`pcmole.block` with `minutes` (or `until`) pauses the access, and the access comes back at its time. Now "paused" stays until somebody ends it. The focus timer shows how (`focus_until`): a stored end that `status()` examines.

### A page for the user (M)

Workplace mode has "My activity": a page for the person at the PC, opened from the tray. Only the session of that person can get its link. Parental mode has only the tooltip of the tray.

The same method gives a limited user "My time". It shows the time left today and this week, the bedtime, and the programs with a limit and their use. It also shows the state of a request for more time, and a button to ask. It answers "how much time do I still have?". It is also the place for the answer to "why did that close?".

### Why the service closed something (S)

When a rule closes a program or a tab, the user gets a balloon that goes away after a few seconds. Keep the last few decisions of each user ("YouTube: daily time used up, 16:42"). Show them in the tray menu and in Home Assistant, as an attribute of the *activity* sensor. This answers the question that otherwise goes to the parent.

### A schedule for the day (M)

`GET /api/users/<user>/schedule` gives today as a list of periods: the allowed hours, the bedtime with its extension, the scheduled focus periods, the time left. The same code that applies the limits calculates it. With it, a dashboard card can draw the day, and the answer to "why can he not sign in at 6:50?" is on the screen.

### Profiles by date (S)

A person or an automation changes the profiles (holiday, school day). A `profile_schedule:` in the configuration (`holiday: ["2026-12-21..2027-01-04", "sat", "sun"]`), or a documented automation that follows a Home Assistant calendar, makes the usual case automatic.

### Codes for the time without Home Assistant (M)

A grant needs Home Assistant. On a trip, or with Home Assistant down, a parent cannot give half an hour. The phone of a parent can make a one-time code (TOTP with a secret from `config.yaml`, in each authenticator app). The user types it into the tray: "+30 minutes, valid for this half hour". The service checks it without a network, and each code works once.

### Repairs in Home Assistant for problems that need a person (S)

"Service problem", "Monitored account is an administrator" and "tampering suspected" are sensors now: a person must look at them. The integration already shows *repairs* for a PC at a new address. The same for these three puts them where Home Assistant shows what needs attention, with a text that tells what to do.

### More device triggers (S)

See D-14: `pcmole_update_available`, `blocklist_changed` and `rules_changed` are events without a trigger.

### Export (S)

`GET /api/users/<user>/export?days=90` as CSV or JSON: the daily totals, and the programs and websites of each day. The data belongs to the family (or, in workplace mode, to the employee: "My activity" can get a download button). Now only a SQLite tool with administrator rights can read it.

### A diagnostics file (S)

`pcmole diagnostics`: one zip file with the configuration (without tokens, PIN and certificate key), the last log files, the health figures and the output of `selftest`. This is what you need for a problem report, in one command.

### A schema for config.yaml (M)

A JSON Schema made from the dataclasses and the lists of settings, which are now in one place (`TOP_LEVEL_KEYS`, `USER_KEYS`, `RULE_KEYS`). The example configuration gets the `yaml-language-server` comment at the top. With it, an editor completes setting names, and marks a name with a spelling error while you type. This is the same mistake that the new warning reports later.

### Texts in other languages (M)

This is already on the roadmap. The texts for the user are in four places (`timekeeper`, `rules`, `core`, the tray of the agent). A `messages:` section with about twelve templates (`{minutes}`, `{rule}`) covers translations and the own words of a family, without a translation framework.

## Smaller items

- **Firewall**: the firewall rule is only for private networks. Tell the user when the active network is public (D-13).
- **Log handlers**: `setup_logging` must close the handlers that it removes (D-15).
- **`hardware_sensors.max_sensors: -1`** must mean "no limit", or be an error. Now it drops the last sensor (D-12).
- **First command after an edit**: `README-FIRST.txt` and `docs/INSTALL.md` can name `pcmole.exe check-config` as the first command after each edit. This one command shows most of the configuration issues above.
- **The reason in the tray**: the status line of the tray can tell *why* no time is left. "Bedtime" and "Outside allowed hours" are there, but "This week's time is used up" is not: the tray shows "0 min left today".
