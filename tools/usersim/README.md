# PC Mole user simulator

`pcmole-usersim.exe` is a stand-in for the person at a Windows PC. It runs in the
desktop session of the account under test: a child's account in parental mode,
an employee's account in workplace mode. Over HTTP it is told what to do: use
programs and websites, stop touching the keyboard, play sound, hold a key,
lock the screen, or try to get around PC Mole (kill or freeze the agent, change
the time zone).

It also records what that person would experience: a program or tab closed, a
notification or message box, the screen locked, the session ending, the
display switched off. Built-in scenarios compare that timeline with what PC
Link's own API says, in parental and in workplace mode.

It is one file, standard library only: `usersim.py` runs with any Python 3.9+,
and `build.py` turns it into a portable `pcmole-usersim.exe` (about 10 MB, no
install, no admin rights).

> [!WARNING]
> Use it on **test accounts**, on a PC nobody is using at the time. It opens
> windows, takes the foreground, moves the mouse, types and can lock or log off
> the session. Its timeline holds the window titles and notifications of that
> session. Stop it when the test is done (it stops by itself after 12 hours).

## Two ways in

| | Through PC Mole's relay (recommended) | Direct (`--lan`) |
|---|---|---|
| Address | `https://<pc>:47392/api/usersim/<user>` | `http://<pc>:47400` |
| Encryption | PC Mole's HTTPS | none: plain HTTP on the network |
| Token | PC Mole's **admin token** | the simulator's own (shown in its window) |
| Firewall | nothing more: PC Mole's port | `pcmole-usersim.exe firewall add` once (administrator) |
| Switched on by | the *User simulator relay* switch in Home Assistant | starting it with `--lan` |

Without `--lan` the simulator listens on 127.0.0.1 only: this PC and PC Mole's
relay reach it, nothing else.

**How the relay works.** PC Mole checks the admin token and that the relay is
on, finds the simulator running in that user's session, and passes the request
on over 127.0.0.1 without any token. The simulator accepts such a request only
when Windows says the connection belongs to the PC Mole service process. So the
admin token never reaches the tested user's session, and no other program
there can pose as the relay. Every request that acts (not the reads a client
polls) goes into PC Mole's event log as `usersim`. In workplace mode the relay
passes on no screenshot.

The relay is off until it is switched on:

- in Home Assistant: the PC's **User simulator relay** switch. It is a
  configuration entity, disabled until you enable it (*Settings > Devices &
  services > PC Mole >* the PC *> Entities*). Switching it on needs the
  integration to use the PC's admin token (`api.admin_token`; without one,
  `api.token` may do everything). It switches itself off after 8 hours; its
  `until` attribute says when.
- or through the API: `{"action": "usersim_relay", "on": true, "hours": 2}`
  (admin level; `"on": false` switches it off with any token that may send
  commands).

## Build

```
venv\Scripts\python.exe tools\usersim\build.py      -> dist\usersim\pcmole-usersim.exe
```

## On the test PC

1. Log in as the account to test.
2. Copy `pcmole-usersim.exe` there (Desktop, USB stick) and start it. The window
   shows the relay address (when PC Mole's API answers on that PC) and the
   simulator's own address and token. The token is kept in
   `%LOCALAPPDATA%\pcmole-usersim\token.txt` and stays the same on the next start.
3. Switch the relay on in Home Assistant (above). Or, for direct access without
   PC Mole: start it with `--lan`, and once per PC run
   `pcmole-usersim.exe firewall add` (asks for an administrator; opens TCP
   47400-47409 on private and domain networks). If Windows shows its own
   firewall prompt for the program, *Allow* needs an administrator too; if it was
   cancelled and the PC cannot be reached, delete the *pcmole-usersim* block
   rules under *Inbound rules* in Windows Defender Firewall.
4. Optional, to see what happened across a log off:
   `pcmole-usersim.exe autostart on` (`off` removes it). The timeline is kept in
   `events.jsonl` and goes on after a restart; `status` says how the
   previous run ended (`stopped normally`, or `without stopping`, with the last
   event seen).
5. For checks that read or change PC Mole (time up, a pause, focus mode, the
   *My time* page, workplace privacy), give it a PC Mole token: start it with `--pcmole-token <token>`, or send
   `configure pcmole_token=<token>`. In workplace mode every read needs one.
   The token is only held in memory. Give it the everyday or the read-only
   token, never the admin token: the tested user could read it from the
   simulator.

Several sessions at once (multiseat): every simulator takes the next free port,
from 47400 up, and the relay finds each one by its user.

On the same PC, from another session (fast user switching or a multiseat
seat), `http://127.0.0.1:47400` with the simulator's token works too.

## Driving it

From any PC, with the same script (the `call` command needs no Windows):

```
python tools/usersim/usersim.py call connect https://192.168.1.56:47392/api/usersim/luca <PC Mole admin token>
python tools/usersim/usersim.py call status
python tools/usersim/usersim.py call scenario smoke wait=true
python tools/usersim/usersim.py call fake_app name=RobloxPlayerBeta.exe title=Roblox
python tools/usersim/usersim.py call wait_for kind=process_exit id=f1 timeout=120
python tools/usersim/usersim.py call events since=40 kind=notification,dialog
python tools/usersim/usersim.py call screenshot --out shot.png scale=0.5
```

`connect` remembers the address and the token on the PC it runs on
(`%LOCALAPPDATA%\pcmole-usersim\client.json`). Direct access works the same way,
with `http://<pc>:47400` and the simulator's token. PC Mole's certificate is
accepted without checking it, as a test tool does (`curl -k` likewise).

Values are JSON when they parse (`true`, `5`, `["a","b"]`, `{"used_minutes":"all"}`),
text otherwise. Every answer carries `seq_before`/`seq`. Pass `seq_before` of the
action that started something as `since=` to `wait_for`, so nothing that happened
in between is missed.

Over HTTP, with `Authorization: Bearer <token>`, below the relay address or
below `http://<pc>:47400`:

| Request | |
|---|---|
| `GET /ping` | is it there (directly: no token needed) |
| `GET /status`, `GET /help` | state; every action and scenario with its parameters |
| `GET /events?since=N&kind=a,b&wait=30&tail=50` | the timeline (long-polls with `wait`) |
| `GET /screenshot?scale=0.5` | PNG of all monitors (not through the relay in workplace mode) |
| `POST /do` `{"action": "...", ...}`, `GET/POST /do/<action>` | an action |
| `POST /scenario` `{"scenario": "...", "wait": true, ...}`, `GET /scenario?id=s1` | scenarios (`"name"` names the scenario too, unless `"scenario"` is there: a scenario with a `name` of its own, `blocked_app`, needs `"scenario"`) |
| `GET/POST /pcmole/<path>` | PC Mole's local API on that PC, with the configured token |

`GET https://<pc>:47392/api/usersim` (admin token, relay on) lists the
simulators running on that PC: user, session, port, version. A relayed request
may take up to about 10 minutes (a long-poll, a scenario waited for).

## Actions

| Action | |
|---|---|
| `status`, `help`, `list`, `windows`, `processes` | what is going on |
| `activity mode=active\|off [every=10] [style=mouse\|key]` | keep the seat active (a one-pixel mouse move), or stop all input so it goes idle, then away |
| `input`, `keys keys=ctrl+w`, `type text=...`, `hold_key key=shift seconds=30`, `release_keys` | input |
| `fake_app name=X.exe [title=] [fullscreen] [audio] [background] [dir=steamapps/common/G] [ignore_close]` | a stand-in program of any name: a copy of the simulator, so PC Mole sees that program name, window title, full screen, sound |
| `launch command=...`, `open_url url=... [browser=edge\|chrome\|firefox\|brave\|default] [private]` | real programs and websites (a new browser window) |
| `focus id=`, `set_title id= title=`, `close id=\|all [how=kill]` | windows started here |
| `audio play=true [volume=0.05]` | sound from the simulator itself |
| `lock`, `logoff confirm=true` | as the user would. **Unlocking needs a person.** |
| `kill_agent`, `suspend_agent seconds=90`, `timezone set="..." \| restore=true` | tampering, as a child might |
| `wait seconds=`, `wait_for kind=... [id=] [text~=...] [since=] [timeout=]` | waiting for something |
| `me [fields=...]`, `pcmole path=/api/... [method=POST body={...}]`, `configure ...` | PC Mole from this seat |
| `sign_in_hours_finish [pin=]` | after a `sign_in_hours` run the sign-out ended: put the sign-in hours back if that failed, and record what PC Mole logged (done by itself at the start and when given a token) |
| `screenshot`, `scenario`, `scenario_result`, `scenario_cancel`, `exit confirm=true` | |

`wait_for` matches every field given: equal (text without case, a list for any
of them), `field~=text` contains, and `field>=n` / `field<=n` compare numbers
(strictly: `exit_code>=10` is the key `exit_code>` with the value 10).

## The timeline

| Event | Meaning |
|---|---|
| `foreground`, `foreground_title` | what is in front changed (program, title, `tracked` id) |
| `launched`, `process_exit` | something started here ended: `exit_code`, `meaning`, `killed_by_pcmole` (exit code 15 is psutil's terminate, the way PC Mole's agent ends a program), `by_simulator` |
| `window_closed`, `title_changed` | a tracked window went away or changed title; for browsers `page_changed` (a tab closed by Ctrl+W shows as the page leaving the window) |
| `app_event` | what a stand-in program received: `wm_close`, `key` (with `ctrl_w`), `queryendsession` |
| `notification` | a toast or tray balloon (PC Mole's warnings): `title`, `text`, `tray_balloon` |
| `dialog`, `dialog_closed` | a message box: `process`, `title`, `text`, `from_pcmole` |
| `session` | `lock`, `unlock`, `console_disconnect`, `remote_connect`, ... |
| `session_ending`, `session_end` | Windows ends the session (log off, shutdown); the last events before the simulator goes |
| `display`, `power` | display `on`/`off`/`dimmed` (PC Mole's display command), sleep and resume |
| `agent_started`, `agent_exited`, `agent_killed`, `agent_suspended` | PC Mole's agent in this session |
| `human_input` | input the simulator did not make: somebody uses the PC (or PC Mole woke the display) |
| `action`, `action_failed`, `scenario_*`, `error`, `started`, `stopped` | the simulator itself |
| `sign_in_hours_restored`, `sign_in_hours_restore_failed`, `sign_in_hours_pending`, `sign_in_hours_result` | after a `sign_in_hours` run the sign-out ended: the hours put back (or why not yet), and what PC Mole's event log says (`pcmole.signed_out`, `pcmole.locked`) |

## Scenarios

Each returns checks (`pass`, `FAIL`, `warn`, `skip`) with details, notes and data.
`wait=true` answers when it is done; for one that takes longer than a few minutes,
start it without `wait` and ask `result s1 wait=500` (repeat until `state` is not
`running`).
What a scenario started is closed at its end (`keep=true` leaves it). If someone
used the PC meanwhile, a `warn` says so: presence, counting and what is in front
are off then.

| Scenario | Mode | Checks |
|---|---|---|
| `smoke` | both | session, PC Mole's agent and API, the service's health (degraded, a part that did not start, the database, what `config.yaml` is warned about), this user in PC Mole's state, presence turns active, the program in front is seen |
| `classify [items=[...]] [seconds=8]` | both | what PC Mole makes of a game by name, by window title, full screen, an ordinary program, a full-screen media player, a website (activity, app, domain, `work` in workplace mode) |
| `measure seconds=120 [app=\|url=] [input=active\|none] [audio] [expect={...}]` | both | how a stretch of use is counted: the change of every counter next to the minutes that passed. `expect` per counter: `all`, `-all`, `none` or minutes; `a+b` adds counters. Default: `used_minutes` all (parental), `work_minutes+other_minutes` all (workplace) |
| `presence [phases=active,idle,passive,away,back]` | both | presence follows the seat: idle after `activity.idle_seconds`, passive with sound (skipped on a muted seat), away later (about 12 minutes; hands off) |
| `blocked_app name=X.exe [expect=closed\|open] [timeout=90]` | parental (`open` in workplace) | the program is ended (exit code 15), `app_close` in PC Mole's event log, the reason in the user's state (`activity_details.closed`: what the tray and *My time* show), what the user was told |
| `blocked_site url=... [hold_shift] [private] [browser=]` | parental | the tab or window closes (or the seat is locked), the reason is in the user's state; with `hold_shift=true` (Shift down before the page opens; in Firefox once its window is there) PC Mole must close the browser or lock instead of sending Ctrl+W, and a close that came before Shift was down is a `skip` |
| `time_up [minutes=2] [timeout=600] [pin=]` | parental, token | sets today's limit so that `minutes` are left, records every warning and the end (lock, log off, program closed), puts the limit back |
| `tamper_agent how=kill [times=3] \| how=suspend [seconds=150]` | parental | a new agent starts; tampering is flagged (`agent_killed`, `agent_silent`). The flag stays until a parent clears it (`clear_tamper`) |
| `security` | both | the account is no administrator, no risky privileges, PC Mole's data folder and config are closed to it, the service cannot be stopped or changed, its process cannot be ended, the program folder is not writable, commands need a token, the page for the user (*My time*, *My activity*) is loopback-only and gives nothing without a link |
| `workplace_privacy [dwell=20]` | workplace, token | a window title and a page address with a random marker never reach PC Mole's API (status, users, report, events, catalog); reads without a token and screenshots are refused |
| `multiseat [lock=false]` | both | a seat of ASTER or Hydra Multi-Seat: what Windows says about the sessions from this seat (station, state, Hydra's flag file and service) next to what PC Mole makes of them: the multiseat software it found, this session taken as a seat in use, its agent, input and the program in front of this seat alone, every other seat. `lock=true` (token) also asks PC Mole to lock the seat |
| `sign_in_hours [minutes=2] [closed=3] [timeout=300] [pin=]` | parental, token | the end of the sign-in hours: signing in is closed today from `minutes` from now for `closed` minutes (only narrower: no PIN), the state counts down and the day's schedule is closed then, the user is warned, and the session ends with a **sign-out, not a lock** - whatever the user's `action`. The sign-out ends the simulator: as Windows ends the session it records how and puts the hours back (`pin=` with a parent PIN); signing in is open again after `closed` minutes in any case. At its next start with a token it finishes (`sign_in_hours_result`) |
| `pause [minutes=2] [pin=]` | parental, token | a pause that ends by itself: the state and the day's schedule say until when, the user is told, the event log records who asked, and the pause is over at its time without anybody ending it |
| `my_time [secret=] [request=false] [pin=]` | parental, token | the *My time* page: on 127.0.0.1 only, nothing without a link, the figures of the link's owner are those of PC Mole's state, the reasons of what was closed, the download. With `secret=` (the base32 secret of one amount of `time_limits.offline_codes`): a code is typed in, granted once, refused the second time, and its bonus taken back |
| `reports [days=7]` | both | `GET /api/users/<user>/schedule` (spans that cover the day, the one of this minute agreeing with whether the PC is open, the state's figures) and `GET /api/users/<user>/export` as JSON and CSV (today's total is the state's) |
| `focus [minutes=10] [app=] [allowed=] [allow_site=] [url=] [pin=]` | parental, token | focus mode from the seat: a program that is not allowed is closed and the state says why, an allowed one stays, a new tab next to an allowed page costs the tab and not the browser, a website that is not allowed is closed; focus mode is ended again. The focus period it starts allows the simulator itself (with a parent PIN set, only with `pin=`) |
| `agent_required [timeout=300]` | parental | `agent.required`: ends every agent that starts in this session until the seat is locked (or logged off), and looks for the `agent_required` event and what the user was told. Leaves a tamper flag and a locked seat |
| `bounds [pin=]` | parental, token | minutes through the API are bounded where they are stored (a bonus of a thousand million minutes is a day at most, either way), what is no number is refused, a pause or a focus period that long is refused, the event log records who asked (`origin`); today's bonus is put back |
| `delta_push [seconds=70]` | both | changes only (`/api/ws?delta=1`, what Home Assistant asks for): the first state whole, the next ones partial, one arrives also when nothing changed, the user's part arrives when the program in front changes, a whole state about once a minute, and the state put together from the parts is the one the API serves |
| `soak [minutes=60] [use_seconds=240] [rest_seconds=0] [apps=[...]] [sample_seconds=30]` | both | a long run (up to 12 hours) of ordinary use, with PC Mole asked how it is twice a minute: the API answered every time, the service was never degraded and did not restart, no round of its main loop failed or stood still, the seat's agent stayed the same, the program in front was seen, no counter went backwards, and the time counted is the time used. Ends early, and says so, when the seat is locked or the time runs out |

## Recipes

**Parental mode** (child account, PC Mole token for `time_up`):

```
call scenario smoke wait=true
call scenario security wait=true
call scenario classify wait=true
call scenario measure seconds=180 app=usersim-homework.exe wait=true
call scenario blocked_app name=<a program a rule blocks> wait=true
call scenario blocked_site url=<a blocked site> wait=true
call scenario blocked_site url=<a blocked site> hold_shift=true wait=true
call scenario tamper_agent how=kill times=3 wait=true          (leaves a tamper flag)
call scenario time_up minutes=2 wait=true                      (may lock or log off the session)
call scenario presence                                         (about 12 minutes: then result s<N> wait=500)
```

**What came with PC Mole 0.8.0** (child account, a token that may send commands):

```
call scenario reports wait=true
call scenario bounds wait=true                                 (pin=<parent PIN> when granting needs it)
call scenario delta_push wait=true
call scenario my_time wait=true
call scenario my_time secret=<base32 secret of one amount> wait=true     (time_limits.offline_codes)
call scenario focus wait=true url=<a website focus mode does not allow>
call scenario pause minutes=2 wait=true                        (the seat may be locked after the minute of grace)
call scenario agent_required                                   (agent.required: lock; ends with a locked seat)
```

**Sign-in hours** (child account whose `action` is `lock`, a token that may send commands):

```
call scenario sign_in_hours minutes=2 closed=3 wait=true       (signs the session out: no answer comes back)
  ... sign in again after the closed minutes, start the simulator (autostart on helps), give it the token:
call configure pcmole_token=<token>                            (puts the hours back if need be, reads PC Mole's log)
call events kind=scenario_check,session_end,sign_in_hours_restored,sign_in_hours_restore_failed,sign_in_hours_result
```

The checks of the run are in the timeline (`scenario_check`); `sign_in_hours_result`
says what PC Mole logged (`signed_out`: a log off for the sign-in hours, `locked`:
a lock instead). With a parent PIN set, give it as `pin=`: putting the hours back
widens them. If they could not be put back, the closed minutes stay on that day of
the week until `call do sign_in_hours_finish pin=<PIN>` or `pcmole.clear_overrides`.

The simulator computes the code for `secret=` itself, as a parent's
authenticator app does; the secret is not kept and appears in no result.

**A long run** (any mode; give the account enough time for it, or it ends when
the time runs out):

```
call scenario soak minutes=180                                 (answers at once with the run's id, e.g. s3)
call result s3 wait=500                                        (repeat until state is not "running")
call scenario soak minutes=480 rest_seconds=300                (with five minutes without input after every program)
```

**Multiseat (ASTER, Hydra Multi-Seat).** Start one simulator in every seat,
the first one included: each takes the next free port, and the relay finds each
by its user. Then, for every seat's user:

```
call connect https://<pc>:47392/api/usersim/<user of the seat> <PC Mole admin token>
call scenario multiseat wait=true                              (lock=true also locks the seat: a person unlocks it)
call scenario smoke wait=true
call scenario measure seconds=180 app=usersim-homework.exe wait=true      (on two seats at the same time: each counts its own)
call scenario blocked_app name=<a program a rule blocks> wait=true
call scenario time_up minutes=2 wait=true                      (the lock of a seat, or what multiseat.lock_fallback does instead)
```

`multiseat` says what Windows shows from the seat (`data.windows_sessions`,
`data.hydra`) and what PC Mole made of it (`data.pcmole`): when a seat is not
taken for one, these two are what a bug report needs. A further seat is listed
by Windows as *disconnected*; PC Mole must show it as `active` with `seat:
hydra` (or `aster`), with an agent, and the Service sensor's `multiseat`
attribute must name the software.

**Workplace mode** (employee account, PC Mole token):

```
call configure pcmole_token=<token>
call scenario smoke wait=true
call scenario workplace_privacy wait=true
call scenario security wait=true
call scenario measure seconds=180 app=excel.exe wait=true expect={"work_minutes":"all","other_minutes":"none"}
call scenario measure seconds=180 app=spotify.exe wait=true expect={"other_minutes":"all","work_minutes":"none"}
call scenario measure seconds=180 url=https://github.com wait=true expect={"work_minutes":"all"}
call scenario blocked_app name=<a program parental rules block> expect=open wait=true
call scenario measure seconds=300 input=none wait=true expect={"work_details.idle_minutes":3,"other_minutes":2}
                                                               (idle only after activity.idle_seconds: 120 s by default)
```

## Limits

- The simulator cannot unlock the screen or log back in: after `lock`, a lock
  by PC Mole, or a log off, a person has to.
- A window in front that runs as administrator (some vendor tools do, for
  example a laptop's on-screen display, even with no window to see) keeps
  the front: Windows drops the simulator's input to it and does not let it
  bring another window forward. `input` and `activity` then say
  `ok: false` / `input_ok: false` and the reason, and focus results say
  `why_not_focused`. A person has to click another window once.
- Notifications are read from Windows' notification database
  (`%LOCALAPPDATA%\Microsoft\Windows\Notifications\wpndatabase.db`); with
  *Do not disturb* on, Windows may not show them but still records them.
- `open_url` needs a browser that opens a window without asking anything; start
  a freshly installed browser once by hand. Tabs are judged by the window
  title, so leave the test window to the simulator. The scenarios use Edge
  unless `browser=` names another (`chrome`, `firefox`, `brave`, `default`);
  where it is not installed, what needs it is a `skip`.
- Stand-in programs are copies of the simulator under other names in
  `%LOCALAPPDATA%\pcmole-usersim\apps`. An antivirus may scan or block them; an
  exclusion for that folder helps (see [docs/ANTIVIRUS.md](../../docs/ANTIVIRUS.md)).
- The scenarios' expectations are PC Mole's defaults. Where the configuration
  differs, read the details: a `warn` is a question, not necessarily a bug.
- Messages are recorded as they were shown, in the language PC Mole is set to
  (`language:`); no scenario depends on their wording.
- Not everything new in 0.8.0 can be seen from a seat: the repairs and the
  *Configuration warnings* sensor in Home Assistant, the daily backup of the
  database and its restoring, the watchdog of the main loop, and the command
  line tools (`diagnostics`, `schema`, `check-config --strict`) are covered by
  the test suite, not by the simulator. `smoke` and `soak` report what the
  service says about itself (degraded, the database, restarts).
- A scenario for a newer PC Mole run against an older one says so (`skip`)
  where the older one lacks the feature.
