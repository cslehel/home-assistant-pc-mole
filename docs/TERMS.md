# Terms

This list gives the meaning of the terms in the PC Mole documents. Each document uses each term with this meaning only.

## Parts of PC Mole

| Term | Meaning |
|---|---|
| PC | The Windows computer that PC Mole controls. |
| service | The PC Mole Windows service (`pcmole.exe`). It runs as LocalSystem and counts the time, applies the limits and sends data to Home Assistant. |
| agent | The program `pcmole-agent.exe`. The service starts one agent in each Windows session. The agent reports the activity of the session and shows the tray icon. |
| tray icon | The PC Mole icon in the notification area of a session. It shows the time that is left and the warnings. |
| integration | The PC Mole integration for Home Assistant (`custom_components/pcmole`). |
| local API | The HTTP and WebSocket interface of the service. The default port is 47392. |
| token | A secret text that gives access to the local API: the token (`api.token`), the admin token (`api.admin_token`) or the read token (`api.read_token`). |
| config.yaml | The configuration file of the service, in the data folder. |
| data folder | `C:\ProgramData\PC Mole`. It contains `config.yaml`, the database and the logs. Only administrators and LocalSystem have access. |
| program folder | `C:\Program Files\PC Mole`. It contains the executables of the standalone version. |
| standalone version | The zip file `pcmole-<version>-windows-x64.zip`. It needs no Python installation. |
| Python install | PC Mole installed from the source code with Python (for development). |
| simulator | The user simulator (`tools/usersim`). It is a test tool that does what a person does at a seat. |

## People and accounts

| Term | Meaning |
|---|---|
| user | A Windows account that signs in on the PC. |
| limited user | A user with time limits (parental mode). |
| unlimited user | A user without time limits (`unlimited: true`), for example a parent. The service only records statistics for this user. |
| parent | The person who sets the limits, in Home Assistant or in `config.yaml`. |
| employee | A user whose activity workplace mode records. |
| administrator | A member of the Windows Administrators group. |

## Seats and sessions

| Term | Meaning |
|---|---|
| session | A Windows user session. |
| seat | One set of monitor, keyboard and mouse. On a PC with multiseat software (ASTER or Hydra Multi-Seat), each seat has its own session. |
| sign in, sign out | To start and to end a session (Windows terms). The value `logoff` in `config.yaml` means "sign out". |
| lock | To lock a session. The lock screen shows and the session stays open. |
| sign-in block | The service makes it impossible for a limited user to sign in, while the user has no time. |
| logon hours | The hours in which Windows lets an account sign in (`net user /times`). The service sets them to "none" for a sign-in block. |

## Time limits

| Term | Meaning |
|---|---|
| time limit | A limit on the screen time of a limited user: the daily limit, the weekly limit, the allowed hours, the sign-in hours or the bedtime. |
| allowed hours | The hours in which a limited user can use the PC (`allowed_hours`). |
| sign-in hours | The hours in which a limited user can sign in (`sign_in_hours`). At their end, the service signs the user out. |
| bedtime | The time at night after which a limited user cannot use the PC (`bedtime`). |
| out of time | The state of a limited user who has no time left. |
| grace period | The time between "out of time" and the action of the service (60 seconds by default). |
| `action` | The setting that tells the service what to do at the end of the grace period: sign out (`logoff`), lock (`lock`) or shut down (`shutdown`). |
| rule | A limit or a block for apps or websites (`rules`). |
| focus mode | A period in which only the apps and websites on a list are allowed. |
| pause | A period that a parent sets, in which a limited user cannot use the PC. It ends at its time. |
| profile | A named set of time limits, for example "holiday". |
| bonus minutes | Minutes that a parent adds to the time of one day. |
| parent PIN | A code that Home Assistant must send before it gives a limited user more time. |
| tamper warning | A warning that a user possibly tried to stop PC Mole. For example, the agent ended more than two times in 10 minutes. |

## Home Assistant

| Term | Meaning |
|---|---|
| entity | A sensor, switch, button or other item that the integration shows in Home Assistant. |
| action | A Home Assistant action of the integration, for example `pcmole.add_minutes`. |
| device trigger | A trigger for automations that the integration supplies, for example "ran out of time". |
| Marketplace | The page Settings → Marketplace in Home Assistant 2026.11 and later. Before 2026.11, HACS does the same. |
| roll-up | The "All PCs" device. With two PCs or more, it adds the data of all PCs together. |
