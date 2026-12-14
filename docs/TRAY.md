# The tray icon

Each user who signs in gets a tray icon, one for each seat. The agent of the session shows it. The agent draws the icon with `Shell_NotifyIcon`. Thus it needs no extra GUI library, it uses less memory, and antivirus programs have less to examine. For the meaning of the terms, see [TERMS.md](TERMS.md).

## What the tray icon shows

The color of the icon shows the state:

- **green**: the agent is connected to the service, and the user has time left;
- **amber**: 15 minutes or less are left;
- **blue**: focus mode is on;
- **red**: the user is out of time, outside the allowed hours, after the bedtime, or the access is paused;
- **gray**: the agent is not connected to the service.

The tooltip and the menu show a status line. Examples: "1 h 20 min left today", "No time limit", "Outside allowed hours", "Bedtime", "Computer access paused until 18:30", "Focus mode (40 min left)".

When no time is left, the status line gives the reason: "Today's time is used up" or "This week's time is used up". When the week ends first, it shows "25 min left this week".

The tray icon shows balloon messages for:

- the warnings before the time ends;
- the warning of the grace period before a sign-out or a lock;
- break reminders;
- rules and focus mode: "this app is not allowed" and "will be closed";
- confirmations of bonus time;
- a screenshot by a parent (`screenshots.notify_user`);
- each message from Home Assistant.

## My time

A user with a time limit finds **My time...** in the right-click menu. It opens a page in the browser with the figures of that user:

- the time left today and this week;
- the day as a bar: open, outside the hours, bedtime;
- the time of the bedtime;
- the programs and websites with their own limit, and how much of it the user used;
- what the service closed recently, and why;
- the last seven days.

On this page, the user can also ask for more time and type a code (see below).

The page works like the "My activity" page of workplace mode. The service supplies the page on `127.0.0.1` only. The link from the tray icon is for the session that asked for it. The link names nobody, works for eight hours, and the page removes it from the address bar immediately.

To switch off the page, set `time_limits.my_time: false`. Its port is `time_limits.my_time_port` (47393).

## Why was it closed?

When a rule or focus mode closed a program or a tab, the menu shows **Why was it closed?**. It lists the last five closures, the newest first. Example: "16:42 youtube.com: Your daily time for YouTube (30 min) is used up."

The "My time" page shows the same list. In Home Assistant, a parent finds it in the `closed` attribute of the *activity* sensor of the user.

## Codes for more time

Use codes when Home Assistant is not available, for example on a trip or during an outage. A parent keeps one secret for each number of minutes in an authenticator app (Google Authenticator, Aegis, 2FAS and others).

To make a secret, run this command:

```
pcmole.exe offline-code --minutes 30
```

The command shows a new secret, the line for `time_limits.offline_codes` in `config.yaml`, and the data for the app.

The user opens "My time" and types the six digits that the app shows. The service checks the digits without a network and adds the minutes of that secret.

- Each code works once and for about two minutes (`valid_seconds`).
- After five wrong codes, the service accepts no code from that user for ten minutes.
- While the bedtime, the allowed hours or a pause stop the user, the service gives no time. The code then stays unused.
- Home Assistant gets the events `offline_code_used` and `offline_code_refused`.

## Language

The icon, its menu, the messages and the "My time" page use the language of `language:` in `config.yaml`: `en`, `hu`, `de`, `fr` or `es`. To replace a text, use `messages:`. `pcmole/messages.py` contains the names of the texts and their placeholders.

## Workplace mode

With `mode: workplace` ([WORKPLACE.md](WORKPLACE.md)), the icon shows if the service records the work activity, not the time left. The employee cannot switch it off: the service ignores `agent.tray_icon: false`.

- **Color**: **violet** when the service records the activity, and gray when the agent is not connected. **Slate blue** means no record now: outside the work hours, or for an account that the service does not record.
- **Menu**: the status line, **My activity...** and **What is recorded**. **My activity...** opens the figures of the employee in the browser. **What is recorded** shows the notice. The menu shows nothing about time limits.
- **Notice**: a balloon with `workplace.notice` at the first sign-in of each day, and again when the text changes. The agent keeps the state in `%LOCALAPPDATA%\PC Mole\notice.json`.

## Requests for more time

The right-click menu shows **Ask for more time** when the service offers it: for a user with a time limit, and with `time_limits.time_requests.enabled`. The menu has one entry for each configured number of minutes ("15 minutes", "30 minutes", "1 hour").

1. The user selects an entry.
2. The agent sends the request to the service.
3. The service fires the `time_requested` event in Home Assistant.
4. The answer of the parent comes back as a normal message: approved, denied, or "ask again later".

"Ask again later" comes when the wait time or the daily maximum applies. The menu does not show the entry for a user without a limit or when requests are off. It also does not show it while the agent has no connection to the service.

The agent does not send a second click in five seconds again. The service decides how often a user can ask (`cooldown_minutes`, `max_per_day`).

## Behavior

- **Clicks**: a left click shows the current status as a balloon. A right click opens the menu: the status line, "Time remaining", and "Ask for more time" when the service offers it.
- **Explorer**: the icon comes back automatically when Explorer restarts, or when Explorer was not ready at the sign-in. The agent watches for the taskbar, and tries again every 10 seconds while the icon is missing.
- **Connection**: the icon becomes green ("Connected", then the status line) when the agent reaches the service. This also occurs after a new connection or a restart of the agent.
- **Order of balloons**: balloons that arrive together show one after the other, for a few seconds each. No balloon replaces an other balloon.
- **Message boxes**: if the agent cannot show a balloon (no icon at that time, or `agent.tray_icon: false`), it shows a message box. Each message box opens on its own thread, with at most three at a time. Thus an unanswered box never stops the agent from a lock of the screen or a closure of an app. An unanswered box closes automatically after two minutes, or after five minutes for the last warning.
- **The display switch**: the agent also does the **display** switch of Home Assistant (monitor off or on for this seat). The icon shows nothing for it.
- **No Exit item**: the tray icon only shows data. It has **no Exit item** for the limited user (see [SECURITY.md](SECURITY.md)). If the user closes or ends the agent, the user gets no time, and the service starts the agent again.
- **Switch off**: to switch off the icon on a PC, set `agent.tray_icon: false`. To switch off the full agent, set `agent.enabled: false`. Then the activity statistics, the presence signals, the website reads, the rules, the volume and the screenshots stop. The time limits and the PC data continue.

### Warnings during games and videos

Windows keeps balloons off the screen during a full-screen game or video, in presentation mode and with "do not disturb". These balloons go only to the notification center.

- **A warning** then also shows as a message box above the game. Examples: the time ends, the grace period before a sign-out, an app that the agent will close. The box does not take the keyboard from the game. Only the last warning before a sign-out is system-modal.
- **Plain information** (a break reminder, "a screenshot was taken") stays a quiet balloon.

The agent tells the service how each message reached the user: balloon, box, quiet or none.

## Requirements

The tray icon needs `pywin32` (from `requirements-windows.txt`). Without it, the tray icon does nothing, and the warnings show as a system message box.

## Troubleshooting

The agent writes its log to `%LOCALAPPDATA%\PC Mole\logs\agent-<session>.log` in the profile of the user. Examples of entries: `tray icon added`, `connected to service`, and the source of the media information. At the normal log level, the log contains no window titles, no web addresses and no command text.

- **Start by hand**: the service starts `pcmole-agent.exe` with a one-time token. If you start it by hand, it logs "launched without session/token environment" and ends.
- **Token check**: the agent proves that it knows the token, and accepts only a service that proves the same. The token itself never goes over the connection. The log entry "cannot prove it is the service" means that a different program answered on the agent port.
- **End of the service**: the agent watches the service process. When the service ends, the agent ends. A new service starts its own agents.

If the activity samples of the agent stop for a minute, the agent logs "no activity sample completed" and ends. The cause is a call into a different program (the media controls, a browser) that never returned. The service starts a new agent in a few seconds.

The read of the address bar of a browser has its own limit of 20 seconds. The agent stops waiting for a browser that does not answer. After three such cases, or after twenty failed reads in sequence, the agent takes the websites from the window titles for ten minutes. Then it tries again. After each series that did not end, the time doubles, up to four hours.

The agent does the requests of the service (close an app, lock, volume, a screenshot) one after the other, on a separate thread. It takes only one screenshot at a time, at most 3840 pixels wide. A second request in that time gets the answer "busy".
