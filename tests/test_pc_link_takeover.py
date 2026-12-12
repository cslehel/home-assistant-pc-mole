"""PC Mole was called PC Link before 0.7.0.  An installation of PC Link is taken over by the
installer, and PC Link's own updater finds a package it accepts in every release."""
from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

from pcmole import updater as up

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = sys.platform == "win32"
# what PC Link's updater (up to 0.6.7) looks for in a release, and in the package
PC_LINK_ASSET_RE = re.compile(r"^PCLink-.+-windows-x64\.zip$", re.I)


def read(*parts: str) -> str:
    with open(os.path.join(ROOT, *parts), "r", encoding="utf-8") as fh:
        return fh.read()


def _function(script: str, name: str) -> str:
    """The text of one top-level function of a PowerShell script."""
    match = re.search(r"^function " + re.escape(name) + r"\b.*?^}\n", script, re.M | re.S)
    assert match, name
    return match.group(0)


def test_installer_takes_pc_link_over_and_removes_it_only_when_pc_mole_runs():
    script = read("packaging", "install.ps1")
    main = script.split('Write-Host "== Home Assistant PC Mole installer =="', 1)[1]
    # the new version has shown that it runs before PC Link is stopped
    assert main.index("$staged version") < main.index("    Stop-Legacy")
    # its data is copied before the configuration is checked, and PC Link's own folder is never moved or changed
    assert main.index("    Copy-LegacyData") < main.index("check-config")
    copy = _function(script, "Copy-LegacyData")
    assert "Move-Item" not in copy and "Remove-" not in copy
    assert "-LiteralPath $legacyData" in copy and "-Destination $dataDir" in copy
    assert "/inheritance:r" in copy and copy.index("/inheritance:r") < copy.index("Copy-Item")   # closed before the secrets arrive
    # what is left of PC Link goes after the new service has started and stayed up
    assert main.index("Start-Pcmole $exe $script:NewVersion") < main.index("Remove-Legacy $withData")
    remove = _function(script, "Remove-Legacy")
    assert "sc.exe delete $legacyService" in remove and "Remove-Folder $legacyData" in remove
    assert remove.index("if (-not $WithData) { return }") < remove.index("Remove-Folder $legacyData")


def test_installer_goes_back_to_pc_link_when_the_takeover_fails():
    script = read("packaging", "install.ps1")
    assert "if ($script:TookOver) { $RolledBack = Undo-Takeover }" in _function(script, "Fail")
    undo = _function(script, "Undo-Takeover")
    assert "sc.exe delete pcmole" in undo and "Remove-Folder $dataDir" in undo
    assert "Start-Service -Name $legacyService" in undo
    assert "$legacyData" in undo and "Remove-Folder $legacyData" not in undo and "Remove-Folder $legacyDir" not in undo
    # nothing to go back to once the new service runs
    main = script.split('Write-Host "== Home Assistant PC Mole installer =="', 1)[1]
    assert main.index("$withData = $script:TookOver") < main.index("$script:TookOver = $false") < main.index("Remove-Legacy $withData")
    # PowerShell's names are not case-sensitive: a "$tookOver" would be $script:TookOver itself, and false by then
    assert not re.search(r"\$tookover\b", script.replace("$script:TookOver", ""), re.I)


def test_users_agent_folders_are_renamed_while_no_agent_runs_and_never_opened():
    script = read("packaging", "install.ps1")
    main = script.split('Write-Host "== Home Assistant PC Mole installer =="', 1)[1]
    # after PC Link's agents are stopped, before the new service (and with it the new agents) starts
    assert main.index("    Stop-Legacy") < main.index("    Move-LegacyUserFolders") < main.index("Start-Pcmole $exe $script:NewVersion")
    move = _function(script, "Move-LegacyUserFolders")
    # the folders are the users' own: a rename of a real folder, nothing in it read, followed or deleted as SYSTEM
    assert "[IO.Directory]::Move($old, $now)" in move and "Test-ReparsePoint $old" in move
    assert "-Recurse" not in move and "Remove-" not in move and "Copy-Item" not in move
    assert "Restore-LegacyUserFolders" in _function(script, "Undo-Takeover")
    assert "AppData" not in _function(script, "Remove-Legacy")


def test_installer_does_not_install_into_pc_links_folder():
    script = read("packaging", "install.ps1")
    # PC Link's updater passes its own program folder as -InstallDir
    assert '-ieq $legacyDir) { $InstallDir = Join-Path $env:ProgramFiles "PC Mole" }' in script
    assert script.index("-ieq $legacyDir)") < script.index("if (-not (Test-Admin))")
    # ... and the pclink.exe its package carries is not installed
    assert 'Remove-Item -LiteralPath (Join-Path $new "pclink.exe")' in script


@pytest.mark.skipif(not WINDOWS, reason="needs Windows PowerShell")
def test_config_paths_into_pc_links_folder_are_corrected():
    function = _function(read("packaging", "install.ps1"), "Convert-LegacyConfigText")
    config = "\n".join([
        "api:",
        "  tls_cert: 'C:\\ProgramData\\PCLink\\api-cert.pem'",
        "  tls_key: C:/ProgramData/pclink/api-key.pem",
        '  other: "C:\\\\ProgramData\\\\PCLink\\\\x.pem"',
        "storage:",
        "  path: D:\\data\\pclink.db",
        "updates:",
        "  repository: cslehel/home-assistant-pc-link",
        "users: [pclink, PCLinker]   # names stay as they are",
        "note: C:\\ProgramData\\PCLinkOther\\file",
    ])
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    done = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command",
                           function + "\n[Console]::Out.Write((Convert-LegacyConfigText ([Console]::In.ReadToEnd())))"],
                          input=config, capture_output=True, text=True, timeout=120, check=True)
    assert done.stdout.splitlines() == [
        "api:",
        "  tls_cert: 'C:\\ProgramData\\PC Mole\\api-cert.pem'",
        "  tls_key: C:/ProgramData/PC Mole/api-key.pem",
        '  other: "C:\\\\ProgramData\\\\PC Mole\\\\x.pem"',
        "storage:",
        "  path: D:\\data\\pcmole.db",
        "updates:",
        "  repository: cslehel/home-assistant-pc-mole",
        "users: [pclink, PCLinker]   # names stay as they are",
        "note: C:\\ProgramData\\PCLinkOther\\file",
    ]


def test_release_carries_the_package_pc_links_updater_accepts():
    workflow = read(".github", "workflows", "release.yml")
    name = re.search(r'legacy="([^"]+)"', workflow).group(1)
    assert PC_LINK_ASSET_RE.match(name.replace("${TAG#v}", "0.7.0"))
    # a PCLink folder with a pclink.exe (and the VERSION file and install.ps1 of the package) in it
    assert "mv pclink-package/pcmole pclink-package/PCLink" in workflow
    assert "cp pclink-package/PCLink/pcmole.exe pclink-package/PCLink/pclink.exe" in workflow
    assert workflow.count('"$ZIP" "$LEGACY_ZIP"') == 3   # attached wherever the release's own zip is
    # zip and unzip read their options from the variables ZIP and UNZIP: the step that runs them has neither
    step = workflow.split("id: pclink", 1)[1].split("- name:", 1)[0]
    assert "zip -q -r" in step and not re.search(r"^\s+(ZIP|UNZIP|ZIPOPT):", step, re.M)


def test_the_updater_takes_its_own_package_not_pc_links():
    release = {"tag_name": "v0.7.0", "assets": [{"name": "PCLink-0.7.0-windows-x64.zip"}, {"name": "pcmole-0.7.0-windows-x64.zip"}]}
    assert up.release_asset(release)["name"] == "pcmole-0.7.0-windows-x64.zip"
    assert up.release_asset({"assets": [{"name": "PCLink-0.7.0-windows-x64.zip"}]}) is None
    assert not PC_LINK_ASSET_RE.match("pcmole-0.7.0-windows-x64.zip")
