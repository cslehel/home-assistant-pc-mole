# Architecture

This document describes the design of the service, of the agent and of the integration. It is for developers. For the meaning of the terms, see [TERMS.md](TERMS.md).

## Processes

| Process | Runs as | Tasks |
|---|---|---|
| **Service** (`pcmole`) | LocalSystem, session 0 | The time count, the rules, the limits, the sign-in block, the PC data, the hardware sensors, Windows Update and devices, power, the local API, and the control of the agents. |
| **Agent** (one for each active seat) | The user of the session | The window in front, the idle time, the lock state, the presence signals (controller, display state, screen saver, media), the website of the browser, audio and volume, and the tray icon. On request, it also does some harmless actions: close an app or a tab, set the volume, switch the display off or on, take a screenshot. It applies no limits. |

From session 0, the service cannot see the desktop of a user. Thus it starts one agent in each active session with `CreateProcessAsUser` and the token of that session (`pcmole/launcher.py`).

The agents connect back over `127.0.0.1`. Each agent proves its identity with a one-time token that the service made for that start (`pcmole/ipc.py`). Thus a process in one session cannot act as the agent of a different session.

The authentication goes in the two directions, and the token never goes over the connection:

1. The agent sends a random value (nonce).
2. The service answers with its own nonce and an HMAC of the two values with the token.
3. The agent checks this HMAC, and only then sends its own HMAC.

Thus an agent obeys no command (`run`, `close`, `screenshot`, `lock`) from a program that took the port while the service did not hold it. It also gives that program nothing that the program can use again. The service refuses an agent of an older version, which sent the token itself. That agent ends, and the service replaces it with a current agent.

Each agent watches the service process that started it, and ends when the service ends. The agent runs the requests of the service on a command thread, never on the thread that reads the connection. Each `close` request gets a `closed` answer. The answer is `failed bad request` when the agent could not read the request.

## The main loop

`pcmole/core.py` contains the loop. The rest of the orchestrator is in mix-ins next to it: `commands.py`, `payloads.py`, `agentlink.py`, `closing.py`, `reloading.py` and `mytime.py`. `corebase.py` contains the shared parts (see [DEVELOPMENT.md](DEVELOPMENT.md#the-parts-of-the-orchestrator)).

A watchdog thread watches the current round (`watchdog.py`). If a round does not end after `time_limits.watchdog_seconds`, the watchdog ends the process, and Windows starts the service again. Sign-in blocks and their removal run on a worker thread (`blockworker.py`). The loop sends the request, and the result comes back to the loop as an item in its queue. Between the end of one round and the start of the next, there is always a short pause, whatever woke the loop.

### The steps of each tick

A tick comes every 5 seconds by default, and faster in console mode:

1. Check `config.yaml` for changes (hot reload), and process the queued commands (from the local API and the agents).
2. Read the Windows sessions (`winsessions.py`). Add the latest report of the agent of each session, and calculate its **presence** (`presence.py`: active, passive, idle or away).
3. Control the agents: start agents for new active sessions, and start ended agents again with an increasing wait. Replace an agent that still runs but sent nothing for `agent.watchdog_seconds`. End the agent of a session that ended.
4. `TimeKeeper.tick()` adds the used time of the counting sessions (with presence) to the daily, weekly, allowed-hours and bedtime limits. It gives back **actions**: warn, sign out, lock, shut down, block or unblock.
5. Do the actions: messages (through the tray of the agent or `WTSSendMessage`), sign-out, lock, shutdown and the sign-in block. Fire the events for the device triggers.
6. Add the activity to the categories (games, browsing, app, website) and to the **rules** for apps. `RuleEngine.tick()` decides if a limit, a block list entry or **focus mode** must close the current app or tab.
7. Do the **break reminders** (`wellbeing.py`). Fire the change events: signed in or out, presence away or back, focus mode started or ended.
8. At intervals, compare the wanted sign-in block with the real state of the account. If something changed it, the service corrects it.
9. Send the tray status to the agents. Send the state to the WebSocket clients of the local API.
10. Write the counters to SQLite about every 30 seconds. Delete old data each day.

### Errors in a step

Each step runs separately. If a step raises an error, the service logs and counts it, and the rest of the tick still runs. This applies above all to the time count, the limits and the flush, which runs whatever happened before.

The PC data shows `degraded` in two cases:

- three ticks in sequence with a failed step;
- a part that could not start (the agent port, the local API). The service tries each such part again every minute.
 The PC data then also gives `tick_failures`, `last_good_tick` and the details under `health`, and the service fires the `degraded` event.

### Two clocks

The service keeps two clocks separate:

- the wall clock decides the day and the hour;
- the monotonic clock answers each question of the type "did N seconds pass?". Examples: the publish intervals, the wait and the watchdog of the agents, the repeat of the sign-in block, and the check of the configuration.

Thus a change of the clock of the PC stops nothing. In a tick, the service calculates the `TimeStatus` and the state of each user once, and all steps share them. The full state goes to the WebSocket clients every `api.push_interval_seconds` (5 seconds by default). It also goes on the next tick after a parent PIN entry or a change of the "parent at home" switch. A reload of the configuration also sends it.

## Requests for more time, profiles, the weekly summary

- **Requests for more time.** The tray status tells an agent which numbers of minutes the user can ask for (`time_limits.time_requests`). The agent sends `time_request`. The service accepts one open request for each limited user, with a wait time, a daily maximum and an expiry. It shows the request in the user data (`time_request`, `time_request_minutes`) and fires `time_requested`.
- **Answers to requests.** The answer is the JSON command `time_request_answer`, or the approve and deny buttons. An approval gives more time (parent PIN) and adds bonus minutes. The user gets a message for each result, also for a refused request.
- **Profiles.** `TimeKeeper.policy_for` gives the policy with the active profile. The orchestrator supplies a `select` for each user with profiles, and the JSON command `set_profile`. Without a user, the command applies to each user with that profile. A change that gives more needs the parent PIN. The service fires `profile_changed` only when the profile really changed.
- **Shared bonus.** With `shared_budget`, the time keeper adds the bonus minutes and the bedtime extensions of the other PCs (`FleetTracker.external_extras`). The user data has the two views. `bonus_minutes` is what counts (all PCs). `bonus_local_minutes` and `bedtime_extension_local_minutes` are what this PC gave. The number entities show and set these local values, and the other PCs read them.
- **Weekly summary.** On the first tick of a new week, the service adds up the last week for each limited user from the daily counters. If the summary is missing at the start, it also does this. The summary contains the minutes of each day, the busiest day, and the top programs, games and websites. It also contains how often the time ended (the `time_up` rows of the event log) and the bonus minutes. The service stores it as a setting, publishes it as `weekly_summary` and `last_week_minutes`, and fires the `weekly_summary` event.

Sometimes the service cannot read `config.yaml` and starts with the last configuration that worked. It then reports this: `config_problem` in the PC data, `degraded`, and the `config_invalid` event. This continues until a configuration that works is in force.

## Signs of tampering

For each limited user, the service records when something looks like an attempt to go around it. It shows this in the user data (`tamper`, `tamper_reason`, `tamper_at`) and fires the `tamper` event. It keeps the flag in the database until a parent clears it (`clear_tamper`). Like a limit that a parent switches off, this needs the parent PIN.

| Reason | What the service saw |
|---|---|
| `agent_silent` | The agent runs, but sent no report for `agent.watchdog_seconds` (it hangs or is suspended). The service ends it and starts it again. |
| `agent_killed` | The agent ended more than two times in ten minutes while the session stayed active. This does not apply when the agent reported that Windows ends the session (a sign-out, also a scheduled one, or a shutdown). Then the service also starts no new agent there, for up to five minutes. |
| `report_rejected` | A report with a field of the wrong type, or with a number that is not finite. The real agent never sends such a report. |
| `clock_changed` | The wall clock and the monotonic clock moved more than a minute apart between two ticks. A long gap is sleep, and the service does not flag it. |
| `time_zone_changed` | The UTC offset of the PC changed, and the cause was not a change to or from daylight saving time in the same zone. The service remembers the offset after a restart. |

`AgentReport.from_dict` (`models.py`) checks each report. It limits the numbers, cuts text to a safe length, and dates a report by its arrival. The service limits the other messages of an agent by kind and number. It also limits the names of programs and websites that an agent can make it record, for each user and day. It books the rest as `other`.

Next to the daily totals, step 6 records the app, game and website in front for each full hour. It also records the presence state of the seat. The usage report of the last hours and the idle and away counters use this data.

The service stores the items that Home Assistant blocked as settings. It changes them into rules that always block, next to the configured rules. It stores the rules that Home Assistant made or changed in the same way, as rule definitions for each user. A rule with the name of a configured rule replaces it. The service adds the other rules. All of them get entities like a configured rule.

"Now" comes from one clock (`util.make_clock`). This is the time in `time_limits.time_zone`, or without it, in the zone of the first run of the service. The service stores that zone and keeps it (`time_zone_pinned`). Thus each day boundary, allowed-hours period and bedtime does not depend on the time zone setting of the PC. Only when the service cannot find a zone at all does it use the local time of the PC.

A separate thread (`pcmole/updater.py`) looks for new releases. On request, it downloads one, checks its checksum and code signature (`codesign.py`), and installs it.

The service receives the Windows parts as objects from outside (injection). Thus the full loop runs against fakes in memory in the test suite, on each operating system (`tests/test_orchestrator.py`).

## Workplace mode

With `mode: workplace` (see [WORKPLACE.md](WORKPLACE.md)), the configuration puts the users of `time_limits` aside (`Config.parental_users`). Thus no user has limits, and the time keeper, the rule engine and the break reminders have nothing to do. The service refuses the commands of parental control.

Step 6 then books each recorded second of a user, for each day, as `work`, `other`, `idle`, `away`, `locked` or `unknown` (`Store.add_work`, table `work_usage`). It does this only for the users for which `records()` says yes, and only in `workplace.work_hours`. The time keeper also gets only the sessions of these users.

`workplace.redact_report` removes window titles, page addresses and media titles. The agent removes them before it sends a report, and the service removes them again when a report arrives (`on_agent_report`), whatever an agent sends. The service keeps the host of the page, because it finds work websites by the host.

The **My activity** page of the employees is a second `ApiServer` (`me_only`) on `127.0.0.1:workplace.my_data_port`. The service starts, moves and stops it with the configuration (`_wire_my_data`). Its links come from `MyDataLinks`:

1. The agent sends `{"type": "my_data"}`.
2. The service makes a link for the user of the session of that agent. It never uses a name that the agent sends.
3. The service sends the link back.
4. The agent opens the link in the default browser. It does this only for plain HTTP to the loopback address and the path of the page.

The service records `mode` in the settings. On the change to workplace mode, the accounts of `time_limits` with a sign-in block can sign in again (`_check_mode`).

Home Assistant can change what counts as work and the work hours (`set_workplace`, admin level). `workplace.change_workplace` is the pure part. The service stores the result as the `workplace` setting over `config.yaml`. `Orchestrator.wp`, the section in force, combines the two. The service calculates it again only when one of them changes.

## The service applies the limits, not the agent

`TimeKeeper` and `RuleEngine` in the LocalSystem service make all time and rule decisions. The agent only *reports*, *shows*, and does small requests on the desktop of its user. It closes a process or tab of that user, sets the volume and the display power, and takes screenshots.

A user who ends the agent gets nothing. The service still counts the active time, with the idle timer of Terminal Services and `WTSSendMessage` for the warnings. It still signs the user out and blocks the sign-in.

Sometimes a window that a rule wants closed is still there half a minute later, or the agent reports that it could not close it. Then the next step follows. The service closes the full program in place of the tab, and then locks the seat (`app_close_failed`).

The service trusts what the agent *reports*, because the agent runs as the user. With `count_idle: false` or `count_away: false`, the service does not count a changed agent that reports idle time. The rules for apps see the app name that the agent reports. Where this is important, keep the defaults (idle time counts). The **parent PIN** (`pin.py`) can also protect the changes from Home Assistant that give more time.

## The user simulator relay

The user simulator (`tools/usersim`) is a test tool, not a part of the service. It runs in the session of a test account, and a client controls it over HTTP.

The relay needs the admin level, and goes off again after 8 hours. When it is on, `/api/usersim/<user>/...` sends a request to the simulator in the session of that user (`pcmole/usersim_relay.py`). The relay finds the simulator among the sockets that listen on the ports 47400-47409 in that session. It checks that the process answers `/ping` as the simulator.

The relay sends the request over 127.0.0.1 without a token. The simulator trusts the connection, because the TCP table of Windows names the process of the PC Mole service as its owner. Thus a test uses the HTTPS and the admin token of PC Mole. Neither the token nor a network port goes into the session of the user.

## The Home Assistant side

`pcmole/entities.py` defines each entity once. The local API supplies each entity as a **catalog entry** (`GET /api/entities`). The integration (`custom_components/pcmole`) uses the catalog:

- it opens the WebSocket of the local API for the state and the events, and polls over REST when the WebSocket is down;
- it makes one entity for each catalog entry (`sensor`, `binary_sensor`, `switch`, `number`, `button`, `select`, `text`, `time`, `camera`, `update`);
- it sends entity commands as the JSON `set` command;
- it fires each event as `pcmole_event`, which its device triggers use;
- it supplies the JSON commands as `pcmole.*` actions.

New catalog entries (after a reload of the configuration, or a new user) become entities at run time. The integration updates changed entries in place, and removes entries that disappeared after ten minutes.

The integration keeps the last catalog and the MAC address of the PC in the storage of Home Assistant. Thus it loads with unavailable entities while the PC is off, and it can wake the PC. Home Assistant sends the Wake-on-LAN packet itself, not through the PC. The PC announces the local API with mDNS (`pcmole/discovery.py`, `_pcmole._tcp`), so that the config flow can offer it.

## More than one PC

The PCs do not talk to each other. The integration holds the state of each PC, and `custom_components/pcmole/rollup.py` combines the states into the "All PCs" device. This is a pure function, with a small hub that listens to the coordinator of each PC.

The device and its entities belong to their own config entry. The integration makes this entry (`SOURCE_SYSTEM`) when a second PC is set up, and removes it when fewer than two PCs stay. Thus the entry of each PC contains only the device of that PC.

The same hub gives the shared budgets (`time_limits.shared_budget`) their figures. It sends each PC that reports `shared_budget` the usage of the other PCs (the `peer_usage` command). The PC keeps these figures in its `FleetTracker` (`fleet.py`).

## Performance

The service uses almost no CPU:

- psutil reads the counters without blocking (no `interval=` waits).
- The hardware sensors, the Windows Update searches and the device lists run on their own threads at slow intervals, and never block the main loop.
- The agent samples cheap Win32 calls (`GetForegroundWindow`, `GetLastInputInfo`, XInput state, `SHQueryUserNotificationState`) every 2 seconds. It receives the changes of the display state as messages, without polling. It reads the address with UI Automation only when the window in front changes.
- The statistics are approximate by design. The service never uses more CPU for more precision.

## Storage

`pcmole/store.py` uses SQLite in `C:\ProgramData\PC Mole\pcmole.db` (WAL mode). The database contains:

- the daily totals of each user, and the seconds of each app, website and rule;
- the hourly details (`usage_hourly`): the seconds of each application, game, website and presence state, kept for 14 days;
- the changes from Home Assistant: limits, bonus minutes, rollover, bedtime extensions, focus timers, claimed rewards and switches;
- the block list of each user and the rules that Home Assistant made or changed;
- the weekly limits of rules and the lockout of the parent PIN;
- an event log.

The service collects the counters in memory and writes them at intervals. It writes the settings immediately.

## Files

```
pcmole/
  __main__.py      command line (run, install, harden, check-config, init-config, pin-hash, ...)
  service.py       pywin32 service wrapper and the hardening at installation
  core.py          orchestrator: the main loop, its steps, sessions, activity, events
  commands.py      ... its commands (entity and JSON dispatchers, and what they do)
  payloads.py      ... the state it publishes, the entity catalog, the health data
  agentlink.py     ... its side of the agents: reports, messages, tray status, lock
  closing.py       ... the rule and focus decisions
  reloading.py     ... the reload of the configuration, the change of mode
  mytime.py        ... the page for the user, the codes, the export, the day schedule
  corebase.py      what these parts share: constants, small helpers
  statekeys.py     the names of the state, defined once for the catalog and for the state
  models.py        the data records (sessions, agent reports, activity), with the check of agent reports
  util.py          small helpers: time windows, clocks, names
  runtime.py       facts about the running program (standalone build or Python)
  logsetup.py      the log files of the service and the agent
  watchdog.py      ends the process when a round of the main loop does not end
  blockworker.py   sign-in blocks and their removal, off the main loop
  messages.py      the texts that a user sees, by name (messages_lang.py: hu, de, fr, es)
  schedule.py      the day of a user as a list of periods (pure logic)
  totp.py          one-time codes for more time without Home Assistant (pure logic)
  schema.py        the JSON Schema of config.yaml, from the lists of the reader
  example_config.py the text of config.example.yaml for init-config
  diagnostics.py   the zip file for a problem report (configuration without secrets, logs, health)
  timekeeper.py    daily, weekly and bedtime time count, and the limit decisions (pure logic)
  rules.py         limits for apps and websites (daily, weekly), block lists, focus mode (pure logic)
  presence.py      active, passive, idle or away, from the signals of the agent (pure logic)
  wellbeing.py     break reminders (pure logic)
  workplace.py     workplace mode: what counts as work, work hours, report redaction,
                   "My activity" links (pure logic)
  pin.py           parent PIN gate (pure logic)
  fleet.py         usage on other PCs from Home Assistant, for shared budgets (pure logic)
  activity.py      classification of games, browsing and websites (pure logic)
  store.py         SQLite storage (daily totals, hourly details, settings, events)
  updater.py       self-update from GitHub releases (check, download, verify, run the installer)
  codesign.py      code signatures of a downloaded update (read with the tools of Windows; the rules are pure logic)
  config.py        YAML schema and validation
  entities.py      Home Assistant entity definitions for the catalog (with device triggers and the camera)
  api.py           the local API: REST and WebSocket, the entity catalog, the tokens
  webui.py         the setup page, the "My activity" page and the "My time" page
  usersim_relay.py the relay of the local API to the user simulator (tools/usersim), a test tool
  discovery.py     mDNS announcement of the local API for the integration
  telemetry.py     psutil data and the top processes
  devices.py       USB devices, removable drives, printers
  winupdate.py     Windows Update status and triggers
  gpu.py           NVML and Windows performance counter backends for the GPU
  hwsensors.py     LibreHardwareMonitor backends (DLL or HTTP)
  power.py         shutdown, restart, sleep, hibernate, and Wake-on-LAN
  winsessions.py   the list and the control of Terminal Services sessions
  logonblock.py    the sign-in block (logon hours or disabled account)
  launcher.py      starts the agents in the sessions of users
  ipc.py           socket on 127.0.0.1 between service and agents (challenge and response on the token)
  hardening.py     service permissions and restart (tamper resistance), permissions of the data folder
  agent/           the agent of each session: win_activity, win_presence, coreaudio, media,
                   capture, browser_url, tray, main
custom_components/pcmole/   the Home Assistant integration
  __init__.py      setup and removal of the entries, the roll-up entry
  const.py         constants, the device trigger lists
  api.py           async client for the local API (REST and WebSocket)
  coordinator.py   state from the PC, catalog refresh, events, polling when the WebSocket is down
  entity.py        catalog entry to entity; entities at run time
  sensor.py binary_sensor.py switch.py number.py select.py text.py time.py camera.py
  button.py        the buttons, also the Wake-on-LAN button (sent by Home Assistant itself)
  update.py        the "PC Mole update" entity
  rollup.py        the "PC Mole (all PCs)" device, from the state of each PC;
                   sends the PCs with a shared budget the usage on the other PCs
  repairs.py       the repair flows (new address, different PC)
  config_flow.py   manual setup, mDNS discovery, new token, new address
  services.py      the pcmole.* actions (services.yaml, strings.json)
  device_trigger.py diagnostics.py
  brand/           the icon and the logo of the integration
tests_ha/          integration tests (pytest-homeassistant-custom-component)
```
