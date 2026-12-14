# Home Assistant PC Mole

PC Mole connects a Windows PC to Home Assistant. It has two parts:

- **The service** (`pcmole.exe`) runs on the PC as a Windows service. It counts the screen time of each user and applies the time limits.
- **The integration** (`custom_components/pcmole`) shows the PC in Home Assistant as a device with entities, actions and device triggers.

PC Mole also works on a PC with multiseat software (**ASTER** or **Hydra Multi-Seat**). On such a PC, each seat has its own session, and the service controls each session separately.

The [terms](docs/TERMS.md) document gives the meaning of the terms in this README and in all other documents.

> [!WARNING]
> - **Keep an administrator account that PC Mole does not control.** The service can sign out users, shut down the PC and block the sign-in of accounts. If a fault occurs, use this account to get access.
> - **If an account cannot sign in, run `pcmole.exe unblock-all` as an administrator.** When you uninstall PC Mole, all accounts can sign in again.
> - **Do not use PC Mole as a security product.** It is a parental control tool. A person with an administrator account or with physical access to the PC can stop it.
> - **Expect changes.** PC Mole is experimental. Settings, entities and behavior can change from one version to the next.
> - **If SmartScreen or an antivirus program shows a warning, read the [antivirus guide](docs/ANTIVIRUS.md).** The executables have no code signature.
> - **Use PC Mole at your own risk.** It comes without a warranty (see [LICENSE](LICENSE)).

## Modes

PC Mole has two modes:

- **Parental mode** (the default). The service applies time limits to the limited users.
- **Workplace mode** (`mode: workplace`). The service records the time of each employee at work programs and websites. It applies no limits, takes no screenshots and records no window titles. See [WORKPLACE.md](docs/WORKPLACE.md).

## What PC Mole does in parental mode

### Time limits

For each limited user, you can set these time limits:

- **Daily limit**: one limit for weekdays, one for the weekend, or one for each day. Unused minutes can go to the next day (`rollover_max_minutes`).
- **Weekly limit**.
- **Allowed hours**: for example, 07:00-20:00. A period can continue after midnight.
- **Sign-in hours** (`sign_in_hours`): outside these hours, the user cannot sign in. At their end, the service signs the user out.
- **Bedtime**: a parent can extend it from Home Assistant. It also extends automatically while a parent is at home.
- **Rules for apps and websites**: a daily or weekly limit, allowed hours, or a full block. Examples: "30 minutes of YouTube on weekdays", "never TikTok".

Before the time ends, the tray icon shows warnings. After the grace period, the service signs the user out, locks the session or shuts down the PC (the `action` setting). Then it blocks the sign-in of the user until the user has time again.

### More control from Home Assistant

- **Bonus minutes** and **reward buttons** ("Homework done: +30 minutes"), with a daily maximum.
- **Requests for more time**: the user asks from the tray icon. A parent accepts or refuses the request in Home Assistant.
- **Focus mode**: for a period, only the apps and websites on a list are allowed. Focus mode can also follow a schedule.
- **Pause**: the user cannot use the PC for some minutes or until a time. The pause ends automatically.
- **Profiles**: named sets of time limits, for example "holiday" or "exams". A parent selects a profile, or a calendar (`profile_schedule`) selects it.
- **Parent PIN**: Home Assistant must send the PIN before it gives a limited user more time. Less time never needs the PIN.
- **Weekly summary**: the total of last week, the minutes of each day, and the top apps, games and websites.

The service keeps all limits, minutes and changes in a database on the PC. A restart of the PC or of the service does not change them.

### Presence

The service finds out if a person is at each seat. It uses no camera. It uses these signals:

- keyboard, mouse and game controller input;
- audio, full-screen video and media that plays;
- the power state of the monitor and the screen saver;
- the presence state that Windows reports.

The result for each seat is `active`, `passive`, `idle` or `away`. For example, a user who watches a film is `passive`, not `idle`. See [PRESENCE.md](docs/PRESENCE.md).

### Break reminders

After 20 minutes of screen use, the tray icon tells the user to look away for 20 seconds (the 20-20-20 rule). `config.yaml` sets the times. A parent can switch the reminders on or off for each user in Home Assistant.

### PC data

The service sends this data to Home Assistant:

- CPU, memory and disk use, disk and network speed, GPU load and temperature, battery and uptime;
- the top processes by CPU and by memory;
- the IP address, the MAC address, the USB devices, the removable drives and the printers;
- the status of Windows Update, with buttons to check for updates and to install them;
- the users that are signed in, and if a person uses the PC now;
- with LibreHardwareMonitor: temperatures, fan speeds, power and voltages of the CPU, GPU and motherboard.

### Control

From Home Assistant, you can:

- shut down, restart, put to sleep or hibernate the PC, and cancel a shutdown;
- lock all sessions, or sign out or lock one user;
- send a message to all users or to one user;
- set the volume of each user, and switch the display of a seat off and on;
- start and close apps in the session of a user;
- run your own commands, as LocalSystem or in the session of a user;
- wake other PCs with Wake-on-LAN.

### Activity statistics

The service records the time at games and at websites, the current app and website, and the media that plays. It also keeps the top apps, the top websites and the time in each category (video, social, education and others) for 7 days.

To find the website, the agent reads the address bar of the browser with UI Automation. It only reads, and only when the window in front changes.

### Screenshots

A parent can ask for a screenshot of the screen of a limited user. This function is off by default. When it is on, the parent PIN is necessary, the user gets a message, and the service never takes screenshots of parents. See `screenshots:` in [config.example.yaml](config.example.yaml).

### Tray icon and the "My time" page

Each user gets a tray icon. It shows the connection state and the time that is left today. From the tray icon, a limited user can:

- open the **My time** page: the time left, the open hours, the rules, and why the service closed an app;
- ask for more time;
- type a **code** for more time that a parent reads from an authenticator app. This works also when Home Assistant is not available.

The texts for the user are in English, Hungarian, German, French or Spanish. A family can also write its own texts. See [TRAY.md](docs/TRAY.md).

### Tamper resistance

A limited user with a standard account cannot stop, pause or delete the service. Administrators keep full control. The service tells Home Assistant when:

- a user ended or stopped the agent, the agent sent false reports, or a user changed the clock or the time zone;
- the service itself does not work correctly;
- `config.yaml` does not load;
- the account of a limited user is an administrator account.

Home Assistant shows each of these as a repair, with the steps to do. For all protections, see [SECURITY.md](docs/SECURITY.md).

## How the parts work together

```
Home Assistant                   pcmole service (LocalSystem, session 0)
  PC Mole integration ◄─ WS/REST ─►│  time counting · rules · presence · sign-in block
  (entities, actions,              │  PC data · hardware sensors · power
   device triggers, events,        │  entity catalog · local API and setup page
   "All PCs" roll-up)              │  shared budgets (usage of the other PCs, through Home Assistant)
                                   │
                                   └─ socket on 127.0.0.1 ─► one agent in each session
                                      (runs as the user of the session)
                                      window in front · idle time · controller · display state
                                      audio and volume · website · media · tray icon
                                      close an app or a tab · screenshot (on request)
```

The service runs as LocalSystem. Thus it can start programs in the sessions of users, sign out users and change the logon hours of accounts. It cannot see the desktop of a user, so it starts an agent in each session.

The agent reports the activity of its session to the service over `127.0.0.1`, with a token for each start. The agent applies no limits itself. If a user ends the agent, the service starts it again, and the time continues to count.

**PC Mole does not need Home Assistant to apply the limits.** The service counts the time and blocks the sign-in on the PC itself. If Home Assistant or the network is not available, the limits continue. When the connection comes back, Home Assistant gets the current state. See [HOMEASSISTANT.md](docs/HOMEASSISTANT.md).

For the full design, see [ARCHITECTURE.md](docs/ARCHITECTURE.md). For ASTER and Hydra Multi-Seat, see [MULTISEAT.md](docs/MULTISEAT.md).

## Install the service on Windows

You need Windows 10 or 11 (64-bit). Use the standalone version. It needs no Python installation.

1. Download `pcmole-<version>-windows-x64.zip` from the [Releases](https://github.com/cslehel/home-assistant-pc-mole/releases) page.
2. Right-click the zip file, select **Properties**, tick **Unblock** and click **OK**.
3. Extract the zip file and double-click **install.cmd**.
4. Allow the administrator prompt.
5. In Notepad, enter your users in `C:\ProgramData\PC Mole\config.yaml` and save the file.
6. Double-click **install.cmd** again.

The installer copies the program to `C:\Program Files\PC Mole`, installs the service with tamper resistance and starts it. At the end, it shows the token for Home Assistant.

GitHub Actions builds the zip file from the source code of this repository ([build workflow](.github/workflows/build.yml), [release workflow](.github/workflows/release.yml)). Nobody builds a release by hand. The integration contains no executables.

- **To update**, run **install.cmd** of the new version. Or use the "PC Mole update" entity in Home Assistant. The settings and the statistics stay.
- **To uninstall**, run **uninstall.cmd**. All accounts can sign in again.
- **To see all commands**, run `"C:\Program Files\PC Mole\pcmole.exe" help`.

For the Python install and for all details, see [INSTALL.md](docs/INSTALL.md).

## Connect the PC to Home Assistant

You need Home Assistant 2024.3 or later.

1. In Home Assistant, open **Settings → Marketplace** and install **PC Mole**. Before Home Assistant 2026.11, use **HACS**.
2. If PC Mole is not in the list, add this repository as a custom repository of the type *Integration*:

   [![Open your Home Assistant instance and open this repository.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=cslehel&repository=home-assistant-pc-mole&category=integration)

3. Restart Home Assistant.
4. Open **Settings → Devices & services**. The PC shows as *Discovered*.
5. Click **Add** and enter the token.

Home Assistant then shows the PC as a device with all its entities, the `pcmole.*` actions and the device triggers. If you do not use the Marketplace or HACS, copy `custom_components/pcmole/` to `config/custom_components/`.

The standalone installer opens the local API for Home Assistant: it writes the token, the HTTPS certificate and the firewall rule. For the Python install, see [INSTALL.md](docs/INSTALL.md).

For the entities, the actions, dashboard cards and automations, see [HOMEASSISTANT.md](docs/HOMEASSISTANT.md).

## Configuration

The file [config.example.yaml](config.example.yaml) shows all settings, with comments. The service reads `config.yaml` again when the file changes. This example shows the most important settings:

```yaml
api:                           # for the integration (pcmole setup-api writes this part)
  enabled: true
  host: 0.0.0.0
  token: paste-the-output-of-pcmole-api-token   # a token of 12 characters or more
  # read_token: other-secret   # read-only token; with it, reads on the PC itself also need a token

time_limits:
  parent_pin: "1234"           # Home Assistant gives more time only with this PIN
  # time_zone: Europe/Budapest # the days start at midnight in this zone
  rules:                       # rules for all limited users
    - {name: TikTok, sites: [tiktok.com], blocked: true}
  users:
    - name: kevin              # the Windows account name
      daily_limit_minutes: { weekdays: 90, weekend: 180 }
      weekly_limit_minutes: 600
      rollover_max_minutes: 30
      allowed_hours: 07:00-20:00
      sign_in_hours: 07:00-20:30
      bedtime: { weekdays: "20:30", weekend: "21:30" }
      wake_time: "07:00"       # the night ends at this time (06:00 by default)
      bedtime_parent_extension_minutes: 60
      count_idle: false        # idle and away time does not count
      action: logoff           # sign out (or: lock, shutdown)
      rules:
        - {name: YouTube, sites: [youtube.com], daily_limit_minutes: 30, weekly_limit_minutes: 150}
      focus: { allow_apps: [winword.exe], allow_sites: [khanacademy.org] }
    - name: dad
      unlimited: true          # statistics only, no limits
```

## Documents

| Document | Contents |
|---|---|
| [TERMS.md](docs/TERMS.md) | The meaning of the terms in all documents |
| [INSTALL.md](docs/INSTALL.md) | Install, update and uninstall the service; the commands |
| [HOMEASSISTANT.md](docs/HOMEASSISTANT.md) | The integration: setup, entities, actions, device triggers, examples |
| [TRAY.md](docs/TRAY.md) | The tray icon, the "My time" page and the texts for the user |
| [PRESENCE.md](docs/PRESENCE.md) | How the service finds out if a person is at a seat |
| [MULTISEAT.md](docs/MULTISEAT.md) | ASTER and Hydra Multi-Seat |
| [WORKPLACE.md](docs/WORKPLACE.md) | Workplace mode |
| [SECURITY.md](docs/SECURITY.md) | Tamper resistance and protection of the data |
| [ANTIVIRUS.md](docs/ANTIVIRUS.md) | Warnings from antivirus programs and SmartScreen |
| [API.md](docs/API.md) | The local API |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | The design of the service and of the integration |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | Tests, builds and releases |
| [PUBLISHING.md](docs/PUBLISHING.md) | How to publish PC Mole in the Marketplace |
| [ROADMAP.md](docs/ROADMAP.md) | The features and the ideas for later |
| [tools/usersim/README.md](tools/usersim/README.md) | The user simulator |
| [CHANGELOG.md](CHANGELOG.md) | The changes in each version |

## Development

```bash
pip install -r requirements-dev.txt
pytest                         # the service tests: on any operating system, with fake Windows parts

# the integration tests need the test harness of Home Assistant (see docs/DEVELOPMENT.md)
pip install pytest-homeassistant-custom-component PyTurboJPEG tzdata
pytest tests_ha
```

The tests of the service run without Windows. They cover the time counting, the rules, presence, the parent PIN, the shared budgets, the configuration, the database, the local API and the update. On 2026-12-14, 1,671 tests passed and pytest skipped 1 test. The integration tests run against the newest Home Assistant and the oldest supported version (2024.3). They run on each push and each Monday. See [DEVELOPMENT.md](docs/DEVELOPMENT.md).

## License

MIT. See [LICENSE](LICENSE).
