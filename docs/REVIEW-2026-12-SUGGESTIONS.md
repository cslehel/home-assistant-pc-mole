# Review of December 2026: suggestions

What I would do next, after the fourth full review. The defects that were found are
in [REVIEW-2026-12-ISSUES.md](REVIEW-2026-12-ISSUES.md) (`R4-..` fixed, `D-..` open);
this file is about making PC Mole faster, safer, more reliable and better to work
on, and about features it does not have.

Each item says why, where it would go, and roughly how large it is:
**S** - an hour or two, **M** - a day, **L** - several days.

## What was done with them

After the review the suggestions were gone through one by one with the owner of the
project. All but one were taken up and are done; the code, the tests and the
documentation for each are in the working tree (nothing was committed).

| Suggestion | Status | Where |
|---|---|---|
| Tell Home Assistant when config.yaml stops loading (D-02) | done | `reloading.py`: `_reload_failed`; a repair in Home Assistant |
| Configuration warnings in Home Assistant, `check-config --strict` | done | `Config.warnings`, the *Configuration warnings* sensor |
| In focus mode close the tab, not the browser (D-01); no allowed site from a window title (D-05) | done | `rules.py`, `activity.py` |
| Back up the database, restore it when it is corrupt | done | `Store.backup`, `storage.backups` |
| A watchdog for the main loop | done | `watchdog.py`, `time_limits.watchdog_seconds` |
| Agent required | done (off by default) | `agent.required`, `agentlink.py` |
| Run the tests on Windows in the workflow | done | `test.yml`: `service-windows` |
| A linter and a type checker | done; mypy starts leniently | `pyproject.toml`, `test.yml`: `lint` |
| Bounds for numbers that come through the API (D-04) | done | `timekeeper.py`, `rules.py` |
| A timed pause | done | `pcmole.block` with `minutes` / `until` |
| A minimum length for a token reachable from the network | done (12 characters; an error when the file is checked or edited - a PC that ran with a shorter one still starts after the update and reports it) | `config.py`, `hardening.load_config_or_last_good` |
| Report who is asking | done | `events.origin`, `Store.said_by` |
| Keep the previous config.yaml when the API replaces it | **not done** (not chosen) | |
| Account changes off the main loop | done | `blockworker.py` |
| Start without the database | done | `Store(fallback=True)`, `Store.reopen` |
| A pause between ticks (D-11) | done | `MIN_TICK_PAUSE` |
| Push what changed, not everything | done; the integration asks for it | `/api/ws?delta=1`, `merge_users` |
| Write only what changed in a flush | done | `Store._rows_to_write` |
| The data folder at every start (D-09) | done | `hardening.already_secured` |
| Sort the site categories once (D-10) | done | `activity.py` |
| Measure what the tests cover | done (report as an artifact, no threshold); 84 % of `pcmole/` today - least in the Windows backends: Core Audio, the launcher, the service wrapper, screen capture | `test.yml`, `[tool.coverage]` |
| Tests of the Python versions the project supports | done: `requires-python` is 3.11; 3.11, 3.13, 3.14 on Linux, 3.12 on Windows | `pyproject.toml`, `test.yml` |
| Split `core.py` | done: 4,045 lines became about 1,300, with six mix-in modules | `commands.py`, `payloads.py`, `agentlink.py`, `closing.py`, `reloading.py`, `mytime.py` |
| One place for the names both sides use | done for every name the catalog uses | `statekeys.py` |
| Keep the documentation's facts under test | done | `tests/test_review5_quality.py` |
| A page for the child | done | "My time": `mytime.py`, `webui.py` |
| Why something was closed | done | tray menu, "My time", the *activity* sensor |
| A schedule for the day | done | `GET /api/users/<user>/schedule`, `schedule.py` |
| Profiles by date | done | `profile_schedule` |
| Codes for when Home Assistant is not there | done: one secret per amount | `offline_codes`, `totp.py`, `pcmole offline-code` |
| Repairs in Home Assistant | done | service problem, administrator account, tampering |
| More device triggers (D-14) | done; every event has one | `entities.py` |
| Export | done | `GET /api/users/<user>/export`, *Download* on "My activity" |
| A diagnostics bundle | done | `pcmole diagnostics` |
| A schema for config.yaml | done | `config.schema.json`, `pcmole schema` |
| Localised messages | done: templates, and Hungarian, German, French, Spanish | `messages.py`, `messages_lang.py` |
| Smaller things (firewall note, log handlers, `max_sensors`, `check-config` in the first-steps text, the tray saying why) | done | |

What is worth knowing about how some of them turned out:

- **mypy is lenient to begin with.** It passes, and checks 40 of the 63 modules fully. For
  the others `pyproject.toml` lists which kinds of finding are switched off - mostly "this
  may be None" where the code knows it is not, and, for the mix-ins of the orchestrator,
  attributes that live on the class they are mixed into. The list is meant to get shorter.
- **The translations were written, not reviewed by native speakers.** The German, French,
  Spanish and Hungarian texts are complete and tested for placeholders; their wording
  deserves a read by somebody who speaks the language. Any text can be replaced in
  `config.yaml` (`messages:`).
- **"My time" is on by default** and listens on `127.0.0.1:47393` when anybody is limited.
  If that port is taken the service reports itself as degraded, as it does for the
  "My activity" page; `time_limits.my_time: false` or `my_time_port` settles it.
- **Not tried on a real PC:** what needs administrator rights or hardware was tested with
  stand-ins - the data folder's permissions (`already_secured` against a stand-in for the
  Windows API), the installer's firewall note, the tray's new menu entries in a real
  notification area, a database that Windows keeps locked.

The sections below are the suggestions as they were written, before any of this was done.

## The ten I would start with

| # | What | Why | Size |
|---|---|---|---|
| 1 | Tell Home Assistant when config.yaml stops loading while the service runs (D-02) | Today a typing error leaves the old settings in force without a sign | S |
| 2 | Show the configuration's warnings in Home Assistant | "`daily_limit_minuts` is not a setting" is only in a log file an administrator has to open | S |
| 3 | In focus mode close the tab, not the browser (D-01) | A new tab costs a child doing homework every open page | S |
| 4 | Back up the database every night and restore it when it is corrupt | A corrupt file is moved aside and everything set from Home Assistant is gone: rules, block list, limits, bonus | M |
| 5 | A watchdog for the service's main loop | A tick that hangs (a Windows call that never returns) stops all enforcement and nothing notices | S |
| 6 | "Agent required": lock a seat whose agent stays away | Without an agent, per-app rules, the block list and focus mode do nothing (D-06) | M |
| 7 | Run the tests on Windows in the workflow | The Windows-only tests (real sockets, signatures, the tray) run on nobody's machine but yours | S |
| 8 | A linter and a type checker in the workflow | `pyflakes` finds unused and re-defined imports today; nothing checks types | S |
| 9 | Bounds for numbers that come through the API (D-04) | One mistyped digit is a limit of 10^300 minutes | S |
| 10 | A timed pause ("off until dinner is over") | The most asked-for thing a parent does by hand twice | S |

## Safety

### Agent required  (M)

The agent is what closes a blocked program, reads the website and enforces focus
mode. A user can end it, again and again; a program can keep it from connecting
(D-06). The service notices (`agent_killed`, `agent_silent`) and falls back to
counting time, but the rules have nothing to act on until a new agent is there.

Proposal: `agent.required: off | lock | logoff` (default `off`, so nothing changes).
For a limited user who has rules, blocked items or an active focus period, a seat
that has had no report for a configurable time (say two minutes, well past the
watchdog's restart) is locked - or logged off - with a message that says why. The
pieces exist: the slot's `last_report`, `_lock_session(enforce=True)` with its
fallback, the tamper flag.

### Focus mode  (S each)

- **Close the tab, not the browser**, for any browser window (D-01).
- **Do not take a website from a window title for an allowed site** (D-05): treat a
  domain that did not come from the address bar like `site_unknown` while focus mode
  is on.
- **Say in the example configuration** that a browser in `focus.allow_apps` allows
  its empty tabs; today nothing explains why Ctrl+T ends the browser.

### Bounds for what comes through the API  (S)

Clamp bonus minutes to ±1440 a day, daily limits to 0..1440, weekly limits to
0..10080 and bedtime extensions to 0..1440 where they are stored (`TimeKeeper`),
so the limits hold whoever calls - the entities already send nothing else.

### A minimum length for a token that is reachable from the network  (S)

A short `api.token` on `0.0.0.0` is a warning in the log today. Twelve characters
as a hard minimum (an error) costs nobody anything - `setup-api` makes 32 - and a
four-letter token on the LAN is a real risk, throttling or not.

### Report who is asking  (S)

The event log records what was changed, not by which token or from which address.
With an everyday token and an admin token in use, "who gave Kevin two hours" has an
answer when the level and the client address are part of the `bonus` / `limit_today`
/ `rule_set` events.

### Keep the previous config.yaml when the API replaces it  (S)

`PUT /api/config` and the mode switch replace the file; the only copy kept is "the
last one that loaded", which the new file overwrites as soon as it loads. Keeping
the three previous versions (`config.yaml.1` ...) in the data folder makes "what did
I change yesterday" answerable and a bad edit undoable.

## Reliability

### Back up the database, restore it when it is corrupt  (M)

`Store` checks the file when it opens it and moves a corrupt one aside - right, and
tested. But the new database is empty: the usage history is gone, and so is
everything a parent set from Home Assistant, which lives nowhere else: rules made
or changed there, the block list, limit overrides, today's bonus, bedtime
extensions, the pinned time zone, the PIN lockout.

Proposal: once a day, with the purge, `VACUUM INTO pcmole.db.bak` (rotating two or
three); when the database is found corrupt, try the newest backup that passes the
check before starting empty, and say which was used (`recovered_from` is already
shown). SQLite does the copy in one statement while the service runs.

### A watchdog for the main loop  (S)

Every step of a tick is isolated against exceptions, but not against *not
returning*: `WTSEnumerateSessions`, `net.exe` (20 s), `NetUserGetInfo` and a send to
an agent run on the loop's own thread. If one of them hangs, nothing counts and
nothing is enforced, and the API keeps answering with the last state - "degraded"
is never set, because no tick finishes.

Proposal: a small thread that looks at the time of the last finished tick; after a
few minutes without one it writes the stacks of all threads to the log
(`sys._current_frames`) and ends the process, which the service manager restarts
after five seconds. The agent already protects its own loop this way (`Watchdog`).

### Account changes off the main loop  (M)

Blocking and unblocking a login runs `net.exe` synchronously, up to 20 seconds, with
the tick's lock held - during which API calls wait as well. A worker with a queue
(the tick only records what is wanted; `_reassert_blocks` already reconciles) keeps
a slow domain controller or a busy SAM from stalling the limits of everybody else.

### Start without the database rather than not at all  (M)

A database that cannot be opened (`OperationalError`: locked by a backup program,
the disk read-only) ends the start, and the service manager tries again for ever.
Limits that are in config.yaml could be enforced from an in-memory store meanwhile -
with "degraded" and the reason in Home Assistant - until the file can be opened.

### A pause between ticks whatever woke the loop  (S)

See D-11: a floor of 0.2 s costs nothing and bounds what a stream of commands can do.

### Announce a failed reload  (S)

See D-02. The pieces are there: `config_problem`, the `config_invalid` event and the
"Service problem" sensor; a failed `reload_config()` only has to use them.

## Speed

Measured here (Windows 11, Python 3.14, the in-memory test set-up with two users and
three rules): a tick takes 1.8 ms, a user's state 0.2 ms, the entity catalog 2.2 ms.
The service is far from needing anything; the items below are where time or data is
spent without need.

### Push what changed, not everything  (M)

One state push is about 12 KB (two users), every five seconds, to every connected
client: some 200 MB a day per client, and Home Assistant has to look at all of it
(143 entities here) to find the three values that changed. Sending the PC part and
each user's part only when its content changed (a hash per part is enough), with a
full state every minute, cuts the traffic and the work on the Home Assistant side
by an order of magnitude without changing the protocol for readers that take every
message as the full state of the parts it contains.

### Write only what changed in a flush  (S)

A flush writes every program and website of a day that got one second more: up to
300 + 300 rows per user every 30 seconds. Remembering the *names* that changed
(a set per bucket) makes it a handful of rows.

### The data folder at every start  (S)

See D-09: two `icacls` processes per file. One `icacls /T` for the folder, or a look
at owner and inheritance before touching an entry, turns seconds into milliseconds
on a folder with screenshots and logs.

### Sort the site categories once  (S)

See D-10.

## Quality

### Run the service tests on Windows too  (S)

`test.yml` runs `pytest` on Ubuntu only, and `build.yml` builds on Windows without
running the test suite. Everything marked Windows-only is therefore never run by
the workflow: the handshake over real sockets, the exclusive listeners, Authenticode
and catalog checks through PowerShell, junctions and hard links in the data folder,
and - new - the tray icon. One more job (`windows-latest`, `pip install -r
requirements-dev.txt -r requirements-windows.txt`, `pytest -q`) closes that.
Node.js is on both images, so the page tests run on each.

### A linter and a type checker  (S)

No job checks the code statically. `pyflakes` reports an unused import that is
re-defined in `pcmole/service.py` and two unused ones in `pcmole/agent/tray.py`
today - harmless, and exactly the kind of thing that hides a real one. `ruff` (the
rules you want, nothing more) and `mypy` or `pyright` on `pcmole/` - the code is
annotated throughout - as a fourth job.

### Measure what the tests cover  (S)

There are 1161 service tests and nobody knows what they leave out. `pytest --cov`
in the workflow, with the report as an artifact and no threshold at first, shows
where the next test is worth writing (my guess: the Windows backends, the updater's
download loop, `winupdate`).

### Tests of the Python versions the project says it supports  (S)

`pyproject.toml` says Python 3.9 and later; the workflow tests 3.11 and 3.13.
Either add 3.9 (the oldest) and 3.14 (what the standalone build and this PC use), or
raise `requires-python` to what is tested.

### Split `core.py`  (L)

4,000 lines and 150 methods in one class: the tick, the supervision of agents, the
command dispatch of two kinds, the state payloads, workplace mode, screenshots, the
configuration reload. It is consistent and well commented, and it is also where
every change lands. A split along what is already there - `commands.py` (the two
dispatchers), `payloads.py`, `agents.py`, `closing.py` - as mix-ins or helpers that
take the orchestrator would not change behaviour and would make each part testable
on its own.

### One place for the names both sides use  (M)

The catalog names keys of the state as text (`"weekly_details"`,
`"rules.<slug>.state"`); the state is built elsewhere. This review found one
mismatch that way (R4-14) and added a test that holds the two against each other.
Constants - or building the catalog entry next to the value it reads - would make
the mismatch impossible instead of detected.

### Keep the documentation's facts under test  (S)

Two tests now read the documentation: every `"action"` in `docs/API.md` and
`docs/HOMEASSISTANT.md` must be one the service knows. The same idea covers the
tables of settings (every setting named in `config.example.yaml` exists; every
setting that exists is in the example) and the Python versions in
`docs/DEVELOPMENT.md` (D-16).

## New features

### Configuration warnings in Home Assistant  (S)

Everything the configuration reader warns about - an unknown setting, a limit
written as `off`, a bedtime without a wake time, a site that can never match - goes
to the log. Collect the warnings of the last load and publish them: a
"Configuration warnings" sensor (the count, the texts as attributes), part of
`check-config`'s output as well. The parent who edits the file is the one who needs
to see "did you mean `daily_limit_minutes`?", and is the one least likely to open a
log.

### `check-config --strict`  (S)

Exit code 1 when the configuration has warnings, for whoever keeps the file in a
repository or wants the installer to stop.

### A timed pause  (S)

`pcmole.block` with `minutes` (or `until`): access is paused and comes back by
itself. Today "paused" stays until somebody remembers to end it. The focus timer
shows how (`focus_until`): a stored end, looked at in `status()`.

### A page for the child  (M)

Workplace mode has "My activity": a page for the person at the PC, opened from the
tray with a link only their own session can get. Parental mode has only the tray's
tooltip. The same mechanism gives a child "My time": what is left today and this
week, when bedtime is, which programs have a limit and how much of it is used, the
state of a request for more time - and a button to ask. It replaces "how long do I
still have?" and it is the place for the answer to "why was that closed?".

### Why something was closed  (S)

When a rule closes a program or a tab the child gets a balloon that is gone in
seconds. Keeping the last few decisions per user ("YouTube: daily time used up,
16:42") and showing them in the tray menu and in Home Assistant (an attribute of
the *activity* sensor) answers the question that otherwise goes to the parent.

### A schedule for the day  (M)

`GET /api/users/<user>/schedule`: today as a list of spans - allowed hours, bedtime
with its extension, scheduled focus windows, the time left - worked out by the same
code that enforces them. With it a dashboard card can draw the day, and the answer
to "why can he not log in at 6:50?" is on the screen.

### Profiles by date  (S)

Profiles (holiday, school day) are switched by hand or by an automation. A
`profile_schedule:` in the configuration (`holiday: ["2026-12-21..2027-01-04",
"sat", "sun"]`), or simply a documented automation that follows a Home Assistant
calendar, makes the common case need no thought.

### Codes for when Home Assistant is not there  (M)

A grant needs Home Assistant. On a trip, or with Home Assistant down, there is no
way to give half an hour. A parent's phone could make a one-time code (TOTP with a
secret from `config.yaml`, any authenticator app) that the child types into the
tray: "+30 minutes, valid for this half hour". The service checks it offline; each
code works once.

### Repairs in Home Assistant for the things that need a person  (S)

"Service problem", "Monitored account is an administrator" and "tampering suspected"
are sensors today: somebody has to look. The integration already raises *repairs*
for a PC at a new address; the same for these three puts them where Home Assistant
shows what needs attention, with a text that says what to do.

### More device triggers  (S)

See D-14: `pcmole_update_available`, `blocklist_changed` and `rules_changed` are
events without a trigger.

### Export  (S)

`GET /api/users/<user>/export?days=90` as CSV or JSON: the daily totals and the
programs and websites per day. The data is the family's (or, in workplace mode, the
employee's - "My activity" would get a download button); today it is only reachable
with a SQLite tool and administrator rights.

### A diagnostics bundle  (S)

`pcmole diagnostics`: one zip with the configuration (tokens, PIN and certificate
key taken out), the last log files, the health figures and `selftest`'s output.
What you ask for when somebody reports a problem, in one command.

### A schema for config.yaml  (M)

A JSON Schema generated from the dataclasses and the lists of settings (they are
now in one place: `TOP_LEVEL_KEYS`, `USER_KEYS`, `RULE_KEYS`). With the
`yaml-language-server` comment at the top of the example configuration, an editor
completes setting names and underlines a misspelt one while it is typed - the same
mistake the new warning reports after the fact.

### Localised messages  (M)

Already on the roadmap. The texts a child sees are in four places (`timekeeper`,
`rules`, `core`, the agent's tray); a `messages:` section with the dozen templates
(`{minutes}`, `{rule}`) covers both translation and a family's own wording without
a translation framework.

## Smaller things

- The firewall rule is for private networks only; say so when the active network is
  public (D-13).
- `setup_logging` should close the handlers it removes (D-15).
- `hardware_sensors.max_sensors: -1` should mean "no limit" or be refused; it drops
  the last sensor (D-12).
- `README-FIRST.txt` and `docs/INSTALL.md` could name `pcmole.exe check-config` as
  the first thing to run after every edit; it is the one command that would have
  shown most of the configuration issues above.
- The tray's status line could say *why* nothing is left ("Bedtime", "Outside
  allowed hours" are there; "This week's time is used up" is not - it shows
  "0 min left today").
