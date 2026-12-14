# Antivirus programs, SmartScreen and false positives

This document tells you why antivirus programs can report PC Mole, and how to prevent these reports. For the meaning of the terms, see [TERMS.md](TERMS.md).

## Why antivirus programs can report PC Mole

Nobody can guarantee that no antivirus program reports a program. PC Mole correctly does these actions, and behavior-based antivirus engines watch them closely:

- it starts a process in the **session of a different user** with the token of that user (`CreateProcessAsUser`);
- it **signs out users** and changes the **logon hours** of accounts (`NetUserSetInfo`, `net.exe user /times`);
- it runs as a **LocalSystem service** that **resists a stop**;
- it reads other windows through **UI Automation**;
- during a self-update, the service starts **PowerShell** to read the signatures of the download and to run its installer.

PC Mole must do these actions. The correct method to prevent reports is **openness, a code signature and an exclusion**, never hidden code. A packed or hidden program makes reports *more* likely and damages the SmartScreen reputation.

## How to prevent false positives

1. **Sign the executables.** An unsigned executable from an unknown publisher is the most frequent cause of a false positive. The standalone version is no exception. See [Sign the executables](#sign-the-executables).
2. **Build the program correctly.** The standalone version already follows the rules that keep the heuristics calm (`packaging/pcmole.spec`):
   - a build in one folder, not one self-extracting file;
   - no UPX compression;
   - a Windows version resource and an icon;
   - each build comes from the public source code, through GitHub Actions. Thus each person can check what went into it.
3. **Use a Python install if necessary.** A Python install runs the service through the official, signed `python.exe` and `pythonservice.exe`. Thus it has no executable of its own. Use it if a strict antivirus program does not accept the unsigned standalone version.
4. **Add an exclusion** for the installation folder on the PC. An administrator does this once. `defender-exclusion.ps1` (in the zip file and in `packaging/`) contains the steps for Microsoft Defender. Do this only on PCs that you own.
5. **Report false positives** to each vendor that reports a signed build. For Microsoft, use https://www.microsoft.com/wdsi/filesubmission. Other vendors have similar forms.
6. **Keep the project open and reproducible.** A public repository and signed releases from a known publisher change an "unknown program" into a "trusted app".

## Sign the executables

The build workflow signs `pcmole.exe` and `pcmole-agent.exe` automatically when the repository has a code-signing certificate in two secrets:

- `SIGN_PFX_BASE64`: the `.pfx` file, base64-encoded;
- `SIGN_PFX_PASSWORD`: its password.

To sign by hand, run this command:

```powershell
signtool sign /f cert.pfx /p <password> /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 pcmole.exe pcmole-agent.exe
```

A signature alone does not stop the SmartScreen warning. With an OV or an EV certificate, SmartScreen shows a warning until the app has a reputation. The warning shows the verified publisher name. EV certificates no longer bypass SmartScreen. Source: [SmartScreen reputation for Windows app developers](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/smartscreen-reputation) (Microsoft Learn).

The signature also protects the self-update: a signed copy installs only an update with a signature of the same publisher. For this, `install.ps1` must also have a signature, and the package must contain a signed catalog of all its files (`pcmole.cat`). The workflow does the two.

> [!CAUTION]
> **If you sign a build by hand, also sign `install.ps1` and make the signed catalog.** Do the steps in [DEVELOPMENT.md](DEVELOPMENT.md#build-the-standalone-version). Otherwise the PC refuses to update itself to that build. See [SECURITY.md](SECURITY.md#code-signature-of-an-update).

## What PC Mole does not do

PC Mole does not hide its code, pack it, encrypt its strings, replace other processes, disable Defender, or hide itself from the process list. These methods have these results:

- more reports from antivirus programs;
- a damaged reputation of the code signature;
- a program that works against the owner of the PC.

PC Mole gets its tamper resistance from the supported service permissions of Windows (see [SECURITY.md](SECURITY.md)).

## Recommended installation

For a home setup, do these steps:

1. Use the standalone version from the Releases page. Use a signed build if you configured a certificate.
2. Unblock the zip file before you extract it.
3. Run `install.cmd`.
4. If your antivirus program reports PC Mole, run `defender-exclusion.ps1` as administrator. Also report the false positive to the vendor.
5. If a strict antivirus program still refuses PC Mole, use the Python install.
