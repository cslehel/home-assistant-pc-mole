"""Embedded copy of config.example.yaml (fallback for init-config).

Kept byte-identical to ``config.example.yaml`` (a test checks this); edit the
YAML file and copy it here, or run ``scripts/sync_example_config.py``.
"""
import os

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load() -> str:
    for candidate in (os.path.join(_HERE, "config.example.yaml"),
                      os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.example.yaml")):
        try:
            with open(candidate, "r", encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            continue
    return EMBEDDED


EMBEDDED = r'''# yaml-language-server: $schema=https://raw.githubusercontent.com/cslehel/home-assistant-pc-mole/main/config.schema.json
# ======================================================================
# Home Assistant PC Mole - configuration
# ----------------------------------------------------------------------
# Copy to  C:\ProgramData\PC Mole\config.yaml  (or run: pcmole.exe init-config)
# After EVERY edit run:  pcmole.exe check-config
#   It says whether the file loads and lists what it is warned about - a misspelt
#   setting name is ignored, and that is the one place that says so before the
#   service does.  (Home Assistant shows the same list: "Configuration warnings".)
# (From a Python install use "python -m pcmole" in place of "pcmole.exe".)
# The first line of this file lets an editor with the YAML language server
# complete setting names and underline a misspelt one while you type.
# The service watches this file and applies most changes without a restart
# (storage / logging / ports need one - the log tells you).
# ======================================================================

# Home Assistant reaches this PC through the PC Mole integration, which talks
# to the local API: enable `api` below (`pcmole.exe api-token` prints a
# ready-made block). See docs/HOMEASSISTANT.md.

device:
  # name: Family-PC              # defaults to the Windows computer name
  # suggested_area: Living room

telemetry:
  interval_seconds: 15           # how often PC metrics are published
  disks: true
  network: true
  gpu: true
  top_processes: 0               # N > 0 -> "Top process" sensors (by CPU and by memory)
  usb_devices: false             # connected USB devices + removable drives (polled every 5 min)
  printers: false                # printer status / print jobs (polled every minute)

hardware_sensors:
  enabled: true
  backend: auto                  # auto -> LibreHardwareMonitor DLL, then its web server
  # lhm_dll_path: C:\Program Files\LibreHardwareMonitor\LibreHardwareMonitorLib.dll
  interval_seconds: 10
  sensor_types: [temperature, fan, power, load]
  cpu: true
  gpu: true
  motherboard: true
  storage: true                  # SMART data; polled every few minutes only

# ----------------------------------------------------------------------
# Mode (docs/WORKPLACE.md):
#   parental  - time limits and parental controls for the users below (default)
#   workplace - activity statistics of employees: time at work programs and
#               websites and at other ones, idle and away time. Nothing is
#               limited, no screenshots, no window titles or page addresses; the
#               tray icon always says that activity is recorded and everybody can
#               see their own figures ("My activity" in the tray). time_limits:
#               is kept, but not in force. Check the law where the PC is first
#               (in the EU the GDPR: tell employees beforehand) - see the docs.
# ----------------------------------------------------------------------
mode: parental

# The language of what the person at the PC is shown - the warnings, the tray, the
# "My time" page: en (default), hu, de, fr or es.  Single texts can be replaced with
# a family's own words; pcmole/messages.py lists the names and their placeholders.
# language: en
# messages:
#   time_over: "That's it for today!"
#   warn_daily: "{n} minutes, then the PC goes off."

workplace:                       # only used with mode: workplace
  # what counts as work: programs (process names), websites (and their subdomains) and
  # site categories (activity.site_categories); a browser is judged by its website
  work_apps: [excel.exe, winword.exe, powerpnt.exe, outlook.exe, olk.exe, onenote.exe,
              ms-teams.exe, teams.exe, acrobat.exe, acrord32.exe, code.exe]
  work_sites: [office.com, microsoft365.com, sharepoint.com, github.com]
  work_categories: []            # e.g. [education]
  unknown_sites_are_work: false  # a browser page whose address cannot be read
  # work_hours: {mon-fri: "08:00-17:00"}   # nothing is recorded outside them; not set = always
  #                                        # (or one line: "mon-fri 08:00-17:00; sat 09:00-12:00")
  exclude_users: [administrator] # never recorded (IT and service accounts)
  # users: [anna, bob]           # only these accounts are recorded (default: everybody else)
  my_data: true                  # "My activity" in the tray: each employee's own figures
  my_data_port: 47393            # that page's port, on 127.0.0.1 only
  # notice: "..."                # shown from the tray once a day (default: what is and is not recorded)

# ----------------------------------------------------------------------
# Time limits. One block per Windows user account (the SAM login name).
# Multiseat seats (ASTER, Hydra Multi-Seat) are ordinary Windows sessions, so
# several users can be active at once and each is tracked and limited
# independently (see multiseat: below).
# ----------------------------------------------------------------------
time_limits:
  enabled: true
  # How login blocking is enforced when a user is out of time:
  #   logon_hours     - set the account's permitted logon hours to none (default)
  #   disable_account - set the account-disabled flag
  #   logoff_only     - do not block login, only log the user off
  block_method: logon_hours
  # watchdog_seconds: 300        # the service ends itself (Windows starts it again) when one round of
  #                                its main loop has not finished after this long; 0: never
  manage_unknown_users: false    # apply default_policy to users not listed below
  week_start: mon                # first day of the week for weekly budgets
  # time_zone: Europe/Budapest   # reckon days, allowed hours and bedtimes in this zone, whatever
  #                                the PC's own time zone is set to (a standard user may change that)
  shared_budget: false           # true -> minutes on *other* PCs count too (the Home Assistant
                                 # integration passes on the other PCs' usage)

  # Parent PIN: Home Assistant may only *loosen* limits (grant minutes, raise a
  # limit, pause a limit, unblock, start a focus period that pauses the budget,
  # end focus mode, extend bedtime, screenshots) after the PIN was entered in the
  # "Parent PIN" text entity (valid for pin_timeout_seconds) or passed as "pin"
  # in a JSON command (for that one command). Tightening never needs it. Always
  # put the PIN in quotes. Use parent_pin_hash (pcmole.exe pin-hash 1234) to
  # avoid a plain-text PIN in this file.
  # parent_pin: "1234"
  # parent_pin_hash: pbkdf2_sha256$200000$...$...
  # pin_timeout_seconds: 300
  # pin_lockout_seconds: 300     # after pin_max_attempts wrong PINs; doubles with every lockout in a row
  # pin_required_for: [grant, unblock, disable, focus, focus_off, bedtime, screenshot]
  #   add parent_present to also ask for the PIN before the "parent is home"
  #   switch can be turned on (it can extend bedtime)

  default_policy:                # used for new users when manage_unknown_users: true
    daily_limit_minutes: 120
    action: logoff
    warn_at_minutes: [15, 5, 1]

  # Rules that apply to every managed user (a user block can add its own or
  # override one with the same name). Match by process name, site or category.
  rules:
    - name: TikTok
      sites: [tiktok.com]
      blocked: true              # never allowed; the tab is closed
    - name: Video
      categories: [video]        # site categories from activity.site_categories
      daily_limit_minutes: {weekdays: 45, weekend: 90}
      # weekly_limit_minutes: 300  # a budget per week, on its own or next to the daily one
      allowed_hours: 12:00-20:00
      warn_at_minutes: [5, 1]
      action: close              # close | warn

  # "Earn minutes": a button per reward appears in HA for every managed user.
  rewards:
    - name: Homework done
      minutes: 30
      daily_max: 1
    - name: Chores
      minutes: 15

  # "Ask for more time": the tray menu lets a managed user ask for extra minutes;
  # a parent approves (needs the PIN, like any grant) or denies in Home Assistant.
  time_requests:
    enabled: true
    options: [15, 30, 60]        # minutes that can be asked for (at most 6 options, 1-240 each)
    cooldown_minutes: 10         # the next request can be made this much later
    expire_minutes: 30           # an unanswered request lapses
    max_per_day: 5

  # "My time": a limited user opens a page with their own figures from the tray - what is
  # left today and this week, bedtime, their rules, why something was closed - and asks for
  # more time there.  On 127.0.0.1 only, behind a link only the user's own session gets.
  # my_time: true
  # my_time_port: 47393
  #
  # Codes for more time when Home Assistant cannot be reached (a trip, an outage): one secret
  # per amount, kept in any authenticator app on a parent's phone.  The six digits the app
  # shows are typed into "My time"; each code works once.  `pcmole.exe offline-code --minutes 30`
  # makes a secret and says what to enter in the app.
  # offline_codes:
  #   valid_seconds: 120         # a code is taken this long after the app showed it (30 to 3600)
  #   codes:                     # minutes: secret - one secret per amount
  #     15: "PUT-THE-SECRET-FOR-15-MINUTES-HERE"
  #     30: "ANOTHER-SECRET-FOR-30-MINUTES"

  # Profiles: sets of overrides to switch between from Home Assistant (the "profile"
  # select of each user, or the pcmole.set_profile action). A profile may set
  # daily_limit_minutes, weekly_limit_minutes, allowed_hours, sign_in_hours, bedtime, wake_time
  # and rollover_max_minutes; what it does not name stays as in the user's block. A
  # user block can have its own `profiles:`; an entry of the same name replaces the
  # shared one. "normal" is the name for no profile.
  # profiles:
  #   holiday:
  #     daily_limit_minutes: 180
  #     bedtime: "22:00"
  #   exam_week:
  #     daily_limit_minutes: {weekdays: 30, weekend: 60}
  #
  # The days a profile is in force by itself: dates, ranges of dates (without a year: every
  # year) and days of the week.  Dates come before days.  The profile is switched when what
  # the calendar asks for changes; in between one chosen by hand stays.  A user block can
  # have its own `profile_schedule:` instead.
  # profile_schedule:
  #   holiday: ["2026-12-21..2027-01-04", "07-01..08-31"]
  #   weekend: [sat, sun]

  # Break reminders (20-20-20 rule) for everyone; a user block can set its own.
  breaks:
    enabled: true
    every_minutes: 20
    duration_seconds: 20         # this long without input (and nothing playing) is a break
    reset_after_idle_minutes: 3  # ...and this long without input is one even while a film plays (0: off)

  users:
    - name: kevin                # <- Windows account name
      display_name: Kevin
      daily_limit_minutes:
        weekdays: 90             # Mon-Fri
        weekend: 180             # Sat-Sun
        fri: 150                 # a single day overrides the group
      weekly_limit_minutes: 600  # optional weekly budget on top of the daily one
      rollover_max_minutes: 30   # unused minutes carry into the next day, up to this cap
      allowed_hours:
        all: 07:00-20:00         # only allowed to be logged in in this window
        weekend: 08:00-21:00
      # sign_in_hours: 07:00-21:00 # signed in only in this window: signing in is blocked outside it,
      #                          # and at its end the user is warned and signed out, whatever
      #                          # `action` says (allowed_hours apply `action`, which may only lock).
      #                          # Per day like allowed_hours; changeable from HA (sign-in from /
      #                          # sign-out at), which pcmole.clear_overrides undoes.
      bedtime:                   # separate from allowed hours: extendable from HA,
        weekdays: "20:30"        # auto-extended while a parent is home
        weekend: "21:30"
      wake_time: "07:00"         # when the night ends; without it, 06:00 (with a warning)
      bedtime_parent_extension_minutes: 60   # while the "Parent at home" switch is on
      warn_at_minutes: [30, 15, 5, 1]
      action: logoff             # logoff | lock | shutdown
      grace_seconds: 60          # warning-to-action countdown
      count_idle: false          # idle time does not consume the budget (default: true, false without a limit)
      idle_threshold_minutes: 10 # ...once no input for this long
      # count_away: false        # monitor asleep / screensaver / Windows says absent (default: same as count_idle)
      count_passive: true        # watching a film or listening (no input) still counts
      rules:
        - name: Roblox
          apps: [RobloxPlayerBeta.exe]
          sites: [roblox.com]
          daily_limit_minutes: {weekdays: 30, weekend: 60}
      focus:                     # focus / homework mode (switch + duration in HA)
        # (a browser named here - chrome.exe - is allowed with its empty tabs, its settings and
        # every page that is not a website; without it a new tab is closed as a tab, the pages
        # of allow_sites stay open)
        allow_apps: [winword.exe, excel.exe, code.exe]
        # a single host of a bigger site (docs.google.com) is matched through the page's address,
        # which needs activity.url_method: uia; otherwise name the whole site (google.com)
        allow_sites: [khanacademy.org, wikipedia.org, docs.google.com]
        allow_categories: [education]
        # a web app / --app browser window whose address cannot be read is closed during focus,
        # and so is a page whose website is only known from its window title (the address bar
        # could not be read): a page can call itself anything.  allow_unknown_sites: true lets
        # such windows stay (default false)
        default_minutes: 60
        counts_toward_limit: false   # homework time is free
        # schedule: {weekdays: 16:00-17:00}   # automatic focus windows

    - name: sarah
      display_name: Sarah
      daily_limit_minutes: 150
      action: lock
      breaks: false

    - name: dad                  # parents: statistics only, no limit; time in use is counted,
                                 # not idle / away time (count_idle: true counts that too)
      unlimited: true
    - name: mum
      unlimited: true

activity:
  idle_seconds: 120              # no input for this long = idle (at least 10)
  away_seconds: 600              # ...and this long with nothing playing = away (at least idle_seconds)
  audio_keeps_active: true       # playing audio counts as active (e.g. video)
  media_keeps_active: true       # a full-screen video/game keeping the display on counts too
  controller_input: true         # game controllers count as input
  display_off_is_idle: true      # monitor asleep -> seat is away
  screensaver_is_idle: true
  windows_presence: true         # honour Windows' own "user not present" verdict
  now_playing: true              # "now playing" sensor (media title) per user
  url_method: uia                # uia | title | off  (how the active site is read)
  group_sites_by: registrable    # registrable (youtube.com) | host (m.youtube.com)
  top_n: 10
  # Categorise sites for nicer HA statistics and for category rules (optional):
  site_categories:
    youtube.com: video
    netflix.com: video
    twitch.tv: video
    tiktok.com: social
    instagram.com: social
    facebook.com: social
    discord.com: social
    reddit.com: social
    roblox.com: gaming
    khanacademy.org: education
    wikipedia.org: education

power:
  allow_shutdown: true
  allow_reboot: true
  allow_sleep: true
  allow_hibernate: true
  shutdown_delay_seconds: 10

windows_update:
  enabled: false                 # pending updates / reboot-pending sensors + "Check for updates"
  check_interval_hours: 6
  allow_install: false           # also expose an "Install updates" button

updates:                         # updating PC Mole itself from its GitHub releases ("PC Mole update" in Home Assistant)
  enabled: true                  # look for new releases
  check_interval_hours: 12
  allow_install: true            # Home Assistant may start the update (standalone build only)
  auto_install: false            # true: install new releases without being asked
  # include_prereleases: false
  # repository: cslehel/home-assistant-pc-mole   # its releases are trusted completely (they run as SYSTEM)
  # github_token: ...            # only if the repository is private
  # Code signature (docs/SECURITY.md): a signed copy of PC Mole only installs updates signed by
  # the same publisher. To tighten that:
  # require_signature: true      # never install an unsigned update
  # trusted_signers: ["0123...ABCD"]   # only these signing certificates (thumbprints)

screenshots:                     # parent-only screenshot on demand (camera entity per user)
  enabled: false
  require_pin: true              # needs the parent PIN (when one is configured)
  users: []                      # empty = every managed user; parents are never captured
  notify_user: true              # the user sees "a parent took a screenshot"
  max_width: 1280
  format: jpeg                   # jpeg (needs Pillow) | png
  save_to_disk: false            # also keep the last `keep` images in %ProgramData%\PC Mole\screenshots

api:                             # local REST/WebSocket API + setup page (docs/API.md); the HA integration uses it
  enabled: false                 # set true for the Home Assistant integration
  host: 127.0.0.1                # 0.0.0.0 for the integration (then a token is mandatory)
  port: 47392
  # token: change-me-12-chars    # required for writes (commands, config edits) and for any access off this PC;
  #                                at least 12 characters when the API is reachable from the network
  # read_token: also-change-me   # can only read; once set, reading from this PC needs a token too
  #                                (without it every user logged in on the PC can read the API)
  # admin_token: a-third-one     # once set, only this token may read / write this file, reload it,
  #                                install an update or run a custom command
  # tls_cert: C:\ProgramData\PC Mole\api-cert.pem   # serve the API over HTTPS
  # tls_key: C:\ProgramData\PC Mole\api-key.pem     # (pcmole.exe make-cert creates the pair)
  allow_config_edit: false       # true: the setup page may edit this file
  # allowed_hosts: [family-pc.lan]   # other names a browser may use for this PC (names only, no port)
  advertise: true               # announce the API on the LAN (mDNS) so Home Assistant discovers the PC

fleet:                           # other PCs' usage from Home Assistant, for shared budgets
  enabled: true

# Apps Home Assistant can launch / close in the users' sessions:
# apps:
#   - name: Minecraft
#     launch: C:\Program Files (x86)\Minecraft Launcher\MinecraftLauncher.exe
#     process: javaw.exe
#     icon: mdi:minecraft
#   - name: Discord
#     process: discord.exe       # close only

# Optional custom buttons exposed to Home Assistant (button.<device>_<name>):
# commands:
#   - name: Mute volume
#     command: nircmd.exe mutesysvolume 1
#     run_as: user               # user -> runs in each active desktop; system -> as service
#     icon: mdi:volume-mute
#   - name: Open homework folder
#     command: explorer.exe C:\Homework
#     run_as: user

agent:
  enabled: true                  # per-session activity agent + tray icon
  tray_icon: true                # show the state icon in each user's system tray
  poll_seconds: 2
  volume_control: true           # volume / mute entities per user
  display_control: true          # a "display" switch per user: turn that seat's monitor off / on
  watchdog_seconds: 90           # restart an agent that runs but has been silent this long (0: never)
  # The agent is what closes a blocked program and enforces focus mode; its user can end it.
  # required: lock | logoff - the seat of a limited user with rules, blocked items or focus mode
  # whose agent has not reported for required_after_seconds is locked (or logged off).  off: time
  # limits go on and the user is flagged, but the rules have nothing to act on meanwhile.
  # required: "off"
  # required_after_seconds: 120

multiseat:                       # several seats in use at once (docs/MULTISEAT.md)
  mode: auto                     # auto: ASTER seats by their name, Hydra Multi-Seat seats while Hydra is on
                                 # aster / hydra: only that one; off: a disconnected session is never a seat
  lock_fallback: logoff          # a seat that cannot be locked when its time is up (action: lock) is
                                 # logged off; none: only report it (event "lock_failed") and keep asking

logging:
  level: INFO

# storage:
#   retention_days: 90           # usage and events older than this are deleted (at least 8)
#   backups: 3                   # copies of the database kept next to it, one per day (0: none). When the
#                                  database is found corrupt, the newest sound copy takes its place - and
#                                  with it what was set from Home Assistant: rules, the block list, limits.

# ======================================================================
# Every other setting, with its default.  The settings above are the ones
# most setups touch; these are listed so that every name PC Mole reads is
# in this file (a test holds the two against each other).
# ----------------------------------------------------------------------
# device:
#   id: ""                         # the PC's id in Home Assistant (default: made from its name). Do not
#                                    change it later: the entities in Home Assistant are tied to it.
#   manufacturer: home-assistant-pc-mole
#   model: Windows PC
#
# telemetry:
#   disk_io: true                  # disk read / write rate sensors
#   battery: true                  # battery sensors (a laptop)
#   devices_interval_seconds: 300  # how often USB devices are looked for (usb_devices)
#   printers_interval_seconds: 60  # how often the printers are asked (printers)
#
# hardware_sensors:
#   lhm_http_url: http://127.0.0.1:8085/data.json   # LibreHardwareMonitor's web server (backend: lhm_http)
#   storage_interval_seconds: 300  # drives are asked this often only (asking wakes them)
#   include: []                    # regular expressions on "hardware/sensor type/name": only these sensors ...
#   exclude: []                    # ... and never these
#   max_sensors: 80                # at most this many sensors (-1: no limit)
#   memory: false
#   controller: false              # fan controllers
#   psu: false
#   battery: false
#
# time_limits:
#   tick_seconds: 5                # how often time is counted and the limits are looked at (0.2 to 60)
#   unblock_on_stop: false         # true: logins are given back whenever the service stops
#   reassert_block_seconds: 300    # how often a login block is made sure of
#   pin_max_attempts: 5            # wrong PINs before the PIN is locked for pin_lockout_seconds
#   parent_pin_sha256: ""          # the older, unsalted form of parent_pin_hash; still accepted
#   users:
#     - name: kevin
#       block_login: true          # false: out of time means logged off, but the login stays open
#       count_locked: false        # true: time with the screen locked counts too
#       idle_threshold_seconds: 600    # the same as idle_threshold_minutes, in seconds
#       rules:
#         - name: Example
#           message: "Not now."    # what the user is told instead of the built-in sentence
#       focus:
#         allow_unknown_sites: false
#         message: "Focus mode is on - this app is not allowed right now."   # your own text is said of a page too;
#                                     # left as it is, a page is told "this page is not allowed"
#       breaks:
#         title: "Time for a short break"
#         message: "Look at something 20 feet (6 m) away for 20 seconds."
#
# activity:
#   display_off_min_idle_seconds: 30   # a display that is off counts as away after this long without input
#   fullscreen_heuristic: true     # an unknown program in full screen is taken for a game
#   track_unmanaged_users: true    # usage statistics also for accounts without a limit
#   history_days: 7                # days in the "time used" history attribute (1 to 60)
#   report_hours: 10               # the "usage in the last N hours" sensor
#   # The lists below have long built-in defaults (pcmole/config.py); setting one replaces it:
#   browsers: [chrome.exe, msedge.exe, firefox.exe]         # programs whose windows are websites
#   games: [javaw.exe, robloxplayerbeta.exe]                # always a game
#   not_games: []                                           # never a game
#   launchers: [steam.exe, epicgameslauncher.exe]           # game launchers: not games themselves
#   game_paths: ['\steamapps\common\']                      # a program from such a folder is a game
#   game_title_patterns: ['^Minecraft', '^Roblox']          # ... or one with such a window title (regular expressions)
#   non_game_fullscreen: [vlc.exe, powerpnt.exe]            # full screen, and still no game
#   media_apps: [vlc.exe, spotify.exe]                      # players: a film in one of them is "watching"
#
# agent:
#   python_path: ""                # the Python that runs the agents (Python install only; default: the service's)
#   heartbeat_seconds: 15          # an agent reports at least this often, also when nothing changed
#   audio_poll_seconds: 6          # how often sound and volume are looked at
#   media_poll_seconds: 6          # ... and what is playing
#   ipc_host: 127.0.0.1            # where the agents reach the service (this PC only)
#   ipc_port: 47391
#   relaunch_backoff_seconds: 15   # the wait before an agent that exited is started again (doubles up to ...)
#   relaunch_backoff_max_seconds: 300
#   log_level: INFO
#
# storage:
#   path: ""                       # the database (default: %ProgramData%\PC Mole\pcmole.db)
#   flush_seconds: 30              # how often what was counted is written to disk
#
# logging:
#   path: ""                       # the folder of the logs (default: %ProgramData%\PC Mole\logs)
#   max_bytes: 2000000             # a log file is rotated at this size
#
# power:
#   wol_broadcast: 255.255.255.255 # where the "wol" command sends its packet
#   wol_port: 9
#
# screenshots:
#   quality: 60                    # JPEG quality (1 to 100)
#   keep: 20                       # images kept per user with save_to_disk
#
# api:
#   push_interval_seconds: 5       # how often the state is pushed to Home Assistant
#
# fleet:
#   peer_timeout_seconds: 180      # a PC Home Assistant stopped reporting is forgotten after this
#
# commands:
#   - name: Example
#     command: example.exe
#     user: kevin                  # run_as: user - only in this user's session (default: every active one)
# apps:
#   - name: Example
#     launch: example.exe
#     user: kevin                  # only in this user's session
'''

EXAMPLE_CONFIG = _load()
