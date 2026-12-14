# Development

This document tells developers how to test, build and release PC Mole. For the meaning of the terms, see [TERMS.md](TERMS.md).

## Test the service

The tests of the service run on each operating system:

```bash
pip install -r requirements-dev.txt
pytest -q
```

The tests replace all Windows parts with fakes in memory. Thus the orchestrator, the time count, the rules, presence, the local API and the entity catalog also run on Linux and macOS.

Python 3.11 is the oldest supported version (`requires-python` in `pyproject.toml`). The workflow runs the service tests:

- on Linux with Python 3.11, 3.13 and 3.14;
- on Windows with Python 3.12, the version of the standalone version.

On Windows, the tests that need Windows also run:

- the handshake over real sockets and the exclusive listeners;
- signatures and catalogs read with PowerShell;
- junctions and hard links in a data folder;
- the tray icon.

### Static checks and coverage

```bash
ruff check .          # syntax errors, pyflakes, the errors of pylint - no style rules
mypy                  # the service (pcmole/), checked as a Windows program
pytest -q --cov       # what the tests do not cover (htmlcov/ with --cov-report=html)
```

`pyproject.toml` contains the settings of the three tools.

- **mypy** starts with easy rules. For each module with findings at the first run, `pyproject.toml` lists the kinds of findings that are off. Remove them one at a time. mypy checks the modules that are not in the list fully.
- **The workflow**: the `lint` job runs `ruff` and `mypy`. The workflow keeps the coverage report of the Python 3.13 run as an artifact. There is no minimum coverage.

## Test the integration

The integration is in `custom_components/pcmole/`. Its tests use the test harness of Home Assistant ([pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component)). Home Assistant releases a new version each month, and each release has a fixed Python version. Thus the tests run against **two** versions of Home Assistant:

| | Python | Install |
|---|---|---|
| newest release | 3.14 | `pip install pytest-homeassistant-custom-component PyTurboJPEG tzdata` |
| oldest supported (2024.3) | 3.11 | `pip install pytest-homeassistant-custom-component==0.13.109 zeroconf==0.131.0 PyTurboJPEG tzdata` |

Use a separate virtual environment for each version, because they need different package versions. Then run this command from the root of the repository:

```bash
pytest tests_ha -q -p no:cacheprovider
```

The camera component of Home Assistant needs `PyTurboJPEG`, and the time zone fixture of the harness needs `tzdata`. The integration does not need them at run time.

### Run the integration tests on Windows

Home Assistant does not support Windows, but the tests can run there for a quick check. The CI on Linux stays the reference. Prepare the test environment:

1. Put two stub modules with the names `fcntl` and `resource` into `site-packages`. They need the functions `flock` and `getrlimit`, which do nothing.
2. Make a pytest plugin `winsock_plugin.py` with this content: `import pytest_socket; pytest_socket.disable_socket = lambda *a, **k: None`. The Windows event loop needs a socket pair that the harness blocks.

The two versions install on Windows. The oldest version needs Python 3.11 or 3.12. [uv](https://docs.astral.sh/uv/) gets that Python without a system-wide installation. In PowerShell, with `<stubs>` as the folder of `fcntl.py`, `resource.py` and `winsock_plugin.py`:

```powershell
python -m pip install uv --target $env:TEMP\uvpkg
& $env:TEMP\uvpkg\bin\uv.exe python install 3.12
& $env:TEMP\uvpkg\bin\uv.exe venv $env:TEMP\ha2024 --python 3.12
& $env:TEMP\uvpkg\bin\uv.exe pip install --python $env:TEMP\ha2024\Scripts\python.exe `
    "pytest-homeassistant-custom-component==0.13.109" "zeroconf==0.131.0" PyTurboJPEG tzdata
$env:PYTHONPATH = "<stubs>"
& $env:TEMP\ha2024\Scripts\python.exe -m pytest tests_ha -q -p winsock_plugin -p no:cacheprovider
```

### Differences of Home Assistant 2024.3

`0.13.109` is the harness release for Home Assistant 2024.3. It installs 2024.3.3. The installation takes a few minutes. Two differences of that release are important for the tests:

- `hass.async_block_till_done()` does not wait for background tasks, and they do not start immediately.
- While `async_remove_entry` runs, `hass.config_entries.async_entries()` still lists the entry that Home Assistant deletes.

`eager_start=True` works only on Python 3.12 and later. Thus a local run on 3.12 can pass where the CI fails, because the CI runs this release on 3.11. A test that examines what a background task sent must wait for it with `settle()` from `tests_ha/test_rollup.py`.

The service tests run on Linux in the CI, and some behavior is different from Windows. On Linux, `socket.socketpair()` gives a Unix socket that holds only about 200 KB. Thus a test that sends more data before it reads must send from a thread.

### Old and new versions of Home Assistant

The integration must work on the oldest supported release and on the newest release. Two places adapt to the version at run time:

- the coordinator gives `config_entry` only when `DataUpdateCoordinator` accepts it;
- `const.device_entry_ids()` reads the config entry of a device from the attribute that the release supplies.

### The roll-up

The "All PCs" roll-up (`rollup.py`) is not part of one PC:

- `build_rollup()` is a pure function;
- a hub in `hass.data` listens to each coordinator;
- the platforms of one config entry add the entities. This is the first entry that Home Assistant sets up when the second PC comes;
- the hub also sends the usage on the other PCs to the PCs with a shared budget.

`tests_ha/test_rollup.py` covers the totals, the entities, the change of owner when Home Assistant deletes that entry, and what the hub sends to which PC.

### The workflow

The GitHub Actions workflow (`.github/workflows/test.yml`) runs the two test suites on each push and on each Monday. Thus a new Home Assistant release that breaks the integration shows in one week, also without code changes. The workflow also runs `hassfest` (the manifest check) and the HACS validation.

## Make the translations of the integration again

`scripts/gen_ha_strings.py` makes `custom_components/pcmole/strings.json` and `translations/en.json`. It also checks that each field in `services.yaml` has a translation:

```bash
python scripts/gen_ha_strings.py .
```

The script takes the device trigger types and their labels from `USER_TRIGGERS` and `PC_TRIGGERS` in `pcmole/entities.py`. When the two lists in `custom_components/pcmole/const.py` are different, the script writes them again. Run the script after you add an event.

## The parts of the orchestrator

`pcmole/core.py` contains the main loop: the tick and its steps, the sessions, the actions of the time keeper, the activity count and the events. The rest of the `Orchestrator` class is in mix-ins, one file for each topic. Each method is in exactly one mix-in, and a test checks this.

| File | Contents |
|---|---|
| `commands.py` | The two command dispatchers and what they do |
| `payloads.py` | The state of the PC and of each user, the entity catalog, the health data, the read-only API backend |
| `agentlink.py` | The agents: reports, one agent for each seat, messages, the tray status, the lock, `agent.required` |
| `closing.py` | The rule and focus decisions; the rules of a user as they are in force |
| `reloading.py` | The reload of `config.yaml`, the change of mode, the work settings |
| `mytime.py` | The page for the user, the codes for more time, the export, the day schedule |
| `corebase.py` | The constants, small helpers, and the two records that the parts share |

All mix-ins log as `pcmole.core`. `core.py` gives each name of `corebase.py` again, so `from pcmole.core import ...` continues to work. A mix-in never imports `core`.

`pcmole/statekeys.py` defines the names of the state one time (`User.USED_MINUTES`, `Pc.DEGRADED`, `Rule.STATE`). The entity catalog and the code that makes the state both use these constants. Before this, an entity was without a value because a name was only on one side. For a new entity that reads a new value, do these steps:

1. Add the constant.
2. Use it in `entities.py`.
3. Use it where the service makes the value.

## Texts and translations

`pcmole/messages.py` contains the English texts for the user, by name. `pcmole/messages_lang.py` contains the Hungarian, German, French and Spanish texts. To add a text, do these steps:

1. Add it to `EN` and to each language. The tests fail until each language has the text with the same placeholders.
2. Use it through `self.messages("name", n=5)` of the orchestrator.

A text with a number that can be 1 can have a second form `<name>_one`. The "My time" page contains the English texts. It gets the other languages from the service (`page_*`). The tray menu gets its texts with the settings of the agent (`menu_*`).

## The schema of config.yaml

`pcmole/schema.py` makes `config.schema.json` from the configuration reader. After you add or rename a setting, run:

```bash
python -m pcmole schema --out config.schema.json
```

The tests fail in these cases:

- the file is not the output of the program;
- a setting is not in `config.example.yaml` (a line with a comment is enough);
- the example contains a name that the reader does not know.

## Keep the example configuration the same

`pcmole/example_config.py` contains `config.example.yaml` for the `init-config` command. After you edit the example, run:

```bash
python scripts/sync_example_config.py
```

## Build the standalone version

GitHub Actions builds the standalone version on each push (`.github/workflows/build.yml`). It tests the zip file on a real Windows computer:

1. It runs `selftest` to show that each bundled part loads.
2. It installs the service with `install.ps1`.
3. It checks that the service runs with the hardened permissions.
4. It uninstalls the service.

The workflow run keeps the zip file as an artifact.

### Exact packages

The build installs exactly the packages in `packaging/requirements-lock.txt`, with their hashes (`pip install --require-hashes`). To use newer versions, do these steps:

1. Run `python packaging/make_lock.py`.
2. Examine the difference.
3. Commit it.

The lock is for the Python version of the build. `PYTHON_VERSION` in the script must be the same as `python-version` in `build.yml`. The build also writes a `VERSION` file into the package. The self-update refuses a download whose `VERSION` is not the tag of the release, or not newer than the installed version.

### Signatures

The signature step runs in a separate job (`package`). This job runs only for a release, in the GitHub environment `release-signing`, and runs no code from the repository or from PyPI. Put the certificate secrets (`SIGN_PFX_BASE64`, `SIGN_PFX_PASSWORD`) in that environment, and give it required reviewers.

With the secrets, the job does these steps:

1. It signs the two executables.
2. It signs the PowerShell scripts (`install.ps1`, `uninstall.ps1`, `defender-exclusion.ps1`).
3. It makes `pcmole.cat`, a catalog of each file in the package (`New-FileCatalog`).
4. It signs the catalog.

The self-update of a signed copy needs all of these parts (`pcmole/codesign.py`: the two executables, `install.ps1` and the catalog). Thus a signed build from a different source must do the same steps:

1. Sign the executables and `install.ps1`.
2. Make the catalog last, over the finished package folder.
3. Sign the catalog.
4. Do not change any file after that.

A signature changes a script. Thus sign the scripts before you make the catalog.

### Build on your own Windows PC

```powershell
pip install -r packaging/requirements-build.txt
python packaging/make_icon.py
pyinstaller --noconfirm --clean packaging/pcmole.spec
dist\pcmole\pcmole.exe selftest
```

Then do these steps:

1. Copy `install.ps1`, `install.cmd`, `uninstall.ps1`, `uninstall.cmd`, `README-FIRST.txt` and `defender-exclusion.ps1` from `packaging/` into `dist\pcmole`.
2. Also copy `config.example.yaml` and `LICENSE` into `dist\pcmole`.
3. Zip that folder as `pcmole\` in `pcmole-<version>-windows-x64.zip`. The self-update looks for this name and this structure in a release.

The spec includes `tzdata`, the time zone database for `time_limits.time_zone`.

### The PC Link package

The release workflow adds the package a second time, as `PCLink-<version>-windows-x64.zip`, with a `PCLink\` folder and a `pclink.exe` (a copy of `pcmole.exe`). The updater of PC Link (the name before 0.7.0) looks for this file, and `install.ps1` takes over such an installation. When no PC Link installation needs an update, remove this step from `release.yml` and the takeover from `install.ps1`.

## Icons

`packaging/make_icon.py` draws the icon (a monitor that shows a clock, on a green tile) with the standard library only. Without arguments, it writes `packaging/pcmole.ico` for the executables (16 to 256 pixels). The build makes this file. It is not in the repository.

The brand images of the integration are in the repository. After you change the drawing, make them again:

```bash
python packaging/make_icon.py --brand custom_components/pcmole/brand
```

`packaging/entry_pcmole.py` and `packaging/entry_agent.py` are the entry scripts. PyInstaller runs entry scripts as top-level code, so they must use absolute imports. In the build, `pcmole.runtime.is_frozen()` is true: the service registers `pcmole.exe service` as its program and starts the agents as `pcmole-agent.exe`.

## Important tests

- **`tests/test_review_fixes.py`**: tests for the faults of a full review. They cover the PIN gate, the command results, the check of the configuration and the IPC line reader. They also cover a WebSocket client that stops, the usage report, the block list, and the idle and away counters.
- **`tests/test_updater.py`**: the version comparison, the release selection, the download checks and the archive extraction of the self-update, without the network.
- **`tests/test_ideas.py`**: the fixed time zone, rules from Home Assistant (with the check of what allows more) and weekly limits for each rule. It also covers the read-only token, the display switch, the signature rules of an update, and shared budgets. One test reads real signatures with PowerShell and runs only on Windows.
- **`tests/test_review3_real.py`**: the security parts, for real, without administrator rights. It tests the exclusive listeners on the two loopback (or wildcard) addresses and a program that takes `[::1]`. It tests the handshake between agent and service over real sockets, and the watch of the agent on its service with real processes. It also tests Authenticode signatures and a catalog read with PowerShell, and the network adapters. Last, it tests a data folder with a real junction and hard link (`mklink`). On other systems, pytest skips the Windows-only tests.
- **`tests/test_review4_*.py`**: the tests from the fourth review (`docs/REVIEW-2026-12-ISSUES.md`):
  - `_fixes`: a group of tests for each fault;
  - `_database`: the database alone: its schema, a flush that fails half-way, several threads, a random comparison with a model, and the duration of operations;
  - `_usecases`: full days on its own clock. It compares the entity catalog with the published state, the commands, the actions of the integration and the documentation. Stand-ins replace all parts that can act on the PC: power, Windows Update, shell commands. A guard fails the test if a call gets past them.
- **`tests/test_review5_*.py`**: the work after that review:
  - `_issues`: the recorded faults, one group for each `D-..`;
  - `_reliability`: the database backups and restore, a start without the database, and the watchdog of the main loop. It also covers account changes off the loop, `agent.required`, and the states with only the changes;
  - `_features`: the pause that ends at its time, profiles by date, "My time", codes for more time, the day schedule and the export;
  - `_texts_and_tools`: the translations, the warnings of the configuration, the schema and the diagnostics file;
  - `_quality`: the facts that the project states about itself (the names of the state, the example configuration, the Python versions, the static checks).
- **`tests_ha/test_review5.py`**: the Home Assistant side of the same work: partial states, the fields of the pause, the repairs.
- **`tests/test_review4_gui.py`**: runs the script of the setup page and of the "My activity" page in **Node.js**, against a small stand-in for the page. Each current Node.js version works, without packages. It reads the result with an HTML parser. Without `node` in the path, pytest skips these tests. The same file puts a real tray icon into the notification area, but only on Windows with pywin32 and a desktop. The icon shows for a few seconds during the test.

The unit tests do not cover the parts that need administrator rights or real hardware:

- the installation of the service and the permissions of the data folder;
- the sign-in block, the tray, UI Automation, Core Audio and the display switch;
- the installation of a really signed update.

The signature step of the build workflow only runs with a certificate. The build workflow installs the service on a real Windows computer. A person checks the rest by hand, or with the user simulator.

## Test on a real PC from the side of the user

[`tools/usersim`](../tools/usersim/README.md) is a user simulator: a portable `pcmole-usersim.exe` that runs in the session of a test account. In parental mode, this is the account of a limited user. In workplace mode, it is the account of an employee.

Over HTTP, the simulator uses programs (stand-ins with any name) and websites, becomes idle, plays sound, locks the screen and stops the agent. It also records what the user sees: closed programs and tabs, messages, message boxes, the lock and the sign-out.

- **Scenarios** such as `smoke`, `blocked_app`, `time_up`, `measure`, `security` and `workplace_privacy` compare that record with the local API of PC Mole.
- **Access**: through the relay of the local API (`pcmole/usersim_relay.py`, the **User simulator relay** switch), or directly with `--lan`.
- **Build**: `venv\Scripts\python.exe tools\usersim\build.py`.
- **Tests**: `tests/test_usersim.py` covers its pure parts and its HTTP server on each operating system. `tests/test_usersim_relay.py` covers the relay from end to end. On Windows, it also covers which connections the simulator trusts without a token.

## Release

1. Change the version in `pcmole/__init__.py`, `pyproject.toml` and `custom_components/pcmole/manifest.json` to the same value.
2. Add a section for it to `CHANGELOG.md`. The tests fail when the three numbers are different or the section is missing.
3. Merge to `main`.
4. Publish the release in one of these ways:
   - In GitHub, open **Actions → Release → Run workflow** on `main`. The workflow makes the tag `vX.Y.Z`.
   - Push a tag: `git tag -a vX.Y.Z -m "PC Mole X.Y.Z" && git push origin vX.Y.Z`.
   - Make the release by hand on GitHub with a new tag `vX.Y.Z`. The workflow then adds the zip file.

The workflow (`.github/workflows/release.yml`) builds and tests the Windows zip file and compares the tag with the three version numbers. It publishes the release with the zip file, and with the section of the changelog as the release notes. The Marketplace and HACS install the integration from the tag of the release.
