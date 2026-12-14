# Presence: a user who watches a film, or a user who went to bed

No keyboard or mouse input for two minutes does not show that nobody is at the seat. This check fails in the two directions:

- a user who watches a film or plays with a game controller makes no keyboard input;
- a PC with the monitor in sleep looks like a person who reads a long page.

Thus the service combines several local signals into one presence state for each seat. It uses no camera and no network. For the meaning of the terms, see [TERMS.md](TERMS.md).

## The four states

| State | Meaning | Does the time count? |
|---|---|---|
| `active` | Input from a person (keyboard, mouse **or game controller**) in the last `activity.idle_seconds` | Yes |
| `passive` | No recent input, but the seat is in use: audio plays, a full-screen video or game keeps the display on, or media plays | Yes, but not with `count_passive: false` |
| `idle` | No input for longer than the idle time, and nothing plays | Only for the first `idle_threshold_minutes` of the user, or with `count_idle: true` |
| `away` | Nobody is there: the session is locked, the screen saver runs, the **monitor is in sleep**, Windows reports the user as absent, or no input for `activity.away_seconds` | Only with `count_away: true` (default: the same as `count_idle`) |

The service shows the state, its reason and the signals for each user in the `presence` sensor (attribute `presence_details`). It shows them for each session in the `sessions` attribute of the `status` sensor. The PC binary sensor **Someone is at the PC** is on when a seat is `active` or `passive`.

## Idle time and away time

The service records the time in each state for each full hour, and keeps it for 14 days:

- the sensors **idle time today** and **away time today** give the minutes since midnight. The user data also contains `locked_minutes_today`;
- the [usage report](HOMEASSISTANT.md#usage-report-apps-and-websites-in-the-last-10-hours) gives `active_minutes`, `passive_minutes`, `idle_minutes`, `away_minutes` and `locked_minutes` for its period.

The service counts a locked session as `locked`, not as away. It records time only while the user has an active session. A disconnected user or a user who signed out gets no time.

The service never adds idle time or away time to the app or website in front, whatever `count_idle` says about the time limit. After the PC was in sleep (more than two minutes between two measurements), the service records only a few seconds for that period. It uses the state of the seat when the PC wakes up.

## Signals from the agent

| Signal | Source | Use |
|---|---|---|
| Keyboard and mouse idle time | `GetLastInputInfo` (for each session) | active or idle |
| Game controller input | Changes of the XInput state (buttons pressed or released, triggers and sticks moved past the dead zone), and `joyGetPosEx` for older controllers | Counts as input. A controller that lies on the desk, or that has a held or stuck button, does **not** count. |
| Audio | The Core Audio peak meter of the default output of the session | passive |
| Media that plays | The media controls of Windows (the `winrt` packages, included in the standalone version), also for music or video in a browser tab in the background. Otherwise the title of the window in front. | passive; the `now playing` sensor |
| Request to keep the display on | `CallNtPowerInformation(SystemExecutionState)`. A video player, a browser video or a game sets it to keep the screen on. | passive, only when the app in front is a media app or full-screen |
| Full-screen D3D or presentation mode | `SHQueryUserNotificationState` | passive |
| Display state | `RegisterPowerSettingNotification(GUID_SESSION_DISPLAY_STATE)`, for each session. Thus it is correct for multiseat (ASTER, Hydra). The console state is the fallback. The **display** switch of each user in Home Assistant also shows it. | away (after no input for `display_off_min_idle_seconds`) |
| Presence state of Windows | `GUID_SESSION_USER_PRESENCE`, the input-based state of Windows | idle, earlier than the idle time of PC Mole |
| Screen saver | `SPI_GETSCREENSAVERRUNNING` | away |
| Lock state | `OpenInputDesktop`, and the lock and unlock messages of Windows to the session (`WM_WTSSESSION_CHANGE`) | away |

Without an agent (ended, or `agent.enabled: false`), the service uses the Terminal Services idle timer and the lock flag of each session.

### What a changed agent can do

The agent reports the signals, and it runs as the user. A user can replace the agent with a program that reports idle time.

- With `count_idle: false` or `count_away: false`, the service does not count that time.
- With the defaults (idle time counts), the user gets nothing.

Focus mode pauses the time limit only while an agent reports. If a seat has no report for one minute, the service counts its time in the normal way. It continues to count it for the rest of the focus period. An agent that comes back (the watchdog restarts a suspended agent) gives back the pause only after ten minutes of reports without a break.

### Details for a reading that looks wrong

- **Full screen** means that the window covers its monitor exactly. A maximized window is not full screen, also with a hidden taskbar.
- **Older joysticks** count as input when an axis moved more than a dead zone since the last movement. Thus a throttle or a wheel at rest does not keep the seat active.
- **XInput controllers** count only when their state changed. The packet number of XInput moved on, and a button, trigger or stick is different from the last accepted input. Thus a held or stuck button stops to count.
- **Display on from Home Assistant**: to switch a monitor on, the agent makes a very small mouse movement, which Windows takes as input. The agent knows that the movement was its own. Until real keyboard or mouse input follows, the idle time continues as before. Thus the seat does not become "active", and "came back to the seat" does not fire.
- **Audio device**: the agent finds the audio device again every 20 seconds. Thus it follows a change of the default output, for example from speakers to a headset.

### Websites

The agent reads the address from the address bar of the browser (Chrome, Edge, the other Chromium browsers, and Firefox).

- It reads each window at most once every 4 seconds. While this limit applies, it reports no address, not the address of the previous tab.
- It searches only the toolbar of the browser, never the page. Thus the read does not switch on the accessibility support of the browser for web content.
- When the browser does not answer again and again, the agent takes the domain from the window titles for a time. This time is ten minutes, and longer after repeated problems. Then it tries the address bar again.

### Browser windows without an address bar

An installed web app (PWA), an `--app` window and a full-screen page have no address bar. For such a window, the agent reads the address from the top Document element of the page. Chromium and Firefox give this element the address of the page as its value. The agent reads only this one element, never the content of the page.

Chromium lists the Document only after its accessibility support is on. Thus, for such windows only, the agent asks the window of the page for it, and this switches on that support in the browser. Rules for websites, block lists and the allowed lists of focus mode then apply to the web app as to each tab.

### If the address is unknown

If the agent cannot read the address, it reports the window as a web page with an unknown website (`site_unknown` in the activity details).

- **App identity**: the report also contains the identity of the app (`app_id`), if there is one. This is the AppUserModelID of the window (`Chrome._crx_<id>` for an installed app) or the `--app-id` of the browser.
- **Domain**: a domain in such a report is only a guess. It comes from the `--app=` address of the browser start, or from the window title. The agent uses the `--app=` address only when nothing marks the window as an installed app. The reason: a browser process shows each window that opened after the start of the process.
- **Block lists and limits**: block lists and limits for websites use the guessed domain, if there is one. Without a domain, nothing is blocked, and the time counts as browsing.
- **Focus mode**: such a window is never an allowed website, whatever its title says. `allow_categories` does not allow it, and also not a browser in `allow_apps`.
- **Wait**: before it acts, the service waits five seconds, because the first read of a web app can fail or come late. The wait is for the same window (the same browser process and app identity). A new title does not start the wait again.
- **Result**: if a read in that time gives an allowed website, nothing closes. The agent closes a window that stays unknown like a tab, first with Ctrl+W. If it stays, the usual next steps follow.
- **Exception**: with `focus.allow_unknown_sites: true`, such windows can stay during focus mode.
- **No page**: the rules do not apply to a window without a web page, for example the *Save as* dialog of the browser.

## Settings

```yaml
activity:
  idle_seconds: 120              # no input for this time = idle (at least 10)
  away_seconds: 600              # ...and nothing plays = away (at least idle_seconds)
  audio_keeps_active: true
  media_keeps_active: true       # full-screen video and apps that keep the display on
  controller_input: true
  display_off_is_idle: true
  display_off_min_idle_seconds: 30   # ignore the monitor of a different seat that goes dark directly after input
  screensaver_is_idle: true
  windows_presence: true
  media_apps: [vlc.exe, spotify.exe, ...]   # apps whose request to keep the display on counts as "watching"
                                            # (in full screen, the service also does not take them for a game)

time_limits:
  users:
    - name: kevin
      count_idle: false          # idle time does not count...
      idle_threshold_minutes: 10 # ...after this time without input
      count_away: false          # a monitor in sleep or the screen saver stops the time count immediately
      count_passive: true        # films and music still count
```

`count_idle: true` (the default) keeps the strict behavior: while the user is signed in, the time counts, also while the user is away. To stop the time count when the monitor goes to sleep, but still count the normal idle time, set `count_away: false`.

## Events

A change of presence fires the device triggers *"left the seat"* (`presence_away`) and *"came back to the seat"* (`presence_back`). For example, an automation can make the lights of the room darker when a user leaves a PC that still runs.

`pcmole/presence.py` contains all decision logic, and `tests/test_presence.py` tests it. `pcmole/agent/win_presence.py` collects the Windows signals.
