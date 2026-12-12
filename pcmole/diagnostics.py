"""``pcmole diagnostics``: what is asked for when somebody reports a problem, in one zip.

The configuration with its secrets taken out, the last log files, what
``check-config`` and ``selftest`` print, the health figures of the running
service and a list of what is in the data folder.  Nothing leaves the PC: the
file is written next to where the command was run, for its owner to look through
and send.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import platform
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any, Callable, Optional

import yaml

from . import __version__

# settings whose value is a secret, wherever in the file they stand
SECRET_KEYS = frozenset({"token", "read_token", "admin_token", "parent_pin", "parent_pin_hash", "parent_pin_sha256",
                         "github_token", "password", "secret"})
# settings whose text is somebody's own (a command line may carry a password)
PRIVATE_KEYS = frozenset({"command", "launch"})
REDACTED = "(removed)"
MAX_LOG_BYTES = 512 * 1024        # of each log file, its end
MAX_LOG_FILES = 12
_SECRET_LINE = re.compile(r"^(\s*-?\s*)(" + "|".join(sorted(SECRET_KEYS | PRIVATE_KEYS)) + r")(\s*:\s*)(\S.*)$", re.I)
# ... and the same settings inside a mapping written on one line: {token: abc, port: 1}
_INLINE_SECRET = re.compile(r"\b(" + "|".join(sorted(SECRET_KEYS | PRIVATE_KEYS)) + r")(\s*:\s*)"
                            r"(\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^,}\n]+)", re.I)
_LOOKS_SECRET = re.compile(r"^[A-Za-z0-9_\-+/=]{24,}$")   # a long random-looking value under a name we do not know


def redact(value: Any, key: str = "", inside_codes: bool = False) -> Any:
    """``value`` (parsed YAML) with every secret replaced: the tokens, the PIN in each of its
    forms, the secrets of the offline codes, command lines - and anything that looks like a
    key under a name this version does not know."""
    name = key.lower()
    if isinstance(value, dict):
        codes = inside_codes or name == "offline_codes"
        return {k: redact(v, str(k), codes) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, key, inside_codes) for v in value]
    if value is None or isinstance(value, bool):
        return value
    if name in SECRET_KEYS or name in PRIVATE_KEYS:
        return REDACTED
    if inside_codes and name != "valid_seconds":
        return REDACTED
    if isinstance(value, str) and _LOOKS_SECRET.match(value) and ("token" in name or "secret" in name or "key" in name):
        return REDACTED
    return value


def redact_config_text(text: str) -> str:
    """config.yaml as it can be shown to somebody else.  A file that is YAML is written out
    again from what was read (the comments are lost: they may quote a token); one that is not
    is gone through line by line."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        data = None
    if isinstance(data, dict):
        return "# secrets removed by 'pcmole diagnostics' (comments are not included)\n" + \
            yaml.safe_dump(redact(data), sort_keys=False, allow_unicode=True, default_flow_style=False)
    lines = []
    in_codes = False
    codes_indent = 0
    for line in text.splitlines():
        stripped = line.split("#", 1)[0]
        indent = len(stripped) - len(stripped.lstrip())
        if re.match(r"^\s*offline_codes\s*:", stripped):
            in_codes, codes_indent = True, indent
            lines.append(stripped.split(":", 1)[0] + ":")   # (what follows on the line may be the secrets)
            continue
        if in_codes and stripped.strip() and indent <= codes_indent:
            in_codes = False   # the block is over: a line that is not further in
        found = _SECRET_LINE.match(stripped)
        if found:
            lines.append(f"{found.group(1)}{found.group(2)}{found.group(3)}{REDACTED}")
        elif in_codes and ":" in stripped:
            lines.append(stripped.split(":", 1)[0] + f": {REDACTED}")
        else:   # (comments go: one of them may quote a token)
            lines.append(_INLINE_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", stripped).rstrip())
    return "# this file is not valid YAML; secrets removed line by line by 'pcmole diagnostics'\n" + "\n".join(lines) + "\n"


def _platform_text() -> str:
    """The system this runs on, in a line - put together from what Python knows without starting
    a program (``platform.platform()`` runs ``uname -p`` on some systems)."""
    try:
        parts = (platform.system(), platform.release(), platform.version(), platform.machine())
    except Exception:  # noqa: BLE001 - a line of a report, never a reason to have none
        return sys.platform
    return " ".join(part for part in parts if part) or sys.platform


def _tail(path: str, limit: int = MAX_LOG_BYTES) -> bytes:
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        fh.seek(max(0, size - limit))
        data = fh.read()
    return (b"... (the first %d bytes are left out)\n" % (size - limit) if size > limit else b"") + data


def _captured(function: Callable[[], Any]) -> str:
    """What a command prints, and how it ended."""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = function()
    except SystemExit as exc:
        code = exc.code
    except Exception as exc:  # noqa: BLE001 - whatever it is, it is what the report needs
        code = f"{type(exc).__name__}: {exc}"
    return out.getvalue() + f"\n(exit code: {code})\n"


def _folder_listing(folder: str) -> str:
    lines = [f"{folder}:"]
    try:
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            for name in sorted(files):
                item = os.path.join(root, name)
                try:
                    info = os.stat(item)
                    lines.append(f"  {os.path.relpath(item, folder)}\t{info.st_size} bytes\t"
                                 f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(info.st_mtime))}")
                except OSError as exc:
                    lines.append(f"  {os.path.relpath(item, folder)}\t(cannot be read: {exc})")
    except OSError as exc:
        lines.append(f"  (cannot be listed: {exc})")
    return "\n".join(lines) + "\n"


def service_health(cfg: Any, timeout: float = 3.0) -> dict[str, Any]:
    """The running service's own health figures, asked over its local API on this PC (with the
    token of the configuration that was just read; nothing of the answer holds a secret)."""
    api = getattr(cfg, "api", None)
    if api is None or not api.enabled:
        return {"error": "the local API is switched off (api.enabled)"}
    tls = bool(api.tls_cert and api.tls_key)
    url = f"{'https' if tls else 'http'}://127.0.0.1:{int(api.port)}/api/health"
    request = urllib.request.Request(url)
    token = api.read_token or api.token
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    context = None
    if tls:   # the certificate is the service's own, for its name on the LAN: on this PC it is not checked
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return {"error": f"the service did not answer on {url}: {exc}"}


def build_bundle(target: str, config_path: str, *, check_config: Callable[[], Any], selftest: Callable[[], Any],
                 data_folder: Optional[str] = None, log_folder: Optional[str] = None,
                 health: Optional[Callable[[Any], dict[str, Any]]] = service_health) -> list[str]:
    """Write the zip to ``target``; returns the names of what is in it."""
    from .config import Config

    names: list[str] = []
    cfg = None
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        def add(name: str, content: Any) -> None:
            bundle.writestr(name, content)
            names.append(name)

        about = {"pcmole": __version__, "python": sys.version, "platform": _platform_text(),
                 "frozen": bool(getattr(sys, "frozen", False)), "made": time.strftime("%Y-%m-%d %H:%M:%S %z"),
                 "config": config_path}
        add("about.json", json.dumps(about, indent=2))
        try:
            with open(config_path, "r", encoding="utf-8") as fh:
                text = fh.read()
            add("config.redacted.yaml", redact_config_text(text))
        except (OSError, UnicodeDecodeError) as exc:
            add("config.redacted.yaml", f"# {config_path} could not be read: {exc}\n")
        try:
            cfg = Config.load(config_path)
            add("config-warnings.txt", "\n".join(cfg.warnings) + "\n" if cfg.warnings else "(none)\n")
        except Exception as exc:  # noqa: BLE001 - the report is about this
            add("config-warnings.txt", f"the configuration does not load: {exc}\n")
        add("check-config.txt", _captured(check_config))
        add("selftest.txt", _captured(selftest))
        if cfg is not None and health is not None:
            add("health.json", json.dumps(health(cfg), indent=2, default=str))
        logs = log_folder or (cfg.logging.path if cfg is not None else None)
        if logs and os.path.isdir(logs):
            files = sorted((f for f in os.listdir(logs) if ".log" in f),
                           key=lambda f: os.path.getmtime(os.path.join(logs, f)), reverse=True)
            for name in files[:MAX_LOG_FILES]:
                try:
                    add(f"logs/{name}", _tail(os.path.join(logs, name)))
                except OSError as exc:
                    add(f"logs/{name}.unreadable.txt", str(exc))
        if data_folder and os.path.isdir(data_folder):
            add("data-folder.txt", _folder_listing(data_folder))
    return names
