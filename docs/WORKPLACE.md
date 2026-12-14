# Workplace mode

PC Mole has two modes. One line in `config.yaml` selects the mode:

```yaml
mode: parental     # time limits and parental control (the default)
mode: workplace    # activity statistics of employees
```

In **workplace mode**, PC Mole records how employees use their working time at a PC:

- the time at **work** programs and websites;
- the time at **other** programs and websites;
- the **idle**, **away** and **locked** time.

PC Mole limits nothing, blocks nothing, takes no screenshots and records no window titles or page addresses. The tray icon always tells the employee that PC Mole records the activity. From the tray icon, each employee can open their own figures. For the meaning of the terms, see [TERMS.md](TERMS.md).

> [!IMPORTANT]
> **Before you switch on this mode, check the rules where the PC is.** Laws control the monitoring of employees. In the EU, the GDPR and national labor law apply. This page describes what the software does. It is not legal advice.
>
> Typical duties are:
>
> - a legal basis. This is usually legitimate interest, because consent between employer and employee is rarely free;
> - written information to the employees **before** the recording starts;
> - only the necessary data, for the shortest possible time;
> - often a data protection impact assessment and a consultation with the works council or the union.

## What PC Mole records and what it does not record

| Recorded | Never recorded |
|---|---|
| When somebody is signed in, and if the person is at the PC: active, idle (no input for a time), away, screen locked | Screenshots |
| The name of the program in front (`excel`) | Window titles, document names, file names |
| In a browser: the website (`github.com`) | Page addresses (paths, searches, query strings) |
| The time each day at work programs and websites, and at other programs and websites | What the employee types, the titles of music or videos |

The agent removes the window titles and page addresses **in the session of the employee**, before it sends data to the service. The service removes them again from all data that arrives. Thus they never go into the database, to Home Assistant or to the service log. The name of the website stays, because PC Mole finds the work websites by this name.

The service keeps the figures for `storage.retention_days` (90 days by default) and then deletes them. Set the value as low as you need. The period that you must keep the data is often shorter. The minimum is 8 days.

## Configuration

```yaml
mode: workplace

workplace:
  # what counts as work
  work_apps: [excel.exe, winword.exe, outlook.exe, ms-teams.exe, code.exe]
  work_sites: [office.com, sharepoint.com, github.com]   # subdomains included
  work_categories: [reference]       # website categories from activity.site_categories
  unknown_sites_are_work: false      # a browser page with an address that the agent cannot read
  # when
  work_hours: {mon-fri: "08:00-17:00"}   # outside these hours, PC Mole records nothing
  # whom
  exclude_users: [administrator]     # never recorded (IT and service accounts)
  # users: [anna, bob]               # only these (default: all other users)
  # the figures of each employee
  my_data: true
  my_data_port: 47393                # on 127.0.0.1 only
  # notice: "..."                    # the tray icon shows it once a day
```

- **PC Mole judges a browser by its website**, not by the browser program. With `work_sites: [github.com]`, `github.com` and `gist.github.com` are work, and `youtube.com` is not. A browser in `work_apps` only covers its windows without a page: a new tab, its settings.
- **Work websites more specific than the registrable domain** (`docs.google.com`, not all of `google.com`) need `activity.url_method: uia`. This is the default.
- **`work_hours`** works like `allowed_hours`: `"08:00-17:00"` each day, or for each day (`{mon-fri: "08:00-17:00", sat: "09:00-12:00"}`). A day that is not in the list is a day off. A night shift can continue after midnight (`"22:00-06:00"`). Without `work_hours`, PC Mole records the activity while somebody is signed in.
- **`exclude_users` and `users`**: PC Mole does not record excluded accounts at all, and they do not show in Home Assistant.
- **`time_limits:`**: the section stays in the file, but it is not in force. When you change back to `mode: parental`, it applies again.

`work_hours` can also be one line, as Home Assistant writes it: `work_hours: "mon-fri 08:00-12:00, 13:00-17:00; sat 09:00-12:00"`. A day that the line does not name, or a day with `off`, is a day off.

`pcmole.exe check-config` shows what PC Mole records, for whom and when, as `config.yaml` says. Home Assistant can change the lists and hours after that (see below). The **Work programs and websites** sensor of the PC shows the settings in force.

## Change the work settings from Home Assistant

You can change what counts as work, and the work hours, from Home Assistant without a change to `config.yaml`. This is an admin request, like a reload of the configuration:

- **With `api.admin_token` on the PC**, only that token can do it. Enter it in the integration in place of `api.token`. `api.token` gets the answer "this needs the PC's admin token".
- **Without an admin token**, `api.token` can do all requests.

See [HOMEASSISTANT.md](HOMEASSISTANT.md) and [API.md](API.md#authentication). In Home Assistant, only an administrator or an automation can use the action.

```yaml
action: pcmole.set_workplace
data:
  add: [code.exe, gitlab.com]         # programs (name.exe) or websites, one at a time
  remove: [spotify.exe]
  work_hours: "mon-fri 08:00-17:00; sat 09:00-12:00"   # or "always"
  # work_apps / work_sites / work_categories: replace a full list
  # reset: true                       # all values back to config.yaml (or a list of the fields)
```

Only the fields that you give change. The PC has entities for the same changes:

- **Work programs and websites** (a sensor): the lists, the hours and the values from Home Assistant as attributes;
- **Work hours** (a text field): the hours on one line;
- **Add work program or website** and **Remove work program or website** (text fields);
- **Reset work settings to config.yaml** (a button).

When you send the action to the device **PC Mole (all PCs)**, it changes each PC.

- **Storage**: the PC keeps the changes after a restart. A list (or the hours) from Home Assistant replaces the value of `config.yaml`, also after the file changes, until you reset it. The PC does not store a value that is the same as in `config.yaml`.
- **Start**: a change applies from that moment. The service does not count the recorded days again.
- **Event log**: the PC records each change (`workplace_set`, with the new value) and fires the `workplace_changed` device trigger.
- **Employees**: the employees see the lists and hours in force on their **My activity** page. When the work hours change, the tray icon tells them the new hours.
- **Empty work hours**: the PC refuses an empty work hours text. It does not read it as "always". Thus an empty field by mistake cannot make the recording longer.

## What the employee sees

- **The tray icon** is always there in workplace mode. The service ignores `agent.tray_icon: false`. The icon is **violet** while PC Mole records the activity, and **slate blue** outside the work hours. Its tooltip and the first line of its menu tell which.
- **A notice** shows as a balloon at the first sign-in of each day, and again when its text changes. The default text tells what PC Mole records and what it does not record. To set your own text, use `workplace.notice` (at most 255 characters). When the work hours change, a balloon gives the new hours.
- **My activity...** in the tray menu opens the figures of the employee in the browser. **What is recorded** shows the notice again.

The **My activity** page shows:

- today and the last 7 days: work, other, idle, away and locked time;
- the week until today;
- the programs and websites of today, and how PC Mole counted each;
- what counts as work, the work hours, and how long PC Mole keeps the figures.

A small web server of the service supplies the page. It listens only on `127.0.0.1` (`workplace.my_data_port`), so other computers cannot reach it.

When an employee selects **My activity**, the agent asks the service for a link. The service takes the employee from the session of the agent, not from the data of the agent. The link contains a random token, works for 8 hours, and stops at a restart of the service. The page removes it from the address bar immediately. Each employee sees only their own figures, also on a multiseat PC with several employees at the same time.

## What the employer sees

Home Assistant gets these entities for each recorded employee:

| Entity | Contents |
|---|---|
| *work time today* | The minutes at work programs and websites. Attributes: the idle, away, locked and unknown minutes of today, the work, other and idle minutes of this week, and if the recording is on now. |
| *non-work time today* | The minutes at all other programs and websites. Attributes: these programs and websites, the longest first. |
| *idle time today*, *away time today* | As in parental mode. |
| *usage in the last N h* | The programs and websites of the last hours (names only). |
| *status*, *presence*, *activity*, *current app*, *current website*, *logged in* | As in parental mode, without the window title and the page address. |

The employer also gets the controls that are not parental: volume, display, sign-out, lock and message. The PC gets these items:

- a *Mode* sensor (diagnostic);
- the **PC Mole mode** select (see [Change the mode](#change-the-mode));
- the work settings entities above;
- the `mode_changed` and `workplace_changed` device triggers.

In workplace mode, the local API needs a token for each read, also from the PC itself. Otherwise one employee can read the figures of another employee from `http://127.0.0.1:47392/api/users`.

## What is off

In workplace mode, these functions are off:

- time limits, allowed hours, bedtime and the sign-in block;
- rules for apps and websites, and block lists;
- focus mode, break reminders, rewards and requests for more time;
- profiles, the parent PIN and screenshots.

The integration does not make their entities. The PC refuses their commands (`add_minutes`, `block`, `focus`, `screenshot` and others) with "this PC is in workplace mode". The agent also refuses a screenshot request, from each sender.

## Change the mode

Change `mode:` in `config.yaml` and save the file. The service applies the change without a restart:

- the agents restart with the new settings;
- Home Assistant gets the new entities;
- the **My activity** server starts or stops.

You can also change the mode from Home Assistant, with the **PC Mole mode** select of the PC (*parental* or *workplace*). It is a configuration entity. It is disabled until you enable it (**Settings → Devices & services → PC Mole →** the PC **→ Entities**), because workplace mode switches off all parental control.

- **Token**: to select a mode, you need the admin token (`api.admin_token`; without one, `api.token`). This also applies when `api.allow_config_edit` is off.
- **config.yaml**: the service changes only the `mode:` line of `config.yaml`. Its comment and all other lines stay. Then the service applies the file as after an edit by hand. Thus the file always shows the mode in force.
- **If the service cannot change the line safely** (for example, `mode:` is in the file two times), it writes nothing. The answer tells you to change the line by hand.
- **Local API**: `{"action": "set_mode", "mode": "workplace"}` does the same.
- **Event log**: the PC records `mode_set`, then `mode` with the `mode_changed` trigger.

When the mode changes to workplace, the service opens the sign-in again for the accounts of `time_limits:` that it blocked. It also gives back the logon hours that an administrator set for these accounts before the first block. This occurs once, also when the change occurs while the service does not run. `pcmole.exe unblock-all` does the same by hand.

## Limits

- **Administrator accounts**: an employee with an administrator account can stop the service or the agent, as in parental mode (see the warnings in the README). Give the employees standard accounts.
- **Accuracy**: the figures are approximate. The service counts in steps of a few seconds. It judges idle and away time by input, sound, full-screen video and the display (see [PRESENCE.md](PRESENCE.md)).
- **Browsers**: the agent reads websites through UI Automation from the browsers in `activity.browsers`. A browser that is not in the list counts as a normal program. A page with an address that the agent cannot read counts as other, or as work with `unknown_sites_are_work`.
- **Domains**: the statistics group websites by registrable domain (`google.com`). On the **My activity** page, such a website can show as *partly work* when only a part of it (`docs.google.com`) is on the work list. The work and other totals always use the full host name.
