# Home Assistant integration

The integration connects a PC to Home Assistant through the local API of the service. The PC sends its state over a WebSocket. The integration sends commands over REST. Home Assistant finds the PC on the network with mDNS. For the meaning of the terms, see [TERMS.md](TERMS.md).

The examples on this page use a PC with the name "Family PC" and a limited user with the name "Kevin". Thus the entity IDs start with `family_pc_kevin_`.

The YAML examples use the syntax of Home Assistant 2024.10 and later. For an earlier version, change the examples:

- Before 2024.10, write `trigger:` with `platform:`, `condition:` and `action:` in place of `triggers:` with `trigger:`, `conditions:` and `actions:` ([2024.10 release notes](https://www.home-assistant.io/blog/2024/10/02/release-202410/)).
- Before 2024.8, write `service:` in place of `action:` in each step that calls an action ([2024.8 release notes](https://www.home-assistant.io/blog/2024/08/07/release-20248/)).

## Move from PC Link

PC Mole had the name PC Link before version 0.7.0. PC Mole is a different integration, with the domain `pcmole`. To move, do these steps:

1. Update the service on each PC to version 0.7.0 or later.
2. In Home Assistant, remove the PC Link entries and the folder `custom_components/pclink`.
3. Install the PC Mole integration and restart Home Assistant.
4. Add each PC again, with its current token.

The entities keep their names. Only the names with the product name change: `..._pc_link_update` becomes `..._pc_mole_update`. The actions are `pcmole.*` and the event is `pcmole_event`. If a PC still runs PC Link, the integration does not add it: it reports the service as too old.

## Setup

### Step 1: Open the local API on the PC

The standalone installer opens the local API for Home Assistant. It makes a token, an HTTPS certificate and the firewall rule, and shows the token at the end. To see the token again, run `pcmole.exe setup-api --show`.

For a Python install, run this command as administrator:

```powershell
python -m pcmole setup-api
```

The command writes the settings to `config.yaml`, restarts the service and shows the token. It keeps an existing token and certificate, so you can run it again at any time. These options change its behavior:

- `--new-token` and `--new-cert` replace the token and the certificate. Then enter the new values in Home Assistant.
- `--no-tls` keeps HTTPS off.

A Python install also needs the firewall rule:

```powershell
New-NetFirewallRule -DisplayName "PC Mole API" -Direction Inbound -Protocol TCP -LocalPort 47392 -Action Allow -Profile Private
```

To write the `api:` section by hand, use `pcmole api-token` and `pcmole make-cert`. They show the parts.

### Step 2: Install the integration

1. In Home Assistant, open **Settings → Marketplace**. Before Home Assistant 2026.11, open **HACS**.
2. Search for **PC Mole** and install it.
3. If PC Mole is not in the list, select **⋮ → Custom repositories**. Add `https://github.com/cslehel/home-assistant-pc-mole` as *Integration*.
4. Restart Home Assistant.

If you do not use the Marketplace or HACS, copy `custom_components/pcmole/` to `config/custom_components/` and restart Home Assistant.

### Step 3: Add the PC

1. Open **Settings → Devices & services**.
2. If the PC is in the same network, it shows as **Discovered**. Click **Configure** and enter the token.
3. If the PC does not show, select **Add integration → PC Mole**. Enter the IP address or the host name, the port and the token.

Home Assistant then shows a device with the name of the PC and all its entities. When you add a user, a rule, an app or a hardware sensor to `config.yaml`, the entities show automatically. Home Assistant needs no restart. When you remove an item, its entities become unavailable immediately, and the integration deletes them after 10 minutes.

### Select the token

The integration needs a token that can send commands. It refuses `api.read_token`. Enter one of these tokens:

| Token | What Home Assistant can do with it |
|---|---|
| `api.token` | All functions on this page, for example limits, bonus minutes, focus mode, rules, profiles, lock, sign out, power, messages, screenshots and requests for more time. If the PC has an `api.admin_token`, the functions in the next row are not available. |
| `api.admin_token` | All functions of `api.token`, and: the buttons for your own commands (`commands:` in `config.yaml`), `pcmole.launch` with a command line, **Reload configuration** and `pcmole.reload_config`, the installation of a PC Mole update, and in workplace mode the work settings ([WORKPLACE.md](WORKPLACE.md#change-the-work-settings-from-home-assistant)). |

Without `api.admin_token`, the PC has only one token, and this token can do all functions.

With `api.token`, the admin functions fail with the message "this needs the PC's admin token (api.admin_token)". The other functions continue to work, and Home Assistant does not ask for a new token. The update entity shows the new version, but without the **Install** button.

To use the admin functions from Home Assistant, enter the admin token. Use **Reconfigure**, or add the PC again on Home Assistant 2024.3. The choice is yours. With `api.token`, a person who controls Home Assistant cannot run your own commands or replace the service.

### Change the token or the address

If the token on the PC changes, Home Assistant asks for the new token.

To change the address, use **Reconfigure**. Home Assistant 2024.3 has no **Reconfigure** menu: there, add the PC again with its new address, and the existing entry takes it. You can paste the address as the browser shows it, for example `http://192.168.1.5:47392/`.

You can leave the token field of **Reconfigure** empty in two cases only:

- the address stays the same;
- the PC must show the certificate with the pinned fingerprint.

For all other addresses, type the token again. Thus the token never goes to an address that did not prove that it is the PC. The dialog shows how the PC connects now: with a pinned fingerprint, with HTTPS without a fingerprint, or with plain HTTP.

### If the PC announces a new address

The integration never moves a configured PC to a new address because of an mDNS announcement. Each device on the network can send such an announcement.

If the PC is not available at its address and announces a different address, a **repair** shows in **Settings → System → Repairs**. The repair contains the new address. To accept it, do these steps:

1. Examine the new address.
2. Enter the token again.
3. Click **Submit**.

The repair takes only the address and the port from the announcement. HTTPS and the pinned certificate stay. The integration uses the stored token again only if the pinned certificate stays: then only the real PC can answer. When the PC connects again, the repair goes away. A fixed address for the PC prevents this problem.

### If a different PC answers

At each connection, the integration checks the `device.id` of the PC that answers. If a different PC with PC Mole answers at the address, the integration ignores it:

- it reads no data from that PC and sends no commands to it;
- it removes no entities;
- the entities of the entry become unavailable;
- a repair names the two PCs and asks for the correct address.

For example, this occurs if two PCs with the same token change addresses. If you change `device.id` on a PC, the same occurs: remove the entry and add the PC again.

### HTTPS

If the PC has `api.tls_cert` and `api.tls_key`, the local API uses HTTPS. `setup-api` sets them (see [SECURITY.md](SECURITY.md)).

- **For a discovered PC**, the announcement contains the fingerprint of the certificate. The confirmation dialog shows this fingerprint, or "HTTP, not encrypted". Before you enter the token, compare the fingerprint with the output of `setup-api` on the PC. Each device on the network can send an announcement.
- **For a PC that you add by hand**, switch on **HTTPS** and paste the SHA-256 fingerprint from `setup-api`. The integration then accepts only that certificate. A self-signed certificate needs this.
- **For a PC that changed from HTTP to HTTPS**, use **Reconfigure**: switch on HTTPS and enter the fingerprint. An announcement never changes a configured PC.

Without a fingerprint, the integration checks the certificate in the usual way. An authority that Home Assistant trusts must issue it for the host name.

## Actions

Each command is an action with a device picker and an optional `pin` field for the parent PIN. With only one PC, you can omit `device_id`.

| Action | Fields |
|---|---|
| `pcmole.add_minutes` | `user`, `minutes` |
| `pcmole.earn` | `user`, `minutes`, `reason` |
| `pcmole.reward` | `user`, `name` |
| `pcmole.set_limit` | `user`, `scope` (today / weekday / weekend / weekly), `minutes` (empty: the limit from `config.yaml` applies again; `unlimited`: no limit) |
| `pcmole.clear_overrides` | `user` (also removes the sign-in hours from Home Assistant) |
| `pcmole.set_sign_in_hours` | `user`, `start`, `end` (the two, the same each day; neither: the sign-in hours from `config.yaml`). See [Sign-in hours](#sign-in-hours). |
| `pcmole.block` / `pcmole.unblock` | `user`; `block` also takes `minutes` or `until` (a time). Then the pause ends at that time. |
| `pcmole.focus` / `pcmole.focus_off` | `user`, `minutes`, `allow` |
| `pcmole.extend_bedtime` | `user`, `minutes` |
| `pcmole.rule_enabled` / `pcmole.rule_limit` | `user`, `rule`, `enabled` / `minutes` (empty: the configured limit; `unlimited`: no limit), `scope` (today / weekly) |
| `pcmole.set_rule` / `pcmole.remove_rule` | `user`, `rule` and the fields of the rule. See [Change rules from Home Assistant](#change-rules-from-home-assistant). |
| `pcmole.breaks` | `user`, `enabled` |
| `pcmole.notify` | `message`, `title`, `user`, `level` |
| `pcmole.logoff` / `pcmole.lock` | `user` (optional) |
| `pcmole.volume` | `user`, `level`, `muted` |
| `pcmole.display` | `enabled` (on / off), `user` (optional; without it, all seats) |
| `pcmole.screenshot` | `user` |
| `pcmole.launch` / `pcmole.close_app` | `name` or `command` / `process`, `user` |
| `pcmole.power` | `action` (shutdown / reboot / sleep / hibernate / cancel_shutdown), `delay`, `message` |
| `pcmole.wake_on_lan` | `mac`, `broadcast`, `port` |
| `pcmole.pin` / `pcmole.pin_lock` | `pin` |
| `pcmole.parent_present` | `present` |
| `pcmole.block_item` | `user`, `item` (a program or a website) |
| `pcmole.unblock_item` | `user`, `item` (or `all`) |
| `pcmole.usage_report` | `user`, `hours` (gives back the report) |
| `pcmole.answer_time_request` | `user`, `approve` (on / off), `minutes` (optional: a different number of minutes). See [Requests for more time](#requests-for-more-time). |
| `pcmole.set_profile` | `profile` (a configured name, or `normal`), `user` (optional; without it, all users with that profile). See [Profiles](#profiles). |
| `pcmole.reload_config` | |
| `pcmole.set_workplace` | Workplace mode, admin token: `work_apps`, `work_sites`, `work_categories` (full lists), `work_hours` (one line, for example `mon-fri 08:00-17:00`, or `always`), `add`, `remove` (one program or website at a time), `reset`. See [WORKPLACE.md](WORKPLACE.md#change-the-work-settings-from-home-assistant). |
| `pcmole.command` | `data`: a JSON command from [JSON commands](#free-form-json-commands) (gives back the answer of the PC) |

```yaml
# Give Kevin 20 more minutes (with the PIN, if the PC has a parent PIN)
action: pcmole.add_minutes
data:
  user: kevin
  minutes: 20
  pin: "1234"
```

- **To remove a limit permanently**, use `minutes: unlimited` in YAML. The number field of the action editor cannot hold this value.
- **To use the limit of `config.yaml` again**, leave out `minutes`. `pcmole.clear_overrides` does this for all limits of a user.
- **If the PC refuses an action** (for example "parent pin required"), the action fails with that message. The message shows in the automation trace or in the user interface.

`pcmole.command`, `pcmole.launch` and `pcmole.reload_config` run programs on the PC or change what the PC runs. Thus, in the user interface, only Home Assistant **administrators** can use them. Automations and scripts can use them. All users can use the other actions. On the PC, the parent PIN protects each action that gives more time.

### Targets and several PCs

In place of `device_id`, an action also takes a `target:` with devices, entities of a PC, an area, a floor or a label. Floors and labels need Home Assistant 2024.4 or later.

- **With several PCs as targets**, the integration sends the action to each PC. If one PC fails, the action fails with a message that names the PCs.
- **With a response** (`response_variable:`), the action fails only if all PCs fail. The response contains `results` from the PCs that accepted the action and `errors` (PC ID → message) for the others.

The device **PC Mole (all PCs)** is also a target. The action then goes to each PC that Home Assistant loaded. This works for the actions with the same meaning on each PC:

- `block` / `unblock`, `focus` / `focus_off`, `extend_bedtime`, `breaks`;
- `rule_enabled`, `set_rule` / `remove_rule`, `block_item` / `unblock_item`;
- `notify`, `logoff`, `lock`, `display`, `volume`, `close_app`, `power`;
- `pin` / `pin_lock`, `parent_present`, `usage_report`, `reload_config`.

The integration refuses the other actions for this device. For example, minutes for each PC add up to more time than you gave.

When you set a switch, a number, a select or a text, the entity shows the new value immediately. Then the integration asks the PC for its state and shows the real value.

### If the PC asks Home Assistant to wait

After too many wrong tokens, the PC refuses an address for a time. It answers with HTTP 429 and `Retry-After`, or with `retry_after` in its answer. The integration then sends nothing to that PC and does not poll it until the time ends.

During this time, each action and each entity command fails immediately. The error is "*PC* asked to wait *N* s before it takes commands again". With a response, the response contains `retry_after` (PC ID → seconds) and `errors`.

## Events

The integration fires each event of the PC on the event bus as `pcmole_event`. The event data contains `device_id`, `pc_id`, `pc_name`, `event` and, for user events, `user`. Some events have more fields, for example `minutes` or `reward`. The device triggers use these events.

When the connection comes back, the integration asks the PC for the events that it recorded during the outage. It fires each event that it did not see before, the oldest first, with `replayed: true`. It fires up to 200 events, from the last 24 hours. Thus no event goes missing while Home Assistant restarts. The event "service started" also arrives this way, because it always occurs before the connection.

If an automation must only react to events that occur now, add this condition:

```yaml
condition: "{{ not trigger.event.data.get('replayed', false) }}"
```

## Several PCs

Add each PC as a separate entry. When you add the second PC, the integration adds the device [PC Mole (all PCs)](#the-all-pcs-device). This device shows the totals of each user on all PCs.

With `time_limits.shared_budget: true` on a PC, the integration tells that PC the usage of its users on the other PCs. Thus one limit applies to all PCs (see [Shared budgets across PCs](#shared-budgets-across-pcs)).

The integration keeps the minutes that each PC reported. Thus a PC that is off still counts in the totals of today, also after a restart of Home Assistant. When only one PC stays, the integration removes the device and its entities.

## Diagnostics

**Download diagnostics** on the integration entry gives a file for an issue report. The file keeps the structure, numbers, states and dates of the PC data. It replaces all other text with `**REDACTED**`: names, addresses, programs, websites and messages.

## Privacy

- **Repairs**: the repairs "announced itself at a new address" and "a different PC answers" contain the name and the addresses of the PC. The second repair also contains the name of the other PC. Home Assistant keeps them until you correct the problem. They also show in the diagnostics and repair lists of Home Assistant. Remember this before you share these lists.
- **Recorder**: the recorder does not keep the attributes that change with each push. These are the top processes, the apps, websites and games of today, the history, the presence and activity details, the sessions and the media. The PC names these attributes (`unrecorded_attributes` in its entity catalog). Their current values are available for templates and dashboards.
- **Parent PIN**: the PIN goes into the `call_service` event when you type it in the **Parent PIN** entity. It also goes there when you give it as `pin` to an action. The recorder keeps events. The entity itself never shows the PIN.

To keep the PIN out of the database, exclude the entity and the event:

```yaml
recorder:
  exclude:
    entities:
      - text.family_pc_parent_pin
    event_types:
      - call_service
```

If you exclude `call_service`, the logbook no longer shows any action. For automations, keep the PIN in `secrets.yaml`: `pin: !secret pcmole_pin`.

## Entities

Home Assistant shows all entities of a PC under one device with the name of the PC.

### PC entities

- `sensor` for the hardware: CPU use and frequency, memory, swap, the use and free space of each disk.
- `sensor` for the data rates: disk read and write, network up and down.
- `sensor` for the GPU and the battery: GPU load, memory, temperature and power, battery level.
- `sensor` for the system: last boot, uptime, processes, IP address, MAC address, signed-in users, active sessions.
- `sensor` **Top process (CPU / memory)**, with the top list as attributes (`telemetry.top_processes: N`).
- `sensor` **USB devices** (the list as an attribute), **Removable drives**, **Printer** (the state of each printer as attributes), **Print jobs** (`telemetry.usb_devices`, `telemetry.printers`).
- `sensor` **Windows updates pending** (the titles as attributes), `binary_sensor` **Reboot pending**, `sensor` for the last update check. `button` **Check for updates** and, with `allow_install`, **Install updates** (`windows_update:`).
- `binary_sensor`: someone uses the PC, **Someone is at the PC** (presence), battery charges, **Parent PIN unlocked**.
- `binary_sensor` **Monitored account is an administrator** (a problem sensor). The `accounts` attribute names the accounts. Such an account can stop PC Mole: make it a standard account.
- `text` **Parent PIN** (a password field; see [Parent PIN](#parent-pin)), and a message to all users.
- `switch` **Time limits** (on or off for all users) and **Parent at home** (extends the bedtime; set it from a presence automation).
- `switch` **User simulator relay**, for tests with the [user simulator](../tools/usersim/README.md). See [The simulator relay](#the-simulator-relay).
- `select` **PC Mole mode**: *parental* or *workplace*. See [The mode select](#the-mode-select).
- `button`: shut down, restart, sleep, hibernate, cancel shutdown, lock all sessions, **Reload configuration**, **Launch / Close <app>** for each entry in `apps:`, and your own commands.
- `sensor` for each hardware sensor (temperatures, fans, power).
- `update` **PC Mole update** and the button **Check for PC Mole update**. See [The update entity](#the-update-entity).
- `button` **Wake up**. See [The Wake up button](#the-wake-up-button).

#### The simulator relay

The **User simulator relay** switch is off and disabled until you enable the entity. While it is on, the admin token can control a simulator in the session of a user, through the local API. To switch it on, enter `api.admin_token` in the integration. The switch goes off automatically after 8 hours. The `until` attribute shows when.

#### The mode select

The **PC Mole mode** select is disabled until you enable the entity, because workplace mode switches off all parental control. To select a mode, you need the admin token. The PC then changes the `mode:` line of its `config.yaml`. See [WORKPLACE.md](WORKPLACE.md#change-the-mode).

#### The update entity

The **PC Mole update** entity shows the installed version and the latest release on GitHub. It has an **Install** button for the standalone version, if `updates.allow_install` is not `false`.

The PC checks for a release every `updates.check_interval_hours` and downloads it itself. The download must agree with the SHA-256 checksum that GitHub publishes. A copy with a code signature accepts only a release with a signature of the same publisher (see [SECURITY.md](SECURITY.md#code-signature-of-an-update)).

If an update fails or the PC refuses it, the attributes give the reason: `status` (`error`), `error` and `signature`. The other attributes are `last_check`, `can_install`, `auto_install`, `repository` and `last_install`. To install new releases automatically, set `updates.auto_install: true`. The service restarts during the update, so the PC is unavailable for a short time. A private repository needs `updates.github_token`.

#### The Wake up button

The **Wake up** button makes Home Assistant send a Wake-on-LAN packet to the network card of the PC. The integration keeps the MAC address and the entities of the PC. Thus the button also works after a restart of Home Assistant while the PC is off.

For Wake-on-LAN, do these steps:

1. Enable Wake-on-LAN in the BIOS or UEFI of the PC.
2. Enable Wake-on-LAN in the settings of the network adapter.
3. Make sure that Home Assistant is in the same network. In a container, use host networking.

### Entities of each limited user

- `sensor` for presence and activity: status, **presence**, **idle time today**, **away time today**, activity, current app, current website, **now playing**.
- `sensor` for the usage: **usage in the last 10 h**, **blocked apps and websites**.
- `sensor` for the time used: time used today, gaming today, browsing today, **time used this week**, **continuous screen time**.
- `sensor` for the time left: time remaining, daily limit, **weekly time remaining**, **rolled-over minutes**, **earned today**, **bedtime tonight**, **focus time remaining**.
- `sensor` for each rule, with the state `ok`, `used_up`, `blocked`, `outside_hours` or `off`, and the details as attributes. A rule with a limit also has a `<rule> remaining` sensor. A rule with a weekly limit also has a `<rule> remaining this week` sensor.
- `binary_sensor`: logged in, login blocked, within allowed hours, **past bedtime**.
- `number` for the limits: limit today, weekday limit, weekend limit, **weekly limit**, `<rule> limit today`, `<rule> weekly limit` (0 means no limit).
- `number` for more time: bonus today, **add minutes** (it adds the minutes and goes back to 0), **bedtime extension**, **focus duration**.
- `number` **volume**.
- `button`: +15 min, +30 min, one **reward** button for each `rewards:` entry, **bedtime +30 min**, **take screenshot** (when `screenshots.enabled`), log off, lock.
- `time`: **sign-in from** and **sign-out at**, the [sign-in hours](#sign-in-hours) of today. They show *unknown* if the user has no sign-in hours.
- `switch`: limit enabled, access paused, **focus mode**, **break reminders**, **muted**, **display**, `<rule> rule` (switches a rule on or off).
- `camera` **screenshot**: the last screenshot (when screenshots are enabled).
- `text`: message to this user, **block app or website**, **unblock app or website**.

The **presence** sensor has the state `active`, `passive`, `idle` or `away`, with the reason and the signals as attributes. See [PRESENCE.md](PRESENCE.md).

The **usage in the last 10 h** sensor gives the minutes in apps, games and websites, and the presence minutes, as attributes.

The **display** switch turns the monitor of the seat off and on. It needs the agent and `agent.display_control`.

### Unlimited users

An unlimited user (for example a parent) gets the statistics entities: presence, idle and away time, the usage report, now playing, volume and display. The user gets no limit controls and no block list. The service never takes a screenshot of an unlimited user.

### Workplace mode

In workplace mode ([WORKPLACE.md](WORKPLACE.md)), each employee gets the statistics entities of an unlimited user, without *now playing*. Each employee also gets these sensors:

- **work time today**, with the idle, away and locked minutes and the figures of this week as attributes;
- **non-work time today**, with the programs and websites as attributes.

The PC gets a diagnostic sensor **Mode**. The integration does not make the **Parent PIN** entity, the **Parent at home** switch and the **Time limits** switch.

## Device triggers

Each user and each PC have device triggers. To use them, open **Settings → Automations**, select **Device** and then the PC.

The triggers for each user are:

- ran out of time; is about to run out of time; entered the grace period;
- logged in; logged off; got login blocked; got login unblocked;
- reached bedtime; started focus mode; ended focus mode; is due for a break;
- hit an app or site limit; had an app or tab closed;
- earned bonus minutes; had a screenshot taken;
- left the seat; came back to the seat;
- had a seat that could not be locked (see [MULTISEAT.md](MULTISEAT.md#a-seat-that-cannot-be-locked));
- had the list of blocked apps and websites changed (`blocklist_changed`, with `item` and `blocked`);
- had the app and website rules changed;
- had a seat locked or logged off because its agent was not running (`agent.required`);
- got more time with a code; typed too many wrong codes for more time;
- may have tampered with PC Mole.

The triggers for each PC are:

- service started; configuration reloaded; configuration could not be loaded;
- parent PIN entered; wrong parent PIN;
- needs a reboot for updates; has Windows updates pending; has a PC Mole update available;
- USB devices changed; printer reported an error;
- service is not working properly.

Each event that the PC announces has a trigger. The list comes with the entity catalog of the PC. Thus a newer PC supplies its new triggers without an update of the integration.

The service fires *got login unblocked* only when the sign-in block of a user really ends. A start of the service fires no trigger if the account already has the correct state.

## Tamper warnings and service health

For each limited user:

- **`<user> tampering suspected`** (a binary sensor with the device class *tamper*) comes on if a user possibly tried to stop PC Mole.
- **`<user> tampering reason`** gives the reason. The attributes give the time and the details. The reasons are:
  - `agent_silent`: the agent stopped its reports;
  - `agent_killed`: a user ended the agent;
  - `report_rejected`: the agent sent an impossible report;
  - `clock_changed` or `time_zone_changed`.
- The device trigger *"… may have tampered with PC Mole"* fires at that time.
- **`<user> clear tampering warning`** (a button) switches the warning off after you examined it.

For each PC, under **Diagnostic**:

- **Service problem** (a binary sensor with the device class *problem*) is on while the checks of the service fail. Then the service possibly does not count the time or apply the limits correctly. The device trigger is *"Service is not working properly"*.
- **Service errors** gives the number of failed checks since the start of the service. Its attributes give the last error. **Last complete check** gives the time of the last check without errors. These two sensors are disabled by default. Enable them when you examine a problem.
- **Configuration warnings** gives the number of warnings about `config.yaml`, with the texts as attributes. Examples: a setting name with a spelling error, a limit written as `off`, a bedtime without a wake time. `pcmole.exe check-config` on the PC shows the same list.

The service ignores a setting name with a spelling error. The warning tells you, for example: "`daily_limit_minuts` is not a setting - did you mean `daily_limit_minutes`?"

Home Assistant also shows three of these as **repairs** (**Settings → System → Repairs**), each with the steps to do:

- *"PC Mole on … is not working properly"*, with the reason: `config.yaml` does not load, the database, or the check that fails;
- *"A monitored account on … is an administrator"*;
- *"Possible tampering with PC Mole on …"*.

The repairs go away automatically when the cause goes away.

An edit with an error can make `config.yaml` invalid while the service runs. The service then reports it like an error at the start:

- the previous settings stay in force;
- **Service problem** comes on;
- the trigger *"configuration could not be loaded"* fires;
- the repair tells what is wrong.

This continues until `config.yaml` loads again.

```yaml
# Tell a parent when a user ended the PC Mole agent
automation:
  - alias: "PC Mole: tampering"
    triggers:
      - trigger: state
        entity_id: binary_sensor.family_pc_kevin_tampering_suspected
        to: "on"
    actions:
      - action: notify.mobile_app_dads_phone
        data:
          title: "PC Mole"
          message: "Kevin's PC: {{ states('sensor.family_pc_kevin_tampering_reason') }}"
```

## Pause

`pcmole.block` with `minutes` (or `until`, a time) pauses the access of a user. At the end of the pause, the user gets access again automatically. The **access paused** switch shows the pause. Its attributes `until` and `remaining_minutes` show when the pause ends.

```yaml
# Dinner: Kevin cannot use the PC for 45 minutes
action: pcmole.block
data: {user: kevin, minutes: 45}
```

## Sign-in hours

The sign-in hours set when a limited user can sign in. At their end, the service warns the user and signs the user out. Set them in `config.yaml`:

```yaml
time_limits:
  users:
    - name: kevin
      sign_in_hours: 07:00-20:00      # or {weekdays: "07:00-20:00", weekend: "08:00-21:00"}
      action: lock                    # at the end of the minutes: lock; at the end of the sign-in hours: sign out
```

The sign-in hours work as follows:

1. Outside the sign-in hours, Kevin cannot sign in. The sign-in block of `time_limits.block_method` stays until the start of the sign-in hours.
2. Before the end, the service warns Kevin (`warn_at_minutes`, with the text "your allowed hours end").
3. The grace period starts.
4. The service signs Kevin out, whatever his `action` setting is.

If the daily limit locked Kevin earlier, the service also signs him out at the end of the sign-in hours.

The allowed hours (`allowed_hours`) are a similar period, but at their end the `action` of the user applies, which can only lock the session. You can use the two together. The tray icon, the warnings and the **My time** page show the sign-in hours as allowed hours. Only limited users have sign-in hours. The service never signs out an unlimited user.

The **sign-in from** and **sign-out at** entities show the start and the end of today. They show *unknown* if there are no sign-in hours.

- **If you change one of the two entities**, the other end of today stays. The two values then become the sign-in hours of each day, in place of `config.yaml`. `pcmole.clear_overrides` brings back the sign-in hours of `config.yaml`.
- **An end before the start** is after midnight (for example, `16:00` to `01:00`). `00:00` is midnight. `00:00` to `00:00` means no sign-in hours.
- **Longer sign-in hours** (an earlier start or a later end) need the parent PIN. Shorter sign-in hours do not.
- **A profile** can also set `sign_in_hours`, but not if Home Assistant set them.

```yaml
# School nights: 07:00 to 20:00 for Kevin, each day (shorter hours need no PIN)
action: pcmole.set_sign_in_hours
data: {user: kevin, start: "07:00", end: "20:00"}
```

## Profiles

With `time_limits.profiles` in `config.yaml` (see `config.example.yaml`), each limited user with profiles gets a **`<user> profile`** select. The options are `normal` and the configured names.

When you select a profile, its limits, allowed hours, sign-in hours and bedtime apply until you select a different profile. The values that you set by hand (for example the limit of today) stay in force. A profile that gives more time needs the parent PIN. When you add a profile to `config.yaml`, it shows after the PC reads the file again.

`pcmole.set_profile` does the same from an automation:

- with `user`, for one user;
- without `user`, for each user with that profile;
- with **PC Mole (all PCs)** as the device, for each PC.

```yaml
# Holiday limits on each PC during the school holidays
automation:
  - alias: "PC Mole: holiday profile"
    triggers:
      - trigger: state
        entity_id: calendar.school_holidays
    actions:
      - action: pcmole.set_profile
        target:
          device_id: <ID of "PC Mole (all PCs)">
        data:
          profile: "{{ 'holiday' if trigger.to_state.state == 'on' else 'normal' }}"
          pin: !secret pcmole_pin
```

The event `profile_changed` (with a device trigger) reports each change.

The PC can also follow a calendar without an automation. `profile_schedule` in `config.yaml` gives the days of each profile: dates, date ranges (without a year: each year) and days of the week.

```yaml
time_limits:
  profiles:
    holiday: {daily_limit_minutes: 180, bedtime: "22:00"}
    weekend: {daily_limit_minutes: 120}
  profile_schedule:
    holiday: ["2026-12-21..2027-01-04", "07-01..08-31"]
    weekend: [sat, sun]
```

Dates have priority over days of the week. The service changes the profile only when the schedule changes. For example, it changes the profile on the first day of the holidays and on the first day after them. Between these days, a profile that you selected by hand stays. A change by the schedule fires the event `profile_changed` with `source: schedule`.

## Requests for more time

With `time_limits.time_requests` on (the default), the tray menu of a limited user shows **Ask for more time**, with the configured numbers of minutes. A request shows in the **`<user> time request`** sensor:

- the state is the number of minutes (0 if there is no request);
- the attributes give the time of the request and the time when it expires.

To answer a request, use the **`<user> approve time request`** and **`<user> deny time request`** buttons, or `pcmole.answer_time_request` (`user`, `approve`, optional `minutes`, `pin`). The user gets a message in the two cases. An approval gives more time: with a parent PIN, it needs the PIN or an unlocked PIN.

The events and device triggers are `time_requested`, `time_request_approved`, `time_request_denied` and `time_request_expired`.

The approved minutes are bonus minutes for the day. They also count for the weekly limit.

- **If the allowed hours, the bedtime or a pause stop the user**, more minutes change nothing. Then the tray icon shows no numbers of minutes.
- **If you approve an earlier request in this case**, the approval fails with an error that gives the reason. The request stays open. Deny it, or change the allowed hours or extend the bedtime.
- **A request is for the day of the request.** A request that is still open at midnight expires.

This automation sends a notification with buttons to the phone of a parent (Home Assistant companion app):

```yaml
automation:
  - alias: "PC Mole: Kevin asks for more time"
    mode: parallel
    triggers:
      - trigger: event
        event_type: pcmole_event
        event_data:
          event: time_requested
          user: kevin
    # a request from the restart time of Home Assistant arrives later, with replayed: true;
    # the automation still asks, because the request expires on the PC
    actions:
      - variables:
          minutes: "{{ trigger.event.data.minutes }}"
          pc: "{{ trigger.event.data.device_id }}"
          tag: "pcmole_{{ context.id }}"
      - action: notify.mobile_app_dads_phone
        data:
          title: "{{ trigger.event.data.pc_name }}"
          message: "Kevin asks for {{ minutes }} more minutes."
          data:
            tag: "{{ tag }}"
            actions:
              - action: "APPROVE_{{ context.id }}"
                title: "Give {{ minutes }} min"
              - action: "HALF_{{ context.id }}"
                title: "Give {{ (minutes | int / 2) | round | int }} min"
              - action: "DENY_{{ context.id }}"
                title: "No"
      - wait_for_trigger:
          - trigger: event
            event_type: mobile_app_notification_action
            event_data:
              action: "APPROVE_{{ context.id }}"
          - trigger: event
            event_type: mobile_app_notification_action
            event_data:
              action: "HALF_{{ context.id }}"
          - trigger: event
            event_type: mobile_app_notification_action
            event_data:
              action: "DENY_{{ context.id }}"
        timeout: "00:30:00"          # time_requests.expire_minutes on the PC
        continue_on_timeout: false
      - action: pcmole.answer_time_request
        data:
          device_id: "{{ pc }}"      # the PC of the request
          user: kevin
          approve: "{{ not wait.trigger.event.data.action.startswith('DENY_') }}"
          minutes: >-
            {{ (minutes | int / 2) | round | int if wait.trigger.event.data.action.startswith('HALF_') else minutes | int }}
          pin: !secret pcmole_pin    # only if the PC has a parent PIN
```

`pcmole.answer_time_request` always goes to one PC, because the request waits on the PC where the user made it. Thus the integration refuses it for the device **PC Mole (all PCs)**.

## Parent PIN

With `time_limits.parent_pin` (or `parent_pin_sha256`), Home Assistant can make a limit less strict only after the PIN. Enter the PIN in the **Parent PIN** entity, or send `"pin"` in a JSON command. The PIN entity stays unlocked for `pin_timeout_seconds` (5 minutes by default).

These changes need the PIN:

- give or earn minutes;
- make a limit higher, or remove it (today, weekday, weekend, weekly, for each rule);
- pause a limit, or end a pause of the access;
- start focus mode with your own list, or end focus mode early;
- extend the bedtime;
- take a screenshot;
- remove an entry from the block list.

These changes never need the PIN:

- pause the access;
- make a limit lower;
- start focus mode with the configured list;
- block an app or website;
- sign out a user.

A value that is already set also needs no PIN.

- **If the Parent at home switch must also need the PIN**, add `parent_present` to `time_limits.pin_required_for`. Do not add it if an automation sets the switch.
- **After wrong attempts**, the PC refuses more attempts for a time. A restart of the PC does not end this time. Each wrong attempt fires the trigger *"wrong parent PIN"*. A wrong PIN in the entity shows as an error.

The **time remaining** sensor shows refused actions in its attribute `limit_details` → `last_refusal`.

## The "all PCs" device

The virtual device **PC Mole (all PCs)** has these entities:

- *PCs online*, *PCs in use*, *Any PC in use*;
- for each user: *total time today*, *status (all PCs)*, *active on* and *logged in anywhere*. The attributes of *total time today* give the minutes on each PC and the smallest remaining time.

The device shows when you set up the second PC. Home Assistant calculates it from the state of each PC. You do not configure anything. A PC that is off still counts with the minutes that it reported today.

The device has its own entry, **PC Mole (all PCs)**, on the integration page. The integration makes this entry and removes it when fewer than two PCs stay. The entry of each PC contains only the device of that PC.

To work without the all-PCs entities, disable the entry. If you delete the entry, it comes back with the next PC that you set up. For the actions that you can send to this device, see [Targets and several PCs](#targets-and-several-pcs).

## Shared budgets across PCs

Set `time_limits.shared_budget: true` on each PC. Then the daily and weekly limits of each user apply to all PCs together. The minutes on the other PCs also count on this PC. The *time used this week* sensor shows them in its attribute `other_pcs_today_minutes`. The user names must be the same on all PCs.

Home Assistant sends each PC with a shared budget the usage on the other PCs:

- when the usage changes, at most every 30 seconds;
- at least every 2 minutes;
- each time the PC connects again.

You only need `shared_budget: true` and `fleet.enabled` (the default). A PC keeps the last figures that it received. While Home Assistant is down or a PC is off, the time already used today on the other PCs still counts. The PC does not see new usage on the other PCs until Home Assistant is back.

## Useful attributes

- *time used today* has a **7-day history** attribute, for a chart.
- *gaming today* and *browsing today* have **top games** and **top sites** attributes.
- *time remaining* has a `limit_details` attribute: the schedule, the allowed hours, the bedtime schedule, the warning times, the action, the rewards and the last refusal.
- *presence* has the reason and each signal: input idle time, controller, audio, display state, Windows presence and more.
- *status* has the list of the sessions of the user: seat, state, idle time, lock and presence.
- The rule sensors have the used, limit and remaining minutes (today and this week) and the state of the rule now. They also have its full `definition` (programs, websites, limits, allowed hours) and its origin (`source`).

## Free-form JSON commands

You can send each command as JSON, also the commands without an entity. Use the `pcmole.command` action, or `POST /api/command` (see [API.md](API.md)):

```yaml
# Give Kevin 20 more minutes today (with the PIN, if the PC has a parent PIN)
action: pcmole.command
data:
  data: {"action": "add_minutes", "user": "kevin", "minutes": 20, "pin": "1234"}
```

| Action | Fields | Result |
|---|---|---|
| `shutdown`, `reboot`, `sleep`, `hibernate`, `cancel_shutdown` | `delay`, `message` | power |
| `logoff`, `lock`, `notify` | `user`, `session`, `title`, `message`, `level` | sessions |
| `wol` | `mac`, `broadcast`, `port` | wakes a different PC |
| `add_minutes`, `set_bonus` | `user`, `minutes` | bonus minutes (they also count for the weekly limit) |
| `earn` | `user`, `minutes`, `reason` | bonus minutes, recorded as earned |
| `reward` | `user`, `name` | gives a configured reward |
| `set_limit` | `user`, `minutes`, `scope: today\|weekday\|weekend\|weekly` | limits |
| `clear_overrides` | `user` | the configured limits and sign-in hours apply again |
| `set_sign_in_hours` | `user`, `hours` (`"07:00-20:00"`, `"all"` for none, or for each day `{"weekdays": ..., "weekend": ...}`; omitted or empty: the hours of `config.yaml`) | sign-in hours |
| `block`, `unblock`, `limit_enabled` | `user`, `enabled` | pause, limit on or off |
| `limits` | `enabled` | all limits on or off |
| `focus`, `focus_off` | `user`, `minutes`, `allow: [...]` | focus mode |
| `extend_bedtime`, `bedtime_extension` | `user`, `minutes` | bedtime (`extend_bedtime` after bedtime, also after midnight, extends from now) |
| `rule_enabled`, `rule_limit` | `user`, `rule`, `enabled` / `minutes`, `scope: today\|weekly` | rules |
| `rule_set`, `rule_remove` | `user`, `rule`, the fields of the rule (`rule_action` for its `action`) | makes, changes or removes a rule |
| `breaks` | `user`, `enabled` | break reminders |
| `volume`, `mute` | `user`, `level` / `muted` | audio in the session of the user |
| `display` | `on`, `user` | display of the seat off or on |
| `screenshot` | `user` | screenshot to the camera entity |
| `launch`, `close_app` | `name` or `command` / `process`, `user` | apps |
| `parent_present` | `present` | the same as the switch |
| `pin`, `pin_lock` | `pin` | unlocks or locks the parent PIN |
| `check_updates`, `install_updates` | | Windows Update |
| `pcmole_update_check`, `pcmole_update_install` | | looks for or installs a new PC Mole release |
| `block_item`, `unblock_item` | `user`, `item` | the block list of the user (`unblock_item` accepts `all`) |
| `usage_report` | `user`, `hours` | apps, websites and presence in the last hours (in `report`) |
| `run` | `name` | runs one of your own commands |
| `reload`, `refresh` | | reads `config.yaml` again, sends the full state again |
| `set` | `entity`, `value` | any entity command by its key, for example `{"action":"set","entity":"user_kevin_blocked","value":"ON"}` |

Some commands work for each session if you leave out `user`: `logoff`, `lock`, `notify`, `volume`, `display`, `launch` and `close_app`. The PC refuses an empty `user`. A command that cannot do anything gives an error (see [API.md](API.md#commands)).

## Change rules from Home Assistant

You can change the rules of `config.yaml` and make new rules without a change to the file:

```yaml
# A new rule: Roblox for 30 minutes on school days, 60 minutes on the weekend, only in the afternoon
action: pcmole.set_rule
data:
  user: kevin
  rule: Roblox
  apps: [RobloxPlayerBeta.exe]
  sites: [roblox.com]
  daily_limit_minutes: {weekdays: 30, weekend: 60}
  weekly_limit_minutes: 240
  allowed_hours: "16:00-19:00"
```

```yaml
# Change one field of an existing rule (also of a rule from config.yaml)
action: pcmole.set_rule
data:
  user: kevin
  rule: YouTube
  allowed_hours: {weekdays: "17:00-19:00", weekend: "10:00-20:00"}
  pin: "1234"        # only if the change allows more than before
```

- **Fields**: the fields of a rule in `config.yaml`: `apps`, `sites`, `categories`, `daily_limit_minutes`, `weekly_limit_minutes`, `allowed_hours`, `blocked` and `message`. `rule_action` (`close` or `warn`) is the `action` of the rule. Only the fields that you give change. To remove a limit, give the text `unlimited`. To remove the hours, give `all`.
- **New rules**: if the PC does not know the rule name, it makes a new rule. The new rule gets a sensor, a switch and numbers, like a configured rule. The integration shows them in a few seconds.
- **Parent PIN**: to make a rule or make it stricter, you need no PIN. A change that allows more needs the PIN: more minutes, longer hours or fewer programs or websites. A warning in place of a close, the end of a block and the removal of a rule also need the PIN.
- **Removal**: `pcmole.remove_rule` deletes a rule that you made this way. For a rule from `config.yaml`, it removes your changes, and the configured rule applies again.
- **Changes to config.yaml**: a changed rule keeps its changes when you edit `config.yaml` later. To follow the file again, remove the change.
- **Storage**: these rules are for one user on one PC. The PC keeps them in its database, with the block list.

`pcmole.rule_limit` with `scope: weekly` (or the `<rule> weekly limit` number) sets only the weekly limit of a rule. Without `minutes`, the configured limit applies again.

## Block apps and websites from Home Assistant

Each limited user has two text entities, **block app or website** and **unblock app or website**. The sensor **blocked apps and websites** gives the number of entries. Its attributes `apps` and `sites` list them.

To block an item, type a program name (`roblox` or `roblox.exe`) or a website (`youtube.com`, or its address) in the *block* field. Then the agent closes the program, or the browser tab with that website, each time the user brings it to the front. The user gets a short message.

To unblock an item, type it in the *unblock* field. `all` clears the list. The actions `pcmole.block_item` and `pcmole.unblock_item` (`user`, `item`) do the same from automations.

A block needs no PIN. An unblock is a change that needs the [parent PIN](#parent-pin). The PC keeps the list after a restart. The rules in `config.yaml` stay separate.

The block list is not a network filter. It works like the rules:

- it needs the agent in the session of the user;
- it finds programs by their file name;
- it finds websites by the address in the browser, subdomains included;
- it applies to limited users only.

The agent cannot block parts of Windows or PC Mole itself.

## Examples

### Usage report: apps and websites in the last 10 hours

Each user has the sensor **usage in the last 10 h**:

- the state is the minutes in apps in that period;
- the attributes `apps`, `games` and `sites` give each name with its minutes, the longest first;
- the attributes `from` and `to` give the period.

The service records the usage for each full hour. Thus the period starts at the full hour 10 hours ago. To change the length, set `activity.report_hours` on the PC.

This Markdown card shows the report. Replace the entity ID with the sensor of your user:

```yaml
type: markdown
title: Usage in the last 10 hours
content: |
  {% set e = 'sensor.family_pc_kevin_usage_in_the_last_10_h' %}
  **Applications** - {{ states(e) }} min since {{ (state_attr(e, 'from') or '')[11:] }}
  {% for name, minutes in (state_attr(e, 'apps') or {}).items() %}
  - {{ name }}: {{ minutes }} min
  {% endfor %}
  {% for name, minutes in (state_attr(e, 'games') or {}).items() %}
  - {{ name }} (game): {{ minutes }} min
  {% endfor %}

  **Websites** - {{ state_attr(e, 'website_minutes') }} min
  {% for name, minutes in (state_attr(e, 'sites') or {}).items() %}
  - {{ name }}: {{ minutes }} min
  {% endfor %}

  **Presence** - active {{ state_attr(e, 'active_minutes') }} min,
  watching/listening {{ state_attr(e, 'passive_minutes') }} min,
  idle {{ state_attr(e, 'idle_minutes') }} min,
  away {{ state_attr(e, 'away_minutes') }} min,
  locked {{ state_attr(e, 'locked_minutes') }} min
```

The sensors **idle time today** and **away time today** give the same presence figures since midnight.

- **Idle** means no input for `activity.idle_seconds` (2 minutes by default).
- **Away** means no input for `activity.away_seconds` (10 minutes by default) and no media that plays.

The service does not add idle and away time to the app in front.

For a different period, `pcmole.usage_report` (`user`, `hours`) gives the same report as response data. For example, send it as a notification:

```yaml
- action: pcmole.usage_report
  data: {user: kevin, hours: 24}
  response_variable: usage
- action: notify.mobile_app_phone
  data:
    message: >
      {% set r = (usage.results.values() | first).report %}
      Apps: {{ r.apps | dictsort(false, 'value') | reverse | map('join', ' ') | list | join(', ') }}
```

The local API gives the report at `GET /api/users/<user>/report?hours=10`.

### Warning when the time is low

```yaml
automation:
  - alias: "Warn me when Kevin has 10 minutes left"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.family_pc_kevin_time_remaining
        below: 10
    actions:
      - action: notify.mobile_app_phone
        data:
          message: "Kevin has {{ states('sensor.family_pc_kevin_time_remaining') }} min of PC time left."
```

### Device trigger and parent presence

```yaml
automation:
  - alias: "Kevin ran out of time"
    triggers:
      - trigger: device
        domain: pcmole
        device_id: <the device ID of the PC>
        type: time_up
        subtype: kevin
    actions:
      - action: notify.mobile_app_phone
        data: {message: "Kevin's PC time is over."}

  - alias: "Parent at home extends bedtime"
    triggers:
      - trigger: state
        entity_id: person.dad
    actions:
      - action: switch.turn_{{ 'on' if trigger.to_state.state == 'home' else 'off' }}
        target: {entity_id: switch.family_pc_parent_at_home}
```

### Dashboard card with bonus buttons

```yaml
type: entities
title: Kevin's PC time
entities:
  - entity: sensor.family_pc_kevin_time_remaining
  - entity: sensor.family_pc_kevin_time_used_today
  - entity: sensor.family_pc_kevin_presence
  - entity: number.family_pc_kevin_limit_today
  - entity: button.family_pc_kevin_15_min
  - entity: button.family_pc_kevin_reward_homework_done_30_min
  - entity: switch.family_pc_kevin_focus_mode
  - entity: switch.family_pc_kevin_access_paused
  - entity: sensor.family_pc_kevin_activity
```

### Dashboard card for all PCs

```yaml
type: entities
title: Screen time (all PCs)
entities:
  - entity: sensor.pc_mole_all_pcs_pcs_online
  - entity: sensor.pc_mole_all_pcs_pcs_in_use
  - entity: sensor.pc_mole_all_pcs_kevin_total_time_today
  - entity: sensor.pc_mole_all_pcs_kevin_active_on
  - entity: sensor.pc_mole_all_pcs_sarah_total_time_today
  - entity: sensor.pc_mole_all_pcs_sarah_active_on
```

### Wake a different PC through this PC

```yaml
action: pcmole.wake_on_lan
data:
  mac: "AA:BB:CC:DD:EE:FF"
```

## If the connection to Home Assistant stops

**The time limits continue.** The service makes all decisions on the PC and keeps them in its SQLite database. These decisions include the time count, the warnings, sign-out, lock and the sign-in block. They also include the allowed hours and the bonus minutes that you gave earlier. Home Assistant only controls and shows.

A user gets no extra time and no block because Home Assistant or the network is down. The tray icons continue to work, because they connect to the service on the PC.

**Home Assistant shows the PC as unavailable.** It does not show old values. The PC sends its state over a WebSocket every few seconds. If the WebSocket stops, or the PC sends nothing for 90 seconds, the integration polls the PC every 60 seconds. Until the PC answers, the entities are unavailable. The integration then connects again, with a wait time of 1 to 60 seconds between attempts.

**When the connection comes back, Home Assistant gets the full state.** The integration reads the entity catalog and the full current state. Thus the entities show the correct values again: used minutes, remaining minutes, the blocked and paused switches. The same occurs when Home Assistant restarts. The statistics of the outage are in the database of the PC and show in the history attributes.

**Home Assistant does not send commands from the outage again.** A button press or a changed number during the outage is lost. This is intentional: a "shut down" or "sign out" from three hours ago must never occur when the connection comes back. After the PC is back, examine the entity state, and send the command again if necessary. The limits from `config.yaml` and the changes from before the outage stay in force.

**The events of the outage arrive late, with `replayed: true`.** See [Events](#events).

## Upgrade notes

### 0.8.0

You can update the PC and the integration in each order.

- **Short tokens**: a token of fewer than 12 characters is a configuration error on a local API that the network can reach. This applies to `api.token`, `api.read_token` and `api.admin_token`.
- **A PC with a short token** continues to run after the update: the limits apply and Home Assistant stays connected. The PC reports the problem (*Service problem*, and a repair that names the setting). It refuses the next edit of `config.yaml` until the token is longer.
- **New token**: `pcmole.exe setup-api` or `api-token` makes a new token. Then enter the new token in the integration (**Reconfigure**). The same applies to the other settings that this version checks more strictly. `pcmole.exe check-config` names them.
- **My time**: limited users get the **My time** page in the tray icon. The page is at `127.0.0.1:47393` (`time_limits.my_time`, `my_time_port`).
- **Focus mode**: a page with a website that the agent knows only from the window title no longer counts as an allowed website. `focus.allow_unknown_sites: true` restores the earlier behavior. Focus mode closes a new tab as a tab, not the full browser.
- **Grace period**: bonus minutes that leave a user still out of time no longer start a new grace period.
- **Repairs**: new repairs can show immediately for problems that were only sensors before. These are an account of a limited user that is an administrator, and a tamper warning that nobody cleared.
- **Changes only**: the integration asks the PC for the changes only. A PC with an earlier version sends the full state, as before.
- **Python install**: Python 3.11 or later is necessary.

### Earlier versions

- **Identity check**: the integration checks that the PC at the address of an entry is the PC that you added. If you changed `device.id` on a PC after you added it, the entry reports "a different PC answers". Remove the entry and add the PC again.
- **Replayed events**: the integration also fires `pcmole_event` for events that the PC recorded while Home Assistant was not connected, with `replayed: true`. If an automation triggers on the event directly and must not react to old events, add the condition `{{ not trigger.event.data.get('replayed', false) }}`. Device triggers also fire for replayed events.
- **Roll-up statistics**: the *total time today* sensors of the roll-up changed from *total increasing* to *total*, with a daily reset. Thus a correction does not count as a new day. Home Assistant can show a notice under **Developer tools → Statistics**. Keep the statistics.
- **Login blocked**: `<user> login blocked` no longer has the *lock* device class, which showed "Unlocked" while the login was blocked. It now shows on and off. Examine the dashboards that used the lock icon.
- **Admin token**: with `api.admin_token` on the PC, `api.token` in Home Assistant no longer runs your own commands, reloads the configuration or installs updates. See [Select the token](#select-the-token).
- **Visit link**: the "Visit" link on the device page opens the setup page of the PC (with HTTPS if the entry uses it). The page asks for the token.
- **All PCs device**: with one PC, the integration removes the "PC Mole (all PCs)" device and its entities. They come back when you add a second PC.
- **Diagnostics**: the diagnostics remove all free text. Attach them to issue reports as they are.
