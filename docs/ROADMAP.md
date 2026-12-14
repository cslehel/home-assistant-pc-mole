# Roadmap and ideas

All items of the first roadmap are done. This list shows where each feature is in the code. The open items at the end are ideas for later. For the meaning of the terms, see [TERMS.md](TERMS.md).

## Time and rules

- [x] Weekly limits and the rollover of unused minutes: `weekly_limit_minutes`, `rollover_max_minutes` (`timekeeper.py`). In Home Assistant: the `weekly limit` number, and the `time used this week` and `rolled-over minutes` sensors.
- [x] Daily limits and block lists for apps and websites: `rules:` for each user, or for all users under `time_limits` (`rules.py`). Each rule has a sensor, a switch and a "limit today" number. The agent closes the app or the tab.
- [x] Focus mode (only an allowed list for a period): `focus:` for each user. The `focus mode` switch, the `focus duration` number, and an optional `schedule`. Focus time can be free of the time limit.
- [x] A separate bedtime schedule, which extends while a parent is at home: `bedtime`, `wake_time`, `bedtime_parent_extension_minutes`. In Home Assistant: the `Parent at home` switch, the `bedtime extension` number and the `+30 min` button.
- [x] Minutes that a user earns (a task done gives bonus minutes): `rewards:` buttons with a daily maximum. Also the `add minutes` number and the `earn` JSON command.
- [x] A parent PIN before Home Assistant gives time: `parent_pin`, `parent_pin_sha256` (`pin.py`). The password text entity, the `Parent PIN unlocked` sensor, `"pin"` in JSON commands, and a lockout.
- [x] Sign-in hours (0.9.0): `sign_in_hours` for each user. Outside them, the user cannot sign in. At their end, the service signs the user out. The `sign-in from` and `sign-out at` time entities and `pcmole.set_sign_in_hours`.

## Presence and wellbeing

- [x] Break reminders (20-20-20) as tray balloons: `breaks:` (`wellbeing.py`). The `break reminders` switch, the `continuous screen time` sensor and the `break_due` trigger.
- [x] A monitor in sleep counts as idle for a seat, and more: see [PRESENCE.md](PRESENCE.md) (`presence.py`, `agent/win_presence.py`). Controller input, display state, screen saver, the presence state of Windows, full-screen D3D, media that keeps the display on, and media that plays.

## PC data and control

- [x] A sensor for the top processes by CPU and memory: `telemetry.top_processes: N`.
- [x] Media that plays, USB devices and printer status: `activity.now_playing` (`agent/media.py`), `telemetry.usb_devices`, `telemetry.printers` (`devices.py`).
- [x] Screenshots on request, for parents only: `screenshots:`. A button and a `camera` entity for each limited user, with the parent PIN and a message to the user. The service never takes screenshots of parents (`agent/capture.py`).
- [x] The status of Windows Update and of a pending restart, and installations on request: `windows_update:` (`winupdate.py`). The `Check for updates` and `Install updates` buttons.
- [x] Volume and mute as Home Assistant `number` and `switch`: `agent.volume_control` (`agent/coreaudio.py`).
- [x] Apps started and closed from Home Assistant: `apps:` (buttons, and the `launch` and `close_app` JSON commands).

## Integration and reliability

- [x] Device triggers ("user ran out of time") for each user and the PC (`USER_TRIGGERS` and `PC_TRIGGERS` in `entities.py`, `device_trigger.py` of the integration).
- [x] The local REST and WebSocket API: `api:` (`api.py`; see [API.md](API.md)).
- [x] Hot reload of `config.yaml` and a small setup page. The service watches `config.yaml`. The `Reload configuration` button and the `reload` command do the same. The local API supplies the page at `http://127.0.0.1:47392/`.
- [x] A dashboard for more PCs: the virtual "PC Mole (all PCs)" device with the totals of each user on all PCs. `time_limits.shared_budget` gives one limit on all PCs.
- [x] The integration (`custom_components/pcmole`): installation from the Marketplace or HACS, and setup in the user interface with mDNS discovery. Entities from the catalog of the PC (`GET /api/entities`), `pcmole.*` actions, device triggers and `pcmole_event`. The tests run against the newest and the oldest supported release of Home Assistant.

## Added after the first release

- [x] Block apps and websites from Home Assistant: a block list for each user (`block app or website` and `unblock app or website` text entities, `pcmole.block_item`, `pcmole.unblock_item`).
- [x] A usage report: the apps, games and websites of the last N hours (`activity.report_hours`; hourly details in `store.py`; a sensor, an action and `GET /api/users/<user>/report`).
- [x] Idle time and away time: the `idle time today` and `away time today` sensors, and the presence minutes in the usage report.
- [x] Updates of PC Mole from Home Assistant, by hand or automatically: `updates:` (`updater.py`; the `update` entity).
- [x] A Wake-on-LAN button in the integration, which works while the PC is off.
- [x] Media information from the media controls of Windows in the standalone version, also from browser tabs in the background.
- [x] Icons for the executables and the integration (`packaging/make_icon.py`).
- [x] Day boundaries that do not depend on the time zone setting of the PC: `time_limits.time_zone` (`util.make_clock`). It needs the `tzdata` package, which the standalone version includes.
- [x] Full rules (limits, allowed hours) from Home Assistant, not only the block list: `pcmole.set_rule`, `pcmole.remove_rule`, and the `rule_set` and `rule_remove` JSON commands. A change that allows more needs the parent PIN (`rules.rule_loosens`).
- [x] A check of the code signature of a downloaded update: `codesign.py`. The same publisher as the installed copy, and a signed catalog of each file (`updates.require_signature`, `updates.trusted_signers`).
- [x] A token for reads of the local API on the PC itself: `api.read_token`. It can only read, and it ends the reads without a token on the PC.
- [x] Weekly limits for each rule: `weekly_limit_minutes` on a rule (`rules.py`). The `<rule> weekly limit` number and the `<rule> remaining this week` sensor.
- [x] The "All PCs" roll-up, calculated in the integration (`custom_components/pcmole/rollup.py`).
- [x] The display power of each seat: a `display` switch for each user, and `pcmole.display` (`set_display_power` in `agent/win_activity.py`).
- [x] Shared budgets across PCs through the integration. Home Assistant sends each PC the usage on the other PCs (`rollup.py`, the `peer_usage` command, `fleet.update_peers`).
- [x] A signature on the installer script of a signed update, with the same check as the executables (`codesign.py`, the build workflow). The signed catalog stays necessary, because PC Mole cannot sign the bundled Python runtime.
- [x] Requests for more time from the tray icon, with the answer from Home Assistant: `time_limits.time_requests` (`agent/tray.py`). `pcmole.answer_time_request` and the `time_requested` trigger.
- [x] Profiles (holiday, school day): `time_limits.profiles` and `profiles` for each user (`timekeeper.py`). A `profile` select and `pcmole.set_profile`.
- [x] A weekly summary for each user: the `time last week` sensor and the `weekly_summary` trigger (`store.summary_range`).
- [x] Bonus minutes and bedtime extensions for all PCs with a shared budget (`fleet.external_extras`).
- [x] Tamper warnings: an agent that a user ended or that stopped, false reports, and changes of the clock or the time zone.
- [x] Health sensors of the service: failed steps of the tick.
- [x] Limits and rules for Store apps (`agent/win_activity.py`).
- [x] Warnings that show above a full-screen game (`agent/main.py`).
- [x] Events from the time without Home Assistant come later, with `replayed: true`. Repairs for a PC at a new address, and for a different PC that answers (`custom_components/pcmole`).
- [x] HTTPS for the local API with a pinned certificate, and an admin token (`api.py`).
- [x] A build with pinned hashes, and an update that goes back to the previous version after a failure (`packaging/install.ps1`).

## Added with the fourth review (0.8.0)

- [x] A pause that ends at its time (`pcmole.block` with `minutes` or `until`).
- [x] Profiles by date (`profile_schedule`).
- [x] "My time": a page for the limited user, opened from the tray icon.
- [x] "Why was it closed?" in the tray, on the page and in Home Assistant.
- [x] Codes for more time when Home Assistant is not available (`offline_codes`).
- [x] Texts in other languages: `language:` (hu, de, fr, es) and `messages:`.
- [x] `agent.required`: the service locks or signs out a seat whose agent stays away.
- [x] The day as a schedule (`GET /api/users/<user>/schedule`), and an export.
- [x] Configuration warnings in Home Assistant, `check-config --strict`, a JSON Schema for `config.yaml`, and `pcmole diagnostics`.
- [x] Repairs in Home Assistant for a service problem, an administrator account and possible tampering. A device trigger for each event.
- [x] Backups of the database with restore, a start without the database, a watchdog for the main loop, and account changes off the loop.
- [x] States with only the changes (`/api/ws?delta=1`).

## Added in 0.9

- [x] Sign-in hours for each limited user (0.9.0).
- [x] A sign-out of a session is no tamper warning (0.9.0).
- [x] Tests with the user simulator on a real PC with Hydra Multi-Seat (0.9.0 to 0.9.2).
- [x] A locked Hydra seat stays signed in (0.9.1).
- [x] The data folder removes access that Windows Explorer gave to an account by name (0.9.1).
- [x] No "login unblocked" event at each start of the service, and an uninstallation that opens the sign-in of each blocked account (0.9.2).

## Ideas for later

- [ ] Block websites with a browser extension, in place of a tab closure.
- [ ] A dashboard card that draws the day from the schedule endpoint.
- [ ] Keep the previous versions of `config.yaml` when the local API replaces the file.
- [ ] Send only the changed fields of the PC data with `delta=1`. The PC part goes as a whole now. On the test laptop on 2026-12-14, a partial state was still 18,037 to 18,525 bytes on average. A full state was 25,691 bytes.

## Contributions

Contributions are welcome. The parts with pure logic (`timekeeper`, `rules`, `presence`, `wellbeing`, `fleet`, `entities`) are easy to extend, with tests that run on each operating system.
