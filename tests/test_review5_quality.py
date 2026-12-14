"""What keeps the project's own facts true after the fourth review: one definition for the names
of the state, the example configuration and the settings that exist, the Python versions the
documentation and the workflow name, the static checks, and the parts core.py was split into."""
import ast
import dataclasses
import os
import re
import subprocess
import sys

import pytest
import yaml

from pcmole import config as c
from pcmole import core, statekeys
from pcmole.core import Orchestrator
from pcmole.entities import PC_TRIGGERS, USER_TRIGGERS
from pcmole.messages import EN
from pcmole.statekeys import Pc, Rule, User, nested, rule_key

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def tree_of(*parts):
    return ast.parse(read(*parts))


def constants(cls):
    return {name: value for name, value in vars(cls).items() if name.isupper()}


def names_used(module_tree, cls_name):
    """The constants of ``cls_name`` a module refers to (``User.USED_MINUTES`` -> USED_MINUTES)."""
    return {node.attr for node in ast.walk(module_tree)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == cls_name}


# -- one definition for the names of the state -------------------------------------------------------------------

PRODUCERS = ("payloads.py", "telemetry.py", "devices.py", "winupdate.py", "updater.py", "rules.py")


def test_every_name_is_defined_once_and_is_its_own_text():
    for cls in (User, Pc, Rule):
        found = constants(cls)
        assert found and len(set(found.values())) == len(found), cls.__name__
        for name, value in found.items():
            assert value == name.lower() and re.fullmatch(r"[a-z][a-z0-9_]*", value), (cls.__name__, name)
    assert rule_key("youtube") == "rules.youtube" and rule_key("youtube", Rule.STATE) == "rules.youtube.state"
    assert nested(User.USAGE_RECENT, "total_minutes") == "usage_recent.total_minutes"


def test_every_name_is_used_by_the_catalog_and_by_what_builds_the_state():
    catalog = tree_of("pcmole", "entities.py")
    produced = {"User": set(), "Pc": set(), "Rule": set()}
    for module in PRODUCERS:
        tree = tree_of("pcmole", module)
        for cls in produced:
            produced[cls] |= names_used(tree, cls)
    for cls in (User, Pc, Rule):
        defined = set(constants(cls))
        assert names_used(catalog, cls.__name__) == defined, (cls.__name__, defined ^ names_used(catalog, cls.__name__))
        assert defined <= produced[cls.__name__], (cls.__name__, sorted(defined - produced[cls.__name__]))


def test_the_catalog_writes_no_name_of_the_state_as_text():
    """A key or attribute mapping given as plain text is a name that exists on one side only."""
    positions = {"sensor": 2, "s": 2, "binary_sensor": 2, "switch": 2, "number": 2, "select": 2, "time": 2}
    keywords = {"attributes_key", "key", "installed_key", "latest_key", "in_progress_key", "url_key", "summary_key",
                "notes_key", "percentage_key"}
    plain = []
    for fn in ast.walk(tree_of("pcmole", "entities.py")):
        if not (isinstance(fn, ast.FunctionDef) and fn.name in ("pc_entities", "user_entities")):
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
            args = [node.args[positions[name]]] if name in positions and len(node.args) > positions[name] else []
            args += [kw.value for kw in node.keywords if kw.arg in keywords]
            for arg in args:
                for part in ([arg.body, arg.orelse] if isinstance(arg, ast.IfExp) else [arg]):
                    if isinstance(part, ast.Constant) and isinstance(part.value, str):
                        plain.append((fn.name, part.value))
    assert plain == []


def test_the_state_really_has_what_the_names_say():
    from tests.test_review4_usecases import Sim

    sim = Sim("""
device: {name: TestPC}
telemetry: {interval_seconds: 0}
time_limits:
  users:
    - name: kevin
      daily_limit_minutes: 60
      weekly_limit_minutes: 300
      bedtime: "21:00"
      wake_time: "07:00"
      rules: [{name: YouTube, sites: [youtube.com], daily_limit_minutes: 30, weekly_limit_minutes: 120}]
""")
    sim.login()
    sim.show(name="notepad.exe")
    sim.run(30)
    state = sim.state()
    workplace_only = {User.WORK_MINUTES, User.OTHER_MINUTES, User.WORK_DETAILS, User.OTHER_DETAILS}
    assert set(constants(User).values()) - workplace_only <= set(state)
    rule = state[statekeys.RULES]["youtube"]
    assert set(constants(Rule).values()) <= set(rule)
    own = {Pc.DEGRADED, Pc.HEALTH, Pc.MODE, Pc.CONFIG_WARNINGS, Pc.CONFIG_WARNING_DETAILS, Pc.SERVICE_INFO, Pc.SESSIONS,
           Pc.ADMIN_ACCOUNT, Pc.TIME_LIMITS_ENABLED, Pc.PARENT_PRESENT, Pc.ACTIVE_SESSIONS}
    assert own <= set(sim.api.pc)


# -- the example configuration and the settings that exist -----------------------------------------------------------

SECTIONS = {
    "device": c.DeviceConfig, "telemetry": c.TelemetryConfig, "hardware_sensors": c.HardwareSensorsConfig,
    "time_limits": c.TimeLimitsConfig, "activity": c.ActivityConfig, "agent": c.AgentConfig, "multiseat": c.MultiseatConfig,
    "storage": c.StorageConfig, "logging": c.LoggingConfig, "power": c.PowerConfig, "windows_update": c.WindowsUpdateConfig,
    "screenshots": c.ScreenshotsConfig, "updates": c.UpdatesConfig, "api": c.ApiConfig, "fleet": c.FleetConfig,
    "workplace": c.WorkplaceConfig, "focus": c.FocusConfig, "breaks": c.BreakConfig, "time_requests": c.TimeRequestsConfig,
    "rewards": c.RewardConfig, "commands": c.CustomCommand, "apps": c.AppLauncher, "offline_codes": c.OfflineCodesConfig,
}
# other spellings the reader takes for a setting that is in the example under its main name
ALIASES = {"allowed_windows", "daily_limit", "rollover", "wake", "weekly_limit", "app", "block", "category", "domains", "site"}
INTERNAL = {"work_windows"}                    # derived by the program, not a setting
# names in the example that are somebody's own: profiles, the texts of messages:, and days
EXAMPLE_NAMES = {"holiday", "exam_week", "weekend", "weekdays", "all", "fri", "time_over", "warn_daily"}


def example_names():
    return set(re.findall(r"^[ #]*?([a-z_][a-z0-9_]*)\s*:", read("config.example.yaml"), re.M))


def test_every_setting_that_exists_is_in_the_example():
    named = example_names()
    missing = []
    for section, cls in SECTIONS.items():
        missing += [f"{section}.{f.name}" for f in dataclasses.fields(cls) if f.name not in named and f.name not in INTERNAL]
    missing += [f"user.{key}" for key in c.USER_KEYS if key not in named and key not in ALIASES]
    missing += [f"rule.{key}" for key in c.RULE_KEYS if key not in named and key not in ALIASES]
    missing += [key for key in c.TOP_LEVEL_KEYS if key not in named]
    assert missing == [], "a setting without a line in config.example.yaml (commented out is enough)"


def test_every_setting_named_in_the_example_exists():
    known = set(c.TOP_LEVEL_KEYS) | set(c.USER_KEYS) | set(c.RULE_KEYS) | set(c.PROFILE_KEYS) | set(EN)
    for cls in SECTIONS.values():
        known |= {f.name for f in dataclasses.fields(cls)}
    assert sorted(example_names() - known - EXAMPLE_NAMES) == [], "a name in config.example.yaml that PC Mole does not read"
    assert ALIASES <= set(c.USER_KEYS) | set(c.RULE_KEYS)


def test_the_example_and_its_embedded_copy_are_the_same():
    from pcmole.example_config import EMBEDDED

    assert EMBEDDED == read("config.example.yaml"), "run: python scripts/sync_example_config.py"


# -- Python versions, the workflow and the static checks ------------------------------------------------------------------

def workflow():
    return yaml.safe_load(read(".github", "workflows", "test.yml"))["jobs"]


def test_the_python_the_project_asks_for_is_the_oldest_one_tested():
    pyproject = read("pyproject.toml")
    floor = re.search(r'requires-python = ">=(\d+\.\d+)"', pyproject).group(1)
    versions = workflow()["service"]["strategy"]["matrix"]["python-version"]
    assert floor == min(versions, key=lambda v: tuple(map(int, v.split(".")))) == "3.11"
    assert "3.14" in versions
    assert f"It needs Python {floor} or newer" in read("docs", "INSTALL.md")
    assert f'target-version = "py{floor.replace(".", "")}"' in pyproject and f'python_version = "{floor}"' in pyproject
    assert sys.version_info >= tuple(map(int, floor.split(".")))


def test_the_documentation_names_the_pythons_of_the_workflow():
    jobs = workflow()
    development = read("docs", "DEVELOPMENT.md")
    for item in jobs["integration"]["strategy"]["matrix"]["include"]:
        label = "newest release" if item["name"].startswith("newest") else "oldest supported (2024.3)"
        assert f"| {label} | {item['python-version']} |" in development, item["name"]
    for version in jobs["service"]["strategy"]["matrix"]["python-version"]:
        assert version in development
    build = yaml.safe_load(read(".github", "workflows", "build.yml"))
    built_with = {step["with"]["python-version"] for job in build["jobs"].values() for step in job.get("steps", [])
                  if "setup-python" in str(step.get("uses", ""))}
    windows = [step["with"]["python-version"] for step in jobs["service-windows"]["steps"] if "setup-python" in str(step.get("uses", ""))]
    assert built_with == set(windows), "the Windows test job runs the Python the standalone build ships"


def test_the_workflow_runs_the_tests_on_windows_the_static_checks_and_coverage():
    jobs = workflow()
    assert jobs["service-windows"]["runs-on"] == "windows-latest"
    runs = lambda job: [step.get("run", "") for step in jobs[job]["steps"]]      # noqa: E731
    assert any("requirements-windows.txt" in run for run in runs("service-windows")) and "pytest -q" in runs("service-windows")
    assert "ruff check ." in runs("lint") and "mypy" in runs("lint")
    assert any("--cov" in run for run in runs("service"))
    for job in jobs.values():                                     # every action is pinned to a commit
        for step in job.get("steps", []):
            if "uses" in step:
                assert re.search(r"@[0-9a-f]{40}$", step["uses"]), step["uses"]
    dev = read("requirements-dev.txt")
    for tool in ("pytest", "pytest-cov", "ruff", "mypy"):
        assert re.search(rf"^{tool}\b", dev, re.M), tool


@pytest.mark.parametrize("command", [["ruff", "check", "."], ["mypy"]])
def test_the_static_checks_pass(command):
    """What the lint job runs - here for whoever runs the tests at their desk.  Skipped where the
    tool is not installed (requirements-dev.txt has both) and in the workflow, whose lint job
    runs the same two commands once instead of once per Python version."""
    if os.environ.get("CI"):
        pytest.skip("the lint job runs this")
    pytest.importorskip(command[0])
    result = subprocess.run([sys.executable, "-m", *command], cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]


# -- the parts of the orchestrator ------------------------------------------------------------------------------------

PARTS = {"commands": "CommandsMixin", "payloads": "PayloadsMixin", "agentlink": "AgentLinkMixin", "closing": "ClosingMixin",
         "reloading": "ReloadMixin", "mytime": "MyTimeMixin"}


def test_core_is_no_longer_one_class_of_four_thousand_lines():
    lines = {name: read("pcmole", f"{name}.py").count("\n") for name in ("core", *PARTS, "corebase")}
    assert lines["core"] < 1600, lines
    assert all(count < 1400 for count in lines.values()), lines
    bases = [base.__name__ for base in Orchestrator.__mro__]
    assert bases[0] == "Orchestrator" and set(PARTS.values()) <= set(bases)


def test_no_method_is_defined_in_two_parts():
    owners = {}
    for name in ("core", *PARTS):
        for node in tree_of("pcmole", f"{name}.py").body:
            if isinstance(node, ast.ClassDef) and node.name in ("Orchestrator", *PARTS.values()):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef):
                        assert item.name not in owners, f"{item.name} is in {owners[item.name]} and in {name}"
                        owners[item.name] = name
    assert len(owners) > 180
    # what tests and other modules reach through core is still there
    for name in ("NEVER", "CLOSE_ESCALATE_SECONDS", "MIN_TICK_PAUSE", "notify_level", "normalize_block_item", "agent_settings",
                 "_public_url", "_clean", "build_orchestrator", "my_data_server", "UNKNOWN_SITE_CONFIRM_SECONDS"):
        assert hasattr(core, name), name


def test_the_parts_log_under_one_name_and_share_through_corebase():
    for name in PARTS:
        source = read("pcmole", f"{name}.py")
        assert "from .core import" not in source and "import core" not in source, name      # no way back up
        if "log." in source:
            assert 'logging.getLogger("pcmole.core")' in source, name


def test_every_event_that_is_announced_can_trigger_an_automation():
    source = "".join(read("pcmole", f"{name}.py") for name in ("core", *PARTS))
    user = set(re.findall(r'_emit_user_event\(\s*[\w.\[\]"]+,\s*"([a-z_]+)"', source))
    pc = set(re.findall(r'_emit_pc_event\(\s*"([a-z_]+)"', source))
    assert len(user) > 25 and len(pc) > 4
    assert user <= set(USER_TRIGGERS), sorted(user - set(USER_TRIGGERS))
    assert pc <= set(PC_TRIGGERS), sorted(pc - set(PC_TRIGGERS))
