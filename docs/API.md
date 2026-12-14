# Local API and setup page

The local API is an HTTP server in the service, with REST and WebSocket. It is off by default. The integration connects to it (see [HOMEASSISTANT.md](HOMEASSISTANT.md)). For the meaning of the terms, see [TERMS.md](TERMS.md).

`python -m pcmole api-token` shows an `api:` section with a random token. `python -m pcmole setup-api` writes the section for you.

```yaml
api:
  enabled: true
  host: 0.0.0.0            # 127.0.0.1 = this PC only; each other address needs a token
  port: 47392
  token: paste-the-output-of-pcmole-api-token   # 12 characters or more; necessary for each write
  # read_token: a-second-long-token     # can only read; with it, reads on the PC itself also need a token
  # admin_token: a-third-long-token     # with it, only this token can change the configuration, run your own
  #                                     # commands and install a PC Mole update (see below)
  # allow_config_edit: true  # without an admin token: api.token can read and save config.yaml (default: no)
  # tls_cert: 'C:\ProgramData\PC Mole\api-cert.pem'   # HTTPS (pcmole make-cert writes the two files)
  # tls_key: 'C:\ProgramData\PC Mole\api-key.pem'
  # allowed_hosts: [gaming-pc.lan]   # more names of this PC for requests without a token (see below)
  advertise: true          # announce _pcmole._tcp on the network (mDNS), so that Home Assistant finds the PC
```

The mDNS announcement needs the `zeroconf` package (in `requirements-windows.txt`). If the local API listens only on the PC itself (loopback), the service sends no announcement.

## Setup page

Open `http://127.0.0.1:47392/` on the PC. The setup page shows:

- the users with their time left, presence and activity;
- the rules and the modes;
- quick actions: +15 minutes, pause, focus mode, sign out;
- the recent events and the PC data;
- an editor for `config.yaml`. The editor checks the YAML before it saves the file. Then the service reads the file again.

## Authentication

Send the token in one of these forms:

- `Authorization: Bearer <token>`
- `X-Token: <token>`
- `?token=<token>`

| Request | From the PC itself (loopback) | From a different computer |
|---|---|---|
| Read (`GET`) | No token, but a token if `api.read_token` is set or the PC is in workplace mode | `token` or `read_token` |
| Commands (`POST /api/command`) and screenshots | `token` | `token` |
| Admin requests (see the next list) | `admin_token`; without an admin token: `token` | the same |

The admin requests are:

- the configuration and `POST /api/reload`;
- a change of the mode and of the work settings;
- your own commands, and `launch` with a `command`;
- the installation of a PC Mole update;
- the user simulator relay: to switch it on, and each request through it.

Without `api.token`, the local API is read-only. If the API listens on an address other than loopback without a token, `config.yaml` is invalid. Each command that gives more time also needs the parent PIN, if the PC has one (the `"pin"` field). The integration needs the token: during the setup, it checks that the token can write.

### The admin level

Some requests can run programs as LocalSystem. These requests need the admin level:

- the configuration, because it contains `commands:`;
- a reload of the configuration;
- a run of one of your own commands (`{"action": "run"}`, the `cmd_...` buttons);
- the installation of a PC Mole update;
- `{"action": "launch", "command": "..."}`: a command line that the caller selects. The agents run it through the shell in each active session, also in the session of an administrator.

To start an app from `apps:` by its `name` (and with the `launch_...` buttons) is a normal control.

- **With `api.admin_token`**, only the admin token can send these requests. The admin token can also do all other requests. `api.token` then does only the normal control: limits, bonus time, pause, focus mode, power. An admin request with `api.token` gets the answer 403 `admin token required`.
- **Without `api.admin_token`**, `api.token` can do all requests. But to read and save the configuration, it also needs `api.allow_config_edit: true`. This setting is off by default. Until you set it, the editor of the setup page gets the answer 403.
- **With `api.admin_token`**, the service ignores `allow_config_edit`: the admin token gives the permission.

`admin_token` must be different from the other two tokens.

Home Assistant keeps `api.token`, and each request sends it over the network. Thus the admin token keeps the admin requests away from a person who controls Home Assistant.

`GET /api/auth` tells a client what its token can do: `{"ok": true, "writable": true, "admin": false, "config_edit": false}`. Without a valid token, the answer is 401. For the read token, `writable` is `false`.

### Wrong tokens

After 10 wrong tokens from one address in 60 seconds, the service ignores the tokens from that address for 60 seconds. During this time, a correct token must also wait.

- An HTTP request then gets the answer **429**, with a `Retry-After` header and the body `{"error": "too many wrong tokens; try again in N s"}`. `Retry-After` gives the seconds until the next attempt (at least 1).
- A WebSocket command gets `{"ok": false, "error": "...", "retry_after": N}`.

All addresses of the PC itself (`127.0.0.0/8`, `::1`) count as one address. An IPv6 address counts by its /64 prefix. This limit does not apply to reads without a token.

### HTTPS

> [!WARNING]
> **Use HTTPS if the local API is open to the network.** Without HTTPS, each request sends the token across your network as plain text.

Run `pcmole make-cert` from a prompt as administrator. The command writes a self-signed certificate and its key into the data folder. It shows the two `api:` lines and the SHA-256 fingerprint of the certificate. After a restart, the local API uses HTTPS only.

Home Assistant does not need a trusted certificate. It pins the fingerprint. The PC also announces the fingerprint with mDNS (`tls=1`, `fp=<fingerprint>`), so you type nothing for a discovered PC.

A browser shows a warning for the self-signed certificate. `make-cert --force` replaces the certificate. Then Home Assistant needs the new fingerprint.

### The read token

By default, reads from the PC itself need no token. Thus each user on the PC can read the state from `http://127.0.0.1:47392/`: who is signed in, the current app and website.

- **If this is a problem, set `api.read_token`.** Then a read on the PC also needs a token: the read token or `api.token`. Only the setup page has no token. It contains no data and asks for the token.
- **The read token can only read.** It cannot send commands, read the configuration or take screenshots.
- **The read token also works from other computers.** Use it for a dashboard or a script that only shows data. The integration continues to use `api.token`.

A change of a token needs a restart of the service.

### Limits that protect the service

- Request bodies: up to 2 MB. WebSocket messages: up to 4 MB.
- WebSocket clients: up to 32, of which up to 8 without a token. Thus programs on the PC cannot take all places.
- Connections: up to 96, of which up to 40 without a token from one address. The PC itself counts as one address.
- 16 of the 96 connections are for connections with a valid token. When the other connections are in use, a new connection must send a token with its first request in 15 seconds. Otherwise it gets the answer 503 (`Retry-After: 5`) and the service closes it.
- A connection with a valid token no longer counts as a connection without a token.
- The service closes an HTTP connection after 60 seconds without a request. The head of a request has 15 seconds in total.
- The service drops a WebSocket client that stops to read. It does not wait for it.

WebSocket frames follow RFC 6455: frames from a client must have a mask, and a ping can arrive between the fragments of a message. The service decodes the user names in paths (`/api/users/john%20doe`).

### Web pages cannot use the local API

- **WebSocket**: the service refuses a handshake with an `Origin` header from a different website (403).
- **Requests without a token**: the service answers only if the `Host` header names this PC. This is an IP address, `localhost`, the name of the PC (also `<name>.local`) or a name in `api.allowed_hosts`.
- **DNS rebinding**: a web page that points its own host name to 127.0.0.1 gets the answer 403, not the state.

Requests with a valid token do not have this check. Thus Home Assistant works with each name that your router gives the PC. `allowed_hosts` (for example `[gaming-pc.lan]`) is only for reads without a token on the PC itself, with such a name. The service reads this setting when it starts.

The service sends the setup page with `X-Frame-Options: DENY` and a Content-Security-Policy that allows only the script of the page.

The setup page (`GET /`) is available to each client that can reach the port, also from a different computer without a token. It contains no data and asks for the token. All paths under `/api` keep their rules.

The setup page keeps the token in the session storage of the browser tab. When you close the tab, the token goes away. The browser never keeps it permanently. **Forget token** removes it immediately.

### The port

The service uses the port exclusively. No other program on the PC can listen on the same port and receive the token of Home Assistant.

With `host: 127.0.0.1` (or `localhost`), the local API also listens on `[::1]`. With `0.0.0.0`, it also listens on `[::]`, and the reverse. The reason is that `localhost` can point to the two addresses. On a PC without IPv6, the service uses only the configured address. If a different program uses the port on the other address, the local API does not start.

## Endpoints

| Method | Path | Answer |
|---|---|---|
| GET | `/api/health` | `{ok, version, device, uptime_seconds, restart_needed, degraded, ...}` |
| GET | `/api/auth` | What the token can do: `{ok, writable, admin, config_edit}`. A token is always necessary. |
| GET | `/api/status` | The PC data (the `pc` part of the WebSocket state) |
| GET | `/api/users` | `{user: data}` for each known user |
| GET | `/api/users/<user>` | The data of one user (404 if the user is unknown) |
| GET | `/api/users/<user>/screenshot` | The last screenshot as `image/jpeg` or `image/png`. A token is always necessary. 404 if there is no screenshot. |
| GET | `/api/users/<user>/report?hours=10` | The [usage report](#usage-report). The default of `hours` is `activity.report_hours`. |
| GET | `/api/users/<user>/schedule` | [Today as a list of periods](#the-day-as-a-schedule): when the PC is open to the user, and why not |
| GET | `/api/users/<user>/export?days=90` | [All recorded data](#export) of the user, day by day. `format=csv` gives a file. |
| GET | `/api/entities` | The [entity catalog](#entity-catalog) |
| GET | `/api/events?n=50&user=kevin` | The recent events, the newest first. See [Events](#events). |
| POST | `/api/command` | Runs a JSON [command](#commands). The answer is `{ok, error, ...}`. |
| POST | `/api/reload` | Reads `config.yaml` again (admin) |
| GET | `/api/config` | `config.yaml` as text (admin) |
| PUT | `/api/config` | Checks, writes and reads the YAML in the body (admin) |
| GET | `/api/ws` | The [WebSocket](#websocket) |
| GET, POST | `/api/usersim`, `/api/usersim/<user>/<path>` | The [user simulator relay](#user-simulator-relay), a test tool (admin) |

### Events

`GET /api/events` gives the recent events, the newest first.

- `since=<ts>` gives only the events after that time.
- `announced=1` gives the events that the service sent to Home Assistant, in the form in which it sent them.

Each entry has `origin`: who asked for the recorded change. Examples: `"admin token from 192.168.1.20"`, `"token from ..."`, `kevin on the "My time" page`. For a change that the service made itself, `origin` is `null`.

### Entity catalog

`GET /api/entities` describes each Home Assistant entity of the PC. The integration makes its entities from this description:

```json
{
  "device": {"identifiers": ["pcmole_family_pc"], "name": "Family-PC", "model": "Windows PC", "sw_version": "0.3.0"},
  "version": "0.3.0",
  "users": {"kevin": {"name": "Kevin", "managed": true}, "dad": {"name": "dad", "managed": false}},
  "triggers": {"user": {"time_up": "ran out of time"}, "pc": {"started": "service started"}},
  "entities": [
    {"unique_id": "pcmole_family_pc_cpu_percent", "key": "cpu_percent", "platform": "sensor", "name": "CPU usage",
     "value": "cpu_percent", "unit": "%", "state_class": "measurement", "icon": "mdi:cpu-64-bit", "enabled": true, "source": "pc"},
    {"unique_id": "pcmole_family_pc_user_kevin_blocked", "key": "user_kevin_blocked", "platform": "switch",
     "name": "Kevin access paused", "value": "blocked", "command": "user_kevin_blocked", "source": "user", "user": "kevin"}
  ]
}
```

- `platform` is the Home Assistant platform: sensor, binary_sensor, switch, number, button, select, text, time, camera or update.
- `value` and `attributes` are paths with dots into the PC data (`source: pc`) or into `users[<user>]` (`source: user`).
- `command` is the key for the `set` command.
- Optional fields: `unit`, `device_class`, `state_class`, `icon`, `category` (config or diagnostic), `enabled`, `options`, `precision`, `min`, `max`, `step`, `mode` and `password`.
- `unrecorded_attributes` lists the attributes that change with almost each push: processes, sessions, idle seconds, the report of the last hours, the page title. Home Assistant keeps them out of its recorder. It records the state and the other attributes as usual.

In `unrecorded_attributes`, the names are keys of the `attributes` mapping. A list is one attribute with the name of its key, for example `history`.

An `update` entry (the **PC Mole update** entity) has these fields:

- `value`: the key of the installed version;
- `latest`, `in_progress`, `release_url` and `summary`: keys into the PC data;
- `attributes`: `pcmole_update_info`, which the entity shows as attributes;
- `title`;
- `command`: only if the PC can install the update itself (the standalone version with `updates.allow_install`).

The users in the catalog are the users in the state. These are the limited users and the users that are signed in now. With `activity.track_unmanaged_users`, they also include each user since the start of the service.

The catalog changes in these cases: the service reads the configuration again, a new user signs in, or Home Assistant makes or removes a rule. Clients read the catalog again after the events `config_reloaded`, `started`, `logged_in` and `rules_changed`.

### Commands

The body of `POST /api/command` is the same JSON that the `pcmole.command` action sends (see [HOMEASSISTANT.md](HOMEASSISTANT.md#free-form-json-commands)). Examples:

```json
{"action": "add_minutes", "user": "kevin", "minutes": 20, "pin": "1234"}
{"action": "focus", "user": "kevin", "minutes": 45, "allow": ["docs.google.com"]}
{"action": "rule_enabled", "user": "kevin", "rule": "YouTube", "enabled": false}
{"action": "rule_limit", "user": "kevin", "rule": "YouTube", "scope": "weekly", "minutes": 300}
{"action": "rule_set", "user": "kevin", "rule": "Roblox", "apps": ["RobloxPlayerBeta.exe"],
 "daily_limit_minutes": {"weekdays": 30, "weekend": 60}, "allowed_hours": "16:00-19:00"}
{"action": "rule_remove", "user": "kevin", "rule": "Roblox", "pin": "1234"}
{"action": "display", "user": "kevin", "on": false}
{"action": "peer_usage", "peers": {"den": {"name": "Den", "users": {"kevin": {"date": "2026-09-28", "used_minutes": 50}}}}}
{"action": "time_request_answer", "user": "kevin", "approve": true, "minutes": 15, "pin": "1234"}
{"action": "set_profile", "user": "kevin", "profile": "holiday", "pin": "1234"}
{"action": "block", "user": "kevin", "minutes": 45}              (a pause that ends at its time; or "until": "18:30")
{"action": "screenshot", "user": "kevin"}
{"action": "launch", "name": "Minecraft", "user": "kevin"}
{"action": "launch", "command": "notepad.exe", "user": "kevin"}   (a command line of its own: admin level)
{"action": "set", "entity": "user_kevin_limit_today", "value": 120}
```

`set` runs the command of an entity by its catalog key. The value is the value that the entity gets: `ON` or `OFF`, `PRESS`, a number or a text. Like each other command, it needs the parent PIN when it gives more time (`"pin"` in the command).

Each command answers `{"ok": true, ...}` or `{"ok": false, "error": "..."}`. If the service cannot do the command, the answer is an error. Examples:

- a wrong PIN (`wrong pin`) or no PIN (`parent pin required`);
- a power action that `config.yaml` switches off;
- `logoff`, `lock` or `notify` for a user without a session;
- an unknown user, rule, reward or scope;
- an empty `user`. An empty `user` never means "all users": to address all users, leave out the field;
- a value that is not a number (`invalid value: ...`).

Some commands add fields to the answer:

- `usage_report` gives `report`;
- `block_item` and `unblock_item` give the new `items` list;
- `focus` gives `until`;
- `screenshot` gives the request `id`;
- `rule_set` gives the stored `definition` of the rule, and `created` if the rule is new.

#### Requests for more time

`time_request_answer` answers a request for more time. The `time_request` field of the user data contains the open request: `minutes`, `at` and `expires`. An approval gives more time, so it needs the parent PIN. It adds the requested minutes as bonus minutes, or the number in `minutes`. A denial needs no PIN.

#### Profiles

`set_profile` sets one of the profiles of a user (`profiles` in the user data; `normal` means no profile). Without `user`, it applies to each limited user with that profile. A profile that allows more needs the PIN.

#### Shared budgets

The integration uses `peer_usage` to give a PC with `time_limits.shared_budget` the usage on the other PCs. The `shared_budget` field of the PC data tells the integration which PCs need it.

For each PC ID, the command contains the `date` and `used_minutes` of each user, and `history` for weekly limits. It also contains the minutes that the other PC gave: `bonus_local_minutes` and `bedtime_extension_local_minutes`. The PC adds these figures to what it knows. The figures never go down during a day. A PC or user that is not in the command keeps its last figures.

#### Pause

`block` without `minutes` or `until` pauses the access until somebody ends the pause. `until` can be:

- a time of day (`"18:30"`): today, or tomorrow if that time is past;
- a date with a time (`"2026-12-24T18:30"`);
- a timestamp.

The answer gives the end (`until`). To make a current pause shorter, you need the parent PIN, as for the end of a pause.

#### Limits of the values

The service limits the minutes in commands, whoever sends them:

- bonus minutes: up to 1440 more or 1440 fewer per day;
- a daily limit and a bedtime extension: up to 1440;
- a weekly limit: up to 10080.

The service refuses a value that is not a finite number.

### The day as a schedule

`GET /api/users/<user>/schedule` gives today as the service sees it. The service calculates it with the same data that it uses for the limits:

```json
{"user": "kevin", "managed": true, "date": "2026-12-14", "now": "2026-12-14T06:50", "profile": "normal",
 "spans": [{"from": "00:00", "to": "07:00", "kind": "bedtime", "allowed": false, "from_minute": 0, "to_minute": 420},
           {"from": "07:00", "to": "08:00", "kind": "hours", "allowed": false, ...},
           {"from": "08:00", "to": "20:00", "kind": "open", "allowed": true, ...}, ...],
 "focus": [{"from": "16:00", "to": "17:00", "source": "schedule", ...}],
 "limit_minutes": 60, "used_minutes": 0.0, "remaining_minutes": 60.0, "bedtime": "21:00", "wake": "07:00",
 "allowed_now": false, "limiting_factor": "bedtime", "next_open_at": "2026-12-14T08:00", "time_ends_at": null,
 "paused": false, "paused_until": null}
```

- `kind` is `open`, `bedtime` or `hours`. `hours` means outside the allowed hours or the sign-in hours.
- `time_ends_at` is the time when the time left ends, if the user uses the PC from now on without a break. It is `null` if no limit counts down today.

A user without a limit gets `{"managed": false, "spans": []}`.

### Export

`GET /api/users/<user>/export?days=90` gives all recorded data of the user for the last `days` days. The period includes today, and it is never longer than `storage.retention_days`. For each day, it gives the totals and the programs, games and websites with their minutes. In workplace mode, it also gives the time at work, at other programs, idle and more.

```json
{"user": "kevin", "from": "2026-09-16", "to": "2026-12-14", "mode": "parental",
 "days": [{"date": "2026-12-14", "total_minutes": 75.0, "gaming_minutes": 30.0, "browsing_minutes": 20.0,
           "apps": {"chrome": 20.0, "notepad": 25.0}, "games": {"roblox": 30.0}, "sites": {"khanacademy.org": 20.0}}]}
```

With `format=csv`, the answer is a file (`date,kind,name,minutes`). If a name starts like a spreadsheet formula, the file adds an apostrophe before it.

### Usage report

Use `GET /api/users/<user>/report?hours=10`, or the command `{"action": "usage_report", "user": "kevin", "hours": 10}`:

```json
{
  "user": "kevin", "hours": 10.0, "from": "2026-10-13T08:00", "to": "2026-10-13T18:25",
  "total_minutes": 212.5, "website_minutes": 96.0,
  "active_minutes": 190.0, "passive_minutes": 35.5, "idle_minutes": 22.0, "away_minutes": 148.0, "locked_minutes": 0.0,
  "apps": {"chrome": 120.5, "code": 61.0},
  "games": {"robloxplayerbeta": 31.0},
  "sites": {"youtube.com": 64.0, "wikipedia.org": 32.0}
}
```

- The minutes are the time in front while the user was active or passive. The report lists the most used first and leaves out entries under half a minute.
- The service keeps the usage for each full hour, for 14 days. Thus the period starts at the full hour `hours` ago (`from`). `hours` can be 1 to 336.
- Each user data contains the same report for `activity.report_hours` as `usage_recent`. The service updates it once a minute. Next to it are `idle_minutes_today`, `away_minutes_today` and `locked_minutes_today`.

### Blocked apps and websites

`{"action": "block_item", "user": "kevin", "item": "youtube.com"}` and `{"action": "unblock_item", "user": "kevin", "item": "youtube.com"}` change the block list of a user. The service applies the list like rules with `blocked: true` (see [HOMEASSISTANT.md](HOMEASSISTANT.md#block-apps-and-websites-from-home-assistant)).

- `item` is a program (`roblox`, `roblox.exe` or a full path) or a website (`youtube.com` or a full address).
- `unblock_item` also accepts `all`.
- The user data contains `blocked_count` and `blocked_details` (`items`, `apps`, `sites`).

### PC Mole update

The PC data contains these fields: `pcmole_installed_version`, `pcmole_latest_version`, `pcmole_update_available`, `pcmole_update_in_progress`, `pcmole_update_release_url`, `pcmole_update_summary` and `pcmole_update_info`.

`pcmole_update_info` contains:

- `status`: idle, checking, downloading, installing or error;
- `error`, `last_check`, `can_install`, `auto_install`, `repository` and `last_install`;
- `signature`: the result of the last signature check of a download.

The commands `pcmole_update_check` and `pcmole_update_install` start a check and the installation. They are also available as entity keys for `set`.

### WebSocket

Connect to `/api/ws`. With `api.token`, the connection can send commands. With the read token, the connection gets the state and the events, but it cannot send commands.

The service sends:

```json
{"type": "hello", "writable": true, "admin": false, "status": {...}}
{"type": "state", "pc": {...}, "users": {...}}      // every api.push_interval_seconds
{"type": "event", "ts": 1.7e9, "user": "kevin", "event": "time_up", ...}
```

The service accepts:

```json
{"type": "ping", "id": 1}                            -> {"type": "pong", "id": 1}
{"type": "status", "id": 2}                          -> {"type": "status", "pc": ..., "users": ...}
{"type": "entities", "id": 4}                        -> {"type": "entities", "device": ..., "entities": [...]}
{"type": "command", "id": 3, "action": "block", "user": "kevin", "token": "..."}
                                                     -> {"type": "result", "id": 3, "ok": true}
```

- The default `type` is `command`.
- A `token` field gives the permission for one command on a read-only connection. With the admin token, it gives the permission for one admin command on a normal connection.
- `hello.writable` tells the client if the service accepted its token for commands. `hello.admin` tells it if the token can send admin commands.
- If a command fails in the service, the answer is `{"type": "result", "ok": false, "error": ...}`. The connection stays open.
- If a client breaks the protocol, the service closes the connection with code 1002. The code is 1009 for a message that is too large, and 1013 when all places are in use.
- The service makes the `pc` part of a `state` push again at most every `telemetry.interval_seconds`.

#### Changes only

A client that connects to `/api/ws?delta=1` gets a part of the state only when that part changed since the last push to that client:

```json
{"type": "state", "partial": true, "users": {"kevin": {...}}, "users_all": ["kevin", "anna"]}
```

- `pc` is in the push when the PC part changed.
- `users` contains the users with a changed part, possibly none.
- `users_all` names all users. Thus the client can drop a user who is gone.
- The first state of a connection is full (without `partial`), and also one state each minute.
- A partial state arrives every `api.push_interval_seconds`, also when nothing changed. It tells the client that the PC is there.

Without `delta=1`, each state is full, as before.

On the test laptop on 2026-12-14 (PC Mole 0.9.2, two seats), the simulator scenario `delta_push` measured these sizes:

- a full state: 25,691 bytes;
- a partial state: 18,037 bytes and 18,525 bytes on average (two runs).

With the default push interval of 5 seconds, full states give 25,691 × 17,280 = 443,940,480 bytes (about 444 MB) each day, for each client.

Each event has a device trigger. The `triggers` part of the entity catalog lists them.

## Hot reload

The service checks `config.yaml` every 10 seconds and applies the changes immediately. This does not need the local API. The integration then reads the entity catalog again, so new users, rules or apps show immediately. The **Reload configuration** button and the `reload` command do the same.

These settings need a restart. The `restart_needed` attribute of the **Service** sensor and the answer of the reload list them:

- the `storage`, `logging` and `hardware_sensors` sections;
- `agent.enabled`, and the IPC host and port of the agent;
- `api.enabled`, `api.host`, `api.port`, `api.token`, `api.advertise` and `api.read_token`;
- `time_limits.block_method`, `device.id` and `device.name`;
- `windows_update.enabled`, `updates.enabled` and `fleet.enabled`;
- `telemetry.usb_devices`, `telemetry.printers` and `telemetry.gpu`.

If the service cannot use the file (broken YAML, a wrong value type, a number out of range), it refuses the full file. It keeps the previous configuration. The reason is in the service log, in the event log (`config_reload_failed`) and in the answer of `PUT /api/config` or `reload`.

`check-config` reports the same errors before you save. The service checks the type of each value: `tick_seconds: fast` is an error, and the service reads `port: "1883"` as a number. It also checks the ranges, for example of ports, intervals and screenshot quality.

## Workplace mode

With `mode: workplace` (see [WORKPLACE.md](WORKPLACE.md)):

- **Reads**: each read needs a token, also from the PC itself, as if `api.read_token` were set. Thus employees on the same PC cannot read the figures of each other.
- **Parental commands**: the commands of parental control get the answer `{"ok": false, "error": "... this PC is in workplace mode"}`. Examples are `add_minutes`, `block`, `focus`, `screenshot`, `set_limit`, the rule and block list commands and the PIN.
- **User data**: the user data has `work_minutes`, `other_minutes`, `work_details` and `other_details`. `activity_details` has the program and the website, but no window title and no page address. `now_playing` and `media` are empty.
- **PC data**: `mode` tells the mode in force (also in parental mode). `workplace_details` contains the work lists and hours in force. `workplace_hours` gives the hours on one line.

### set_workplace

`{"action": "set_workplace", ...}` changes what counts as work and the work hours, in place of `config.yaml`. It is an **admin** command, like `reload`. Its fields are:

- `work_apps`, `work_sites`, `work_categories`: full lists;
- `work_hours`: a mapping as in `config.yaml`, one line such as `"mon-fri 08:00-17:00; sat off"`, or `"always"`;
- `add` and `remove`: programs (`name.exe`) and websites, one at a time;
- `reset`: `true`, or a list of field names.

The answer is `{"ok": true, "changed": [...], "workplace": {...}}`. The entity commands `workplace_hours`, `workplace_add_work`, `workplace_remove_work` and `workplace_reset` do the same. They are also admin commands.

### set_mode

`{"action": "set_mode", "mode": "parental" | "workplace"}` changes the mode. It is an **admin** command, and it does not need `api.allow_config_edit`. The service changes the `mode:` line of `config.yaml` and reads the file again, as after an edit by hand.

- The answer is the answer of the reload, with `mode` and `changed`. If the mode was already in force, the answer is `{"ok": true, "mode": "workplace", "changed": false}`.
- If the service cannot change the line safely, the answer is `{"ok": false, "error": ...}`, and the service wrote nothing.
- The PC select `pcmole_mode` does the same: `{"action": "set", "entity": "pcmole_mode", "value": "workplace"}`.

## The page for the user

A second server of the service supplies the page for each user:

- in workplace mode, the **My activity** page of the employee (with `workplace.my_data`);
- in parental mode, the **My time** page of a limited user (with `time_limits.my_time`).

The server listens on `127.0.0.1:47393` (`workplace.my_data_port` or `time_limits.my_time_port`) and uses plain HTTP. It knows these requests:

| Request | Answer |
|---|---|
| `GET /me` | The page (HTML, without data) |
| `GET /api/me` with `Authorization: Bearer <link>` | The figures of the user of the link. 401 after the link expired. |
| `POST /api/me/request` (parental mode) | A request for more time |
| `POST /api/me/code` (parental mode) | A code for more time |

The service makes a link when the agent of a user asks for it (**My time** or **My activity** in the tray menu). It gives the link only to that agent. The link names no user and expires after 8 hours. All other requests on that port get the answer 404. The port needs no firewall rule, because no other computer can reach it.

### my_page_link

`{"action": "my_page_link", "user": "kevin"}` makes such a link for a client that can send commands. The answer is `{"ok": true, "url": "http://127.0.0.1:47393/me?t=...", "hours": 8}`. If the tray cannot open the page, the answer is `{"ok": false, "error": ...}`, with the reason that the tray shows. Examples: the page is off, the user has no limit, the server does not run.

The page shows no data that the local API does not give to the same token. What the page can do (ask for time, use a code from a parent) gives nothing alone. The command is for tests of the page (the simulator scenario `my_time`). The event log records it as `my_page_link`. The address opens only on the PC itself.

## User simulator relay

The user simulator ([tools/usersim](../tools/usersim/README.md)) is a test tool. It runs in the session of a test account and does what a person does there, on commands over HTTP. The relay reaches the simulator through the local API. Thus a test uses the HTTPS and the admin token of PC Mole, and the simulator needs no port of its own on the network.

The relay is **off** until you switch it on. To switch it on, use the **User simulator relay** switch in Home Assistant, or the command below. The switch is disabled until you enable it. The relay switches itself off after 8 hours. To switch it on, and to send each request through it, you need the **admin** level. To switch it off, `api.token` is enough.

```json
{"action": "usersim_relay", "on": true, "hours": 2}      (admin; hours: 8 by default, at most 72)
{"action": "usersim_relay", "on": false}
{"action": "set", "entity": "usersim_relay", "value": "ON"}
```

| Request | Answer |
|---|---|
| `GET /api/usersim` | The simulators in the sessions of this PC: `user`, `session`, `port`, `version`, and `until` of the relay |
| `GET` / `POST /api/usersim/<user>/<path>` | `<path>` (with its query string, without `token`) of the simulator in the session of `<user>`. Examples: `/api/usersim/luca/status`, `POST /api/usersim/luca/do`. |

The answer is the answer of the simulator, unchanged (JSON, or a PNG for `/screenshot`). PC Mole gives its own answer in these cases:

- 403: the relay is off, or the token is not the admin token;
- 404: the user has no session, or no simulator runs in it;
- 502: the simulator does not answer.

The relay sends requests only to `127.0.0.1`. The target is a process that listens on a simulator port (47400-47409) in the session of that user and answers `/ping` as the simulator. The relay sends no token: the simulator accepts the connection because Windows reports that it comes from the process of the PC Mole service.

- The event log records each relayed request that does something (not the reads of a client that polls) as `usersim`, for example `POST /do fake_app`.
- The event log records a change of the relay as `usersim_relay`.
- In workplace mode, the relay sends no screenshot.
- The PC data has `usersim_relay` (on or off) and `usersim_relay_details.until`.

## Administrator accounts

The `admin_account` field of the PC data is `true` if an account that PC Mole controls is in the local Administrators group. In workplace mode, these are the accounts that PC Mole records. `admin_account_details` contains `accounts` and `checked`. The service checks every 10 minutes. The `administrator` field of each user data says the same. It is `null` for an account that the service does not check: a parent, or an excluded employee.
