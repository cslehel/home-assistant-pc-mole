# PC Mole user simulator

`pcmole-usersim.exe` acts as the person at a Windows PC. It runs in the desktop session of the test account. This is the account of a limited user in parental mode, or of an employee in workplace mode. For the meaning of the terms, see [TERMS.md](../../docs/TERMS.md).

A client tells it over HTTP what to do:

- use programs and websites;
- stop all input, play sound, hold a key;
- lock the screen;
- try to go around PC Mole: end or freeze the agent, change the time zone.

The simulator also records what that person sees: a closed program or tab, a message or a message box, and the locked screen. It also records the end of the session and the display switched off. Built-in scenarios compare this timeline with the local API of PC Mole, in parental and in workplace mode.

The simulator is one file and uses only the standard library. `usersim.py` runs with each Python 3.9 or later. `build.py` makes a portable `pcmole-usersim.exe` from it: about 10 MB, with no installation and no administrator rights.

> [!WARNING]
> **Use the simulator only on test accounts, on a PC that nobody uses at that time.** It opens windows, takes the front, moves the mouse, types, and can lock the session or sign it out. Its timeline contains the window titles and messages of that session. Stop it when the test is done. It stops itself after 12 hours (`--max-hours`).

## Two ways to connect

| | Through the relay of PC Mole (recommended) | Direct (`--lan`) |
|---|---|---|
| Address | `https://<pc>:47392/api/usersim/<user>` | `http://<pc>:47400` |
| Encryption | The HTTPS of PC Mole | None: plain HTTP on the network |
| Token | The **admin token** of PC Mole | The token of the simulator (in its window) |
| Firewall | Nothing more: the port of PC Mole | `pcmole-usersim.exe firewall add` once (administrator) |
| Switched on by | The **User simulator relay** switch in Home Assistant | A start with `--lan` |

Without `--lan`, the simulator listens only on 127.0.0.1. Only this PC and the relay of PC Mole can reach it.

### How the relay works

1. PC Mole checks the admin token and that the relay is on.
2. It finds the simulator in the session of that user.
3. It sends the request on over 127.0.0.1, without a token.
4. The simulator accepts such a request only when Windows reports that the connection belongs to the process of the PC Mole service.

Thus the admin token never reaches the session of the tested user, and no other program there can act as the relay. The event log of PC Mole records each request that does something as `usersim` (not the reads of a client that polls). In workplace mode, the relay sends no screenshot.

### Switch on the relay

The relay is off until you switch it on. Use one of these methods:

- **In Home Assistant**: the **User simulator relay** switch of the PC. It is a configuration entity, disabled until you enable it (**Settings → Devices & services → PC Mole →** the PC **→ Entities**). To switch it on, the integration must use the admin token of the PC (`api.admin_token`; without one, `api.token` can do all requests). It switches itself off after 8 hours. Its `until` attribute shows when.
- **Through the local API**: `{"action": "usersim_relay", "on": true, "hours": 2}` (admin level). `"on": false` switches it off, with each token that can send commands.

## Build

```
venv\Scripts\python.exe tools\usersim\build.py      -> dist\usersim\pcmole-usersim.exe
```

## Prepare the test PC

1. Sign in as the test account.
2. Copy `pcmole-usersim.exe` to the account (Desktop, USB stick) and start it. The window shows the relay address (when the local API of PC Mole answers on that PC), and the address and token of the simulator.
3. Switch on the relay in Home Assistant (see above).
4. Optional: to see what happened across a sign-out, run `pcmole-usersim.exe autostart on` (`off` removes it).
5. For checks that read or change PC Mole, give the simulator a PC Mole token. Start it with `--pcmole-token <token>`, or send `configure pcmole_token=<token>`.

The simulator keeps its token in `%LOCALAPPDATA%\pcmole-usersim\token.txt`. The token stays the same at the next start.

For step 4, the simulator keeps the timeline in `events.jsonl`, and the timeline continues after a restart. `status` tells how the previous run ended: `stopped normally`, or `without stopping` with the last event.

For step 5, these checks need the token: time up, a pause, focus mode, the **My time** page and workplace privacy. In workplace mode, each read needs a token. The simulator keeps the token in memory only.

> [!CAUTION]
> **Give the simulator the normal token or the read token, never the admin token.** The tested user can read the token from the simulator.

### Direct access without PC Mole

1. Start the simulator with `--lan`.
2. Run `pcmole-usersim.exe firewall add` once on each PC. It asks for an administrator and opens TCP 47400-47409 on private and domain networks.

If Windows shows its own firewall prompt for the program, **Allow** also needs an administrator. If somebody cancelled the prompt and the PC is not reachable, delete the *pcmole-usersim* block rules under **Inbound rules** in Windows Defender Firewall.

### Several sessions (multiseat)

Each simulator takes the next free port, from 47400 up. The relay finds each simulator by its user. On the same PC, from a different session (fast user switching or a multiseat seat), `http://127.0.0.1:47400` with the token of the simulator also works.

## Control the simulator

The same script controls the simulator from each PC. The `call` command needs no Windows:

```
python tools/usersim/usersim.py call connect https://192.168.1.56:47392/api/usersim/luca <PC Mole admin token>
python tools/usersim/usersim.py call status
python tools/usersim/usersim.py call scenario smoke wait=true
python tools/usersim/usersim.py call fake_app name=RobloxPlayerBeta.exe title=Roblox
python tools/usersim/usersim.py call wait_for kind=process_exit id=f1 timeout=120
python tools/usersim/usersim.py call events since=40 kind=notification,dialog
python tools/usersim/usersim.py call screenshot --out shot.png scale=0.5
```

- `connect` keeps the address and the token on the PC where it runs (`%LOCALAPPDATA%\pcmole-usersim\client.json`). In place of `connect`, you can give `--url` and `--token` with each call.
- Direct access works the same way, with `http://<pc>:47400` and the token of the simulator.
- The client accepts the certificate of PC Mole without a check, as a test tool does (like `curl -k`).
- Values are JSON when they parse (`true`, `5`, `["a","b"]`, `{"used_minutes":"all"}`), and text otherwise.
- Each answer contains `seq_before` and `seq`. Give the `seq_before` of the action that started something as `since=` to `wait_for`. Thus nothing that happened between the two calls goes missing.

Over HTTP, with `Authorization: Bearer <token>`, below the relay address or below `http://<pc>:47400`:

| Request | |
|---|---|
| `GET /ping` | Is the simulator there? (Direct access needs no token.) |
| `GET /status`, `GET /help` | The state; each action and scenario with its parameters |
| `GET /events?since=N&kind=a,b&wait=30&tail=50` | The timeline (waits for new events with `wait`) |
| `GET /screenshot?scale=0.5` | A PNG of all monitors (not through the relay in workplace mode) |
| `POST /do` `{"action": "...", ...}`, `GET/POST /do/<action>` | An action |
| `POST /scenario` `{"scenario": "...", "wait": true, ...}`, `GET /scenario?id=s1` | Scenarios. `"name"` also names the scenario, unless `"scenario"` is there. A scenario with its own `name` parameter (`blocked_app`) needs `"scenario"`. |
| `GET/POST /pcmole/<path>` | The local API of PC Mole on that PC, with the configured token |

`GET https://<pc>:47392/api/usersim` (admin token, relay on) lists the simulators on that PC: user, session, port and version. A request through the relay can take up to about 10 minutes, for example a long poll or a scenario with `wait`.

## Actions

| Action | |
|---|---|
| `status`, `help`, `list`, `windows`, `processes` | What happens now |
| `activity mode=active\|off [every=10] [style=mouse\|key]` | Keep the seat active (a mouse movement of one pixel), or stop all input, so that the seat becomes idle, then away |
| `input`, `keys keys=ctrl+w`, `type text=...`, `hold_key key=shift seconds=30`, `release_keys` | Input |
| `fake_app name=X.exe [title=] [fullscreen] [audio] [background] [dir=steamapps/common/G] [ignore_close]` | A stand-in program with any name: a copy of the simulator, so that PC Mole sees that program name, window title, full screen and sound |
| `launch command=...`, `open_url url=... [browser=edge\|chrome\|firefox\|brave\|default] [private]` | Real programs and websites (a new browser window) |
| `focus id=`, `set_title id= title=`, `close id=\|all [how=kill]` | Windows that the simulator started |
| `audio play=true [volume=0.05]` | Sound from the simulator itself |
| `lock`, `logoff confirm=true` | Like the user does. **A person must unlock the seat.** |
| `kill_agent`, `suspend_agent seconds=90`, `timezone set="..." \| restore=true` | Tampering, as a user can try |
| `wait seconds=`, `wait_for kind=... [id=] [text~=...] [since=] [timeout=]` | Wait for something |
| `me [fields=...]`, `pcmole path=/api/... [method=POST body={...}]`, `configure ...` | PC Mole from this seat |
| `sign_in_hours_finish [pin=]` | After a `sign_in_hours` run, when the sign-out ended the run: put back the sign-in hours if that failed, and record what PC Mole logged. The simulator does this itself at its start and when it gets a token. |
| `screenshot`, `scenario`, `scenario_result`, `scenario_cancel`, `exit confirm=true` | |

`wait_for` checks each field that you give:

- `field=value`: equal. Text ignores case. A list means "one of these".
- `field~=text`: contains.
- `field>=n` and `field<=n`: compare numbers. The operator is strict: `exit_code>=10` is the key `exit_code>` with the value 10.

## The timeline

| Event | Meaning |
|---|---|
| `foreground`, `foreground_title` | The window in front changed (program, title, `tracked` ID) |
| `launched`, `process_exit` | A program that the simulator started ended: `exit_code`, `meaning`, `killed_by_pcmole` (exit code 15 is the terminate of psutil, the way the agent of PC Mole ends a program), `by_simulator` |
| `window_closed`, `title_changed` | A tracked window closed or changed its title. For browsers, `page_changed`: a tab that Ctrl+W closed shows as a page that left the window. |
| `app_event` | What a stand-in program received: `wm_close`, `key` (with `ctrl_w`), `queryendsession` |
| `notification` | A toast or a tray balloon (the warnings of PC Mole): `title`, `text`, `tray_balloon` |
| `dialog`, `dialog_closed` | A message box: `process`, `title`, `text`, `from_pcmole` |
| `session` | `lock`, `unlock`, `console_disconnect`, `remote_connect`, ... |
| `session_ending`, `session_end` | Windows ends the session (sign-out, shutdown). These are the last events before the simulator stops. |
| `display`, `power` | Display `on`, `off` or `dimmed` (the display command of PC Mole), sleep and resume |
| `agent_started`, `agent_exited`, `agent_killed`, `agent_suspended` | The agent of PC Mole in this session |
| `human_input` | Input that the simulator did not make. A person uses the PC, PC Mole pressed a key, or PC Mole woke the display. |
| `action`, `action_failed`, `scenario_*`, `error`, `started`, `stopped` | The simulator itself |
| `sign_in_hours_restored`, `sign_in_hours_restore_failed`, `sign_in_hours_pending`, `sign_in_hours_result` | After a `sign_in_hours` run that a sign-out ended: the sign-in hours were put back (or why not yet), and what the event log of PC Mole says (`pcmole.signed_out`, `pcmole.locked`) |

## Scenarios

Each scenario gives checks (`pass`, `FAIL`, `warn`, `skip`) with details, notes and data.

- With `wait=true`, the answer comes when the scenario is done.
- For a scenario that takes more than a few minutes, start it without `wait`. Then ask `result s1 wait=500`, and repeat until `state` is not `running`.
- At its end, a scenario closes what it started. `keep=true` keeps it.
- If somebody used the PC during the scenario, a `warn` tells you. Then presence, the time count and the window in front can be wrong.

| Scenario | Mode | Checks |
|---|---|---|
| `smoke` | both | The session, the agent and the local API of PC Mole, the health of the service (degraded, a part that did not start, the database, the warnings about `config.yaml`), this user in the state of PC Mole, presence becomes active, PC Mole sees the program in front |
| `classify [items=[...]] [seconds=8]` | both | What PC Mole makes of a game by name, by window title and in full screen, of a normal program, of a full-screen media player and of a website (activity, app, domain, `work` in workplace mode) |
| `measure seconds=120 [app=\|url=] [input=active\|none] [audio] [expect={...}]` | both | How PC Mole counts a period of use: the change of each counter next to the minutes that passed. `expect` for each counter: `all`, `-all`, `none` or minutes; `a+b` adds counters. Default: `used_minutes` all (parental), `work_minutes+other_minutes` all (workplace). |
| `presence [phases=active,idle,passive,away,back]` | both | Presence follows the seat: idle after `activity.idle_seconds`, passive with sound (skipped on a muted seat), away later (about 12 minutes; do not touch the PC) |
| `blocked_app name=X.exe [expect=closed\|open] [timeout=90]` | parental (`open` in workplace) | PC Mole ends the program (exit code 15), `app_close` in the event log of PC Mole, the reason in the state of the user (`activity_details.closed`: what the tray and **My time** show), what the user was told |
| `blocked_site url=... [hold_shift] [private] [browser=]` | parental | The tab or window closes (or the seat locks), the reason is in the state of the user. With `hold_shift=true` (Shift down before the page opens; in Firefox, after its window is there), PC Mole must close the browser or lock, not send Ctrl+W. A closure before Shift was down is a `skip`. A tab closed before PC Mole read its address can be in the state under the name of the browser. |
| `time_up [minutes=2] [timeout=600] [pin=]` | parental, token | Sets the limit of today so that `minutes` are left. Records each warning and the end (lock, sign-out, program closed). Puts the limit back. |
| `tamper_agent how=kill [times=3] \| how=suspend [seconds=150]` | parental | A new agent starts; PC Mole flags tampering (`agent_killed`, `agent_silent`). The flag stays until a parent clears it (`clear_tamper`). |
| `security` | both | The account is no administrator and has no risky privileges. The data folder and the configuration of PC Mole are closed to it. The account cannot stop or change the service, cannot end its process, and cannot write to the program folder. Commands need a token. The page for the user (**My time**, **My activity**) is loopback-only and gives nothing without a link. |
| `workplace_privacy [dwell=20]` | workplace, token | A window title and a page address with a random marker never reach the local API of PC Mole (status, users, report, events, catalog). PC Mole refuses reads without a token, and screenshots. |
| `multiseat [lock=false]` | both | A seat of ASTER or Hydra Multi-Seat: what Windows says about the sessions from this seat (station, state, the flag file and service of Hydra), next to what PC Mole makes of them. This includes the multiseat software that PC Mole found, this session as a seat in use, its agent, and the input and program in front of this seat alone, and each other seat. `lock=true` (token) also asks PC Mole to lock the seat. |
| `sign_in_hours [minutes=2] [closed=3] [timeout=300] [pin=]` | parental, token | The end of the sign-in hours: sign-in closes today from `minutes` from now, for `closed` minutes (only shorter hours: no PIN). The state counts down, the day schedule shows the closed period, the user gets a warning, and the session ends with a **sign-out, not a lock**, whatever the `action` of the user is. The sign-out ends the simulator: when Windows ends the session, the simulator records how, and puts the hours back (`pin=` with a parent PIN). After `closed` minutes, sign-in is open again in each case. At its next start with a token, the simulator finishes (`sign_in_hours_result`). |
| `pause [minutes=2] [pin=]` | parental, token | A pause that ends at its time: the state and the day schedule show the end, the user gets a message, the event log records who asked, and the pause ends at its time without help |
| `my_time [secret=] [request=false] [pin=]` | parental, token | The **My time** page: only on 127.0.0.1, nothing without a link, the figures of the link owner are the figures of the state of PC Mole, the reasons for what PC Mole closed, the download. With `secret=` (the base32 secret of one amount of `time_limits.offline_codes`): the simulator types a code, PC Mole accepts it once, refuses it the second time, and the simulator takes the bonus back. |
| `reports [days=7]` | both | `GET /api/users/<user>/schedule` (periods that cover the day; the period of this minute agrees with the open state of the PC; the figures of the state) and `GET /api/users/<user>/export` as JSON and CSV (the total of today is the total of the state) |
| `focus [minutes=10] [app=] [allowed=] [allow_site=] [url=] [pin=]` | parental, token | Focus mode from the seat: PC Mole closes a program that is not allowed, and the state says why. An allowed program stays. A new tab next to an allowed page costs the tab, not the browser. PC Mole closes a website that is not allowed; if it closed the page before it read the address, the state can name the browser. The simulator ends focus mode again. The focus period allows the simulator itself (with a parent PIN, only with `pin=`). |
| `agent_required [timeout=300]` | parental | `agent.required`: the simulator ends each agent that starts in this session until PC Mole locks the seat (or signs it out). It looks for the `agent_required` event and the message to the user. It leaves a tamper flag and a locked seat. |
| `bounds [pin=]` | parental, token | PC Mole limits the minutes from the local API where it stores them (a bonus of a thousand million minutes is at most one day, in the two directions). It refuses values that are not numbers, and a pause or focus period that long. The event log records who asked (`origin`). The simulator puts the bonus of today back. |
| `delta_push [seconds=70]` | both | Changes only (`/api/ws?delta=1`, what Home Assistant asks for): the first state is full and the next ones partial. A state also arrives when nothing changed. The part of the user arrives when the program in front changes. A full state comes about once a minute, and the state made from the parts is the state that the local API supplies. |
| `soak [minutes=60] [use_seconds=240] [rest_seconds=0] [apps=[...]] [sample_seconds=30]` | both | A long run (up to 12 hours) of normal use. The simulator asks PC Mole twice a minute how it is. The local API answered each time, the service was never degraded and did not restart, and no round of its main loop failed or stopped. The agent of the seat stayed the same, PC Mole saw the program in front, no counter went back, and the counted time is the used time. The scenario ends early when the seat locks or the time ends, and tells you. |

## Recipes

**Parental mode** (account of a limited user, PC Mole token for `time_up`):

```
call scenario smoke wait=true
call scenario security wait=true
call scenario classify wait=true
call scenario measure seconds=180 app=usersim-homework.exe wait=true
call scenario blocked_app name=<a program that a rule blocks> wait=true
call scenario blocked_site url=<a blocked website> wait=true
call scenario blocked_site url=<a blocked website> hold_shift=true wait=true
call scenario tamper_agent how=kill times=3 wait=true          (leaves a tamper flag)
call scenario time_up minutes=2 wait=true                      (can lock or sign out the session)
call scenario presence                                         (about 12 minutes: then result s<N> wait=500)
```

**The features of PC Mole 0.8.0** (account of a limited user, a token that can send commands):

```
call scenario reports wait=true
call scenario bounds wait=true                                 (pin=<parent PIN> when a grant needs it)
call scenario delta_push wait=true
call scenario my_time wait=true
call scenario my_time secret=<base32 secret of one amount> wait=true     (time_limits.offline_codes)
call scenario focus wait=true url=<a website that focus mode does not allow>
call scenario pause minutes=2 wait=true                        (the seat can lock after the minute of grace)
call scenario agent_required                                   (agent.required: lock; ends with a locked seat)
```

**Sign-in hours** (account of a limited user whose `action` is `lock`, a token that can send commands):

```
call scenario sign_in_hours minutes=2 closed=3 wait=true       (signs out the session: no answer comes back)
  ... sign in again after the closed minutes, start the simulator (autostart on helps), give it the token:
call configure pcmole_token=<token>                            (puts the hours back if necessary, reads the log of PC Mole)
call events kind=scenario_check,session_end,sign_in_hours_restored,sign_in_hours_restore_failed,sign_in_hours_result
```

The checks of the run are in the timeline (`scenario_check`). `sign_in_hours_result` tells what PC Mole logged: `signed_out` (a sign-out for the sign-in hours) or `locked` (a lock in its place).

- **With a parent PIN**, give it as `pin=`: to put the hours back makes them longer.
- **If the simulator could not put the hours back**, the closed minutes stay on that day of the week. Run `call do sign_in_hours_finish pin=<PIN>` or `pcmole.clear_overrides`.

The simulator calculates the code for `secret=` itself, as the authenticator app of a parent does. It does not keep the secret, and the secret is in no result.

**A long run** (each mode; give the account enough time, or the run ends when the time ends):

```
call scenario soak minutes=180                                 (answers immediately with the ID of the run, e.g. s3)
call result s3 wait=500                                        (repeat until state is not "running")
call scenario soak minutes=480 rest_seconds=300                (with five minutes without input after each program)
```

**Multiseat (ASTER, Hydra Multi-Seat).** Start one simulator on each seat, also on the first seat. Each simulator takes the next free port, and the relay finds each one by its user. Then, for the user of each seat:

```
call connect https://<pc>:47392/api/usersim/<user of the seat> <PC Mole admin token>
call scenario multiseat wait=true                              (lock=true also locks the seat: a person unlocks it)
call scenario smoke wait=true
call scenario measure seconds=180 app=usersim-homework.exe wait=true      (on two seats at the same time: each counts its own)
call scenario blocked_app name=<a program that a rule blocks> wait=true
call scenario time_up minutes=2 wait=true                      (the lock of a seat, or what multiseat.lock_fallback does in its place)
```

`multiseat` shows what Windows reports from the seat (`data.windows_sessions`, `data.hydra`) and what PC Mole made of it (`data.pcmole`). When PC Mole does not take a seat for a seat, a problem report needs these two parts.

Windows lists an additional seat as *disconnected*. PC Mole must show it as `active` with `seat: hydra` (or `aster`), with an agent. The `multiseat` attribute of the **Service** sensor must name the software.

**Workplace mode** (account of an employee, PC Mole token):

```
call configure pcmole_token=<token>
call scenario smoke wait=true
call scenario workplace_privacy wait=true
call scenario security wait=true
call scenario measure seconds=180 app=excel.exe wait=true expect={"work_minutes":"all","other_minutes":"none"}
call scenario measure seconds=180 app=spotify.exe wait=true expect={"other_minutes":"all","work_minutes":"none"}
call scenario measure seconds=180 url=https://github.com wait=true expect={"work_minutes":"all"}
call scenario blocked_app name=<a program that parental rules block> expect=open wait=true
call scenario measure seconds=300 input=none wait=true expect={"work_details.idle_minutes":3,"other_minutes":2}
                                                               (idle only after activity.idle_seconds: 120 s by default)
```

## Limits

- **Unlock and sign-in**: the simulator cannot unlock the screen or sign in again. After `lock`, a lock by PC Mole, or a sign-out, a person must do it.
- **Windows of administrators**: a window in front that runs as administrator keeps the front. Some vendor tools do this, for example the on-screen display of a laptop, also without a visible window. Windows then drops the input of the simulator to it, and does not let the simulator bring a different window to the front. `input` and `activity` then give `ok: false` or `input_ok: false` and the reason, and focus results give `why_not_focused`. A person must click a different window once.
- **Messages**: the simulator reads the messages from the notification database of Windows (`%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db`). With *Do not disturb* on, Windows possibly does not show them, but it still records them.
- **Browsers**: `open_url` needs a browser that opens a window without a question. Start a newly installed browser once by hand. The simulator judges tabs by the window title, so leave the test window to the simulator. The scenarios use Edge, unless `browser=` names a different browser (`chrome`, `firefox`, `brave`, `default`). Where that browser is not installed, the scenario gives `skip` for the parts that need it.
- **Stand-in programs**: they are copies of the simulator under other names in `%LOCALAPPDATA%\pcmole-usersim\apps`. An antivirus program can scan or block them. An exclusion for that folder helps (see [docs/ANTIVIRUS.md](../../docs/ANTIVIRUS.md)).
- **Expectations**: the expectations of the scenarios are the defaults of PC Mole. Where the configuration is different, read the details: a `warn` is a question, not always a fault.
- **Language**: the simulator records the messages as PC Mole showed them, in the language of PC Mole (`language:`). No scenario depends on their wording.
- **What the simulator cannot see**: some parts of 0.8.0 are not visible from a seat. These are the repairs and the **Configuration warnings** sensor in Home Assistant, and the daily backup of the database and its restore. They also include the watchdog of the main loop and the command line tools (`diagnostics`, `schema`, `check-config --strict`). The test suite covers them. `smoke` and `soak` report what the service says about itself (degraded, the database, restarts).
- **Older versions**: a scenario can need a feature that an older PC Mole does not have. Then the scenario tells you so (`skip`).
