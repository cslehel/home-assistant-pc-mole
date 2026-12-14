# Multiseat (ASTER, Hydra Multi-Seat)

Multiseat software lets several persons use one PC at the same time. Each person has a monitor, a keyboard and a mouse. PC Mole supports [ASTER](https://www.ibik.ru/) and [Hydra Multi-Seat](https://hydramultiseat.com). For the meaning of the terms, see [TERMS.md](TERMS.md).

For Windows, each seat is a normal session with its own session ID. Thus almost all functions work the same with the two programs:

- **Session list.** `WTSEnumerateSessions` gives each session, and the service follows each session separately. The service sees only the first seat as active (station `Console`). It sees each other seat as *disconnected*. PC Mole counts such a session as an active seat (see [Which sessions are seats](#which-sessions-are-seats)). The agent of that seat reports if the seat is locked.
- **Lock state on Hydra.** On a Hydra seat, the agent reads the desktop as unlocked while the seat shows its lock screen. Thus the agent also counts the lock message of Windows to its session (`WM_WTSSESSION_CHANGE`). Before version 0.9.1, the service took a locked Hydra seat for a seat that it could not lock, and signed it out.
- **Time for each user.** The service counts the time of each user from the sessions of that user. Two users on two seats use their own time at the same time.
- **An agent for each seat.** The service starts one agent in each active session. Thus each seat reports its own window in front, idle time, website and tray icon. Each session has its own token, so a report cannot go to a different seat. An agent stays with its session after a disconnect (switch user) and ends when the session ends. The service replaces an agent that stops its reports after `agent.watchdog_seconds`.
- **Two accounts, one ID.** Entity IDs and commands use a short ID from the account name. Two names can give the same ID (`kevin.b` and `kevin-b`). Then the first name keeps it, and the second name gets an extension from its name. Thus the entities and buttons of one seat never act on the user of a different seat.
- **Limits for each session.** Sign-out and lock act on a specific session ID. Thus a sign-out of one user never changes a different seat.

## Which sessions are seats

```yaml
multiseat:
  mode: auto            # auto | aster | hydra | off
  lock_fallback: logoff # logoff | none
```

### ASTER

ASTER gives the session of each additional seat the name `Multiseat`. A disconnected session without that name (switch user) stays a disconnected session.

### Hydra Multi-Seat

Hydra gives the sessions of its additional seats no special name. With `mode: auto`, PC Mole checks at most once a minute if Hydra is on. It looks for one of these signs:

- the file `%SystemRoot%\hydra-armed.flag`, which is present while the Hydra seats are on;
- the running service `hydra-service`.

While Hydra is on, PC Mole counts **each** disconnected session with a user as a seat in use. It does not count remote desktop sessions (station `RDP-…`). `mode: hydra` does this without the check.

- **Switch user.** A session that a user left with *Switch user* is also disconnected. The service cannot tell it apart from a Hydra seat. Under Hydra, the service counts it as a seat in use. Its agent then reports it as idle or away. With `count_idle: true`, it still uses the time of that user.
- **Do not use Switch user on a Hydra PC.** With Hydra, each person has a seat. If *Switch user* is necessary, set `count_idle: false` for the limited users.
- **Detection.** The `multiseat` attribute of the **Service** sensor shows what the service found: `aster`, `hydra` or nothing.
- **Off.** `mode: off` counts no disconnected session as a seat, also not the sessions of ASTER.

### Tests on a Hydra PC

On 2026-12-13 and 2026-12-14, the user simulator tested PC Mole on a laptop with Hydra Multi-Seat and two seats. The results with version 0.9.2 were:

- `multiseat`: on the two seats, PC Mole found `hydra`. On the laptop, the flag file was not present, and PC Mole found Hydra by its running service.
- `measure`: on the two seats at the same time, the service counted 3.0 minutes for each user in 3 minutes.
- `time_up`: the service locked the Hydra seat, and the seat stayed locked and signed in for the 2 minutes of the observation.
- `pause`: the seat stayed locked and signed in until the pause ended, 61 seconds later.
- With version 0.9.0 on 2026-12-13, the service signed out a locked Hydra seat 31 seconds after the lock.

## Test a multiseat PC

The user simulator ([tools/usersim](../tools/usersim/README.md)) has a scenario for this. Do these steps:

1. Start one simulator on each seat.
2. Run the `multiseat` scenario for the user of each seat.

The scenario compares what Windows shows about the sessions from that seat with what PC Mole makes of them:

- Windows: the station, the state, the flag file and the service of Hydra;
- PC Mole: the software that it found, the session as a seat in use, and the agent of the seat;
- PC Mole: the input and the program in front of that seat, and the other seats.

If PC Mole does not find a seat, add the result (`data.windows_sessions`, `data.hydra`, `data.pcmole`) to the problem report. `measure` on two seats at the same time shows that the service counts the time of each user separately. `time_up` shows the lock of a seat, or what `lock_fallback` does in its place.

## A seat that cannot be locked

With `action: lock`, the agent locks the seat (`LockWorkStation`). If a normal session stays unlocked, the service **disconnects** it, and the Windows lock screen shows.

The service never disconnects a multiseat seat. On ASTER, a disconnect does nothing, and the seat stays usable. Hydra takes a disconnected seat for a fault and repairs it.

Thus the service **signs out** the seat after a critical message (`lock_fallback: logoff`, the default) when these conditions are true:

- the lock applies a limit (the time ended, or a window that the agent cannot close);
- the agent reports that it could not lock the seat, or the seat is still unlocked at the next attempt.

The event log records each such case as `lock_failed`. Home Assistant gets the device trigger *"… had a seat that could not be locked"*.

With `lock_fallback: none`, the service only reports the seat (once), and asks for the lock again about every 30 seconds. A lock from Home Assistant never signs out a seat. It only reports `lock_failed`.

## Shutdown with more users

An `action: shutdown` of a user becomes a **sign-out** of the sessions of that user when *a different* user is still signed in. This applies to a user on a different seat. It also applies to a user in a disconnected session (switch user), who can also lose unsaved work. The timer of one user must not switch off the PC under a different user. A shutdown of the full PC from Home Assistant still switches off the PC. It first warns each active session.

## Sign-in block with shared accounts

The sign-in block acts on **accounts**. If two seats use the same Windows account, a block of that account applies to the two seats. Give each person their own account, so that the limits and the statistics are separate.

## Notes

- **Display switch.** Each user has a **display** switch in Home Assistant. It turns the monitors of the seat of that user off and on. The agent of the seat does this, so it needs `agent.display_control` (on by default) and a running agent.
- **Which monitors.** Which monitors Windows switches off for a seat depends on the setup of the seats. Try it on your hardware. To switch a monitor on, the agent makes a very small mouse movement. This also ends the idle time of that seat.
- **Lock.** The lock asks the agent to lock that specific session (`LockWorkStation`). If no agent is present, the service disconnects the session. It does the same if the session is still unlocked when the service asks again later. For a multiseat seat, `multiseat.lock_fallback` applies in place of the disconnect (see above). Two requests one directly after the other count as one request.
- **Unknown users.** With `manage_unknown_users: true` and a `default_policy`, the service applies a limit to each account that signs in and is not in `config.yaml`. This helps if the seats go to different persons each day.
