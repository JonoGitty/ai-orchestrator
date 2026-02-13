#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence
import urllib.request
import urllib.error
import urllib.parse
import threading

# Resolve project base and log file
BASE_DIR = Path(__file__).resolve().parents[1]
RUNTIME_DIR = BASE_DIR / "runtime"
LOG_FILE = RUNTIME_DIR / "command_log.jsonl"

RUNTIME_DIR.mkdir(parents=True, exist_ok=True)

MAX_CAPTURE = 8192  # chars per stream to keep in log

# Bridge approval integration (HTTP callback)
# If ORCHESTRATOR_APPROVAL_URL and ORCHESTRATOR_TOKEN are set, "write"
# mode commands will be sent to the local bridge for approval instead of
# prompting on stdin. This enables VS Code StarkyGUI to gate all OS actions.
APPROVAL_URL = os.environ.get("ORCHESTRATOR_APPROVAL_URL")
APPROVAL_TOKEN = os.environ.get("ORCHESTRATOR_TOKEN")
RUN_ID = os.environ.get("ORCH_RUN_ID")
_approval_lock = threading.Lock()
_approval_callback = None
_approval_active = False
_approval_pending = None
_approval_result = None
_approval_event = threading.Event()

_HIGH_RISK_TOKENS = {
    # installs / package managers
    "pip", "pip3", "apt", "apt-get", "dnf", "yum", "pacman", "brew", "choco", "winget",
    # downloaders / remote execution helpers
    "curl", "wget", "powershell", "pwsh",
    # destructive filesystem
    "rm", "del", "rmdir", "rd",
    # system power / formatting
    "shutdown", "reboot", "format",
}


def _now_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


def _ensure_list(cmd: Sequence[str] | str) -> list[str]:
    if isinstance(cmd, str):
        return ["/bin/sh", "-c", cmd]
    return list(cmd)


def _prompt_confirm(cmd_str: str) -> bool:
    global _approval_active
    _approval_active = True
    if not sys.stdin.isatty():
        # Non-interactive: default deny for safety
        _approval_active = False
        return False
    try:
        ans = input(f"Allow command?\n  {cmd_str}\n[y/N]: ").strip().lower()
    except EOFError:
        ans = ""
    _approval_active = False
    return ans in {"y", "yes"}


def _approval_request_via_http(payload: dict[str, Any]) -> bool | None:
    """Send approval request to local bridge HTTP server. Return True to allow,
    False to deny, or None if the bridge is unavailable.
    """
    if not APPROVAL_URL or not APPROVAL_TOKEN:
        return None
    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url=urllib.parse.urljoin(APPROVAL_URL, "/v1/approve"),
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {APPROVAL_TOKEN}",
            },
        )
        with _approval_lock:
            with urllib.request.urlopen(req, timeout=300) as resp:
                if resp.status != 200:
                    return None
                body = resp.read().decode("utf-8", errors="replace")
                try:
                    obj = json.loads(body)
                except Exception:
                    return None
                decision = obj.get("allow")
                return bool(decision)
    except urllib.error.URLError:
        return None
    except Exception:
        return None


def set_approval_callback(cb) -> None:
    global _approval_callback
    _approval_callback = cb


def approval_active() -> bool:
    return bool(_approval_active)


def get_pending_approval() -> dict[str, Any] | None:
    return _approval_pending


def set_pending_approval_result(allow: bool) -> None:
    global _approval_pending, _approval_result, _approval_active
    with _approval_lock:
        _approval_result = bool(allow)
        _approval_pending = None
        _approval_active = False
        _approval_event.set()


def _truncate(s: str | bytes | None, limit: int = MAX_CAPTURE) -> str:
    if s is None:
        return ""
    if isinstance(s, bytes):
        try:
            s = s.decode("utf-8", errors="replace")
        except Exception:
            s = s.decode(errors="replace")
    s = str(s)
    if len(s) <= limit:
        return s
    return s[:limit] + f"\n… [truncated {len(s) - limit} chars]"


def _write_log(entry: dict[str, Any]) -> None:
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        # Best-effort logging; never raise
        pass


def run_cmd(
    cmd: Sequence[str] | str,
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    mode: str = "read",  # "read" safe auto-run, "write" prompts
    confirm: bool | None = None,
    timeout: float | None = None,
    shell: bool = False,
) -> dict[str, Any]:
    """
    Execute a command, capture stdout/stderr, log JSONL, and return a result dict:
    { 'rc': int, 'stdout': str, 'stderr': str, 'cmd': [...], 'cwd': str }
    """
    argv = _ensure_list(cmd) if not shell else ["/bin/sh", "-c", str(cmd)]
    cmd_str = " ".join(shlex.quote(x) for x in (cmd if isinstance(cmd, (list, tuple)) else [cmd]))

    def _classify_risk(argv_list: list[str], cmd_string: str) -> str:
        try:
            low_tokens = {str(x).strip().lower() for x in (argv_list or []) if str(x).strip()}
            # also scan the human string for common PowerShell web-download patterns
            cmd_low = (cmd_string or "").lower()
            if any(t in low_tokens for t in _HIGH_RISK_TOKENS):
                return "high"
            if "invoke-webrequest" in cmd_low or "iwr " in cmd_low or "irm " in cmd_low:
                return "high"
            if "curl " in cmd_low or "wget " in cmd_low:
                return "high"
        except Exception:
            pass
        return "medium"

    # Determine if we need user confirmation
    need_confirm = (mode == "write") if confirm is None else bool(confirm)
    if need_confirm:
        allowed: bool | None = None
        # Try bridge approval first
        payload = {
            "timestamp": _now_iso(),
            "run_id": RUN_ID,
            "cmd": argv,
            "cmd_str": cmd_str,
            "cwd": str(cwd or os.getcwd()),
            "env_keys": sorted(list((env or {}).keys())),
            "risk": _classify_risk(argv, cmd_str),
        }
        global _approval_active, _approval_pending, _approval_result
        _approval_active = True
        via_bridge = _approval_request_via_http(payload)
        if via_bridge is None:
            # Fall back to callback or interactive prompt
            if _approval_callback:
                cb_result = _approval_callback(cmd_str, payload)
                if cb_result is None:
                    if threading.current_thread() is threading.main_thread() and sys.stdin.isatty():
                        allowed = _prompt_confirm(cmd_str)
                    else:
                        with _approval_lock:
                            _approval_pending = {
                                "cmd_str": cmd_str,
                                "payload": payload,
                            }
                            _approval_result = None
                            _approval_event.clear()
                        waited = _approval_event.wait(timeout=300)
                        if waited:
                            allowed = bool(_approval_result)
                        else:
                            allowed = False
                else:
                    allowed = bool(cb_result)
            else:
                allowed = _prompt_confirm(cmd_str)
        else:
            allowed = bool(via_bridge)
        _approval_active = False
        if not allowed:
            entry = {
                "ts": _now_iso(),
                "cmd": argv,
                "cwd": str(cwd or os.getcwd()),
                "env_keys": sorted(list((env or {}).keys())),
                "mode": mode,
                "rc": None,
                "denied": True,
            }
            _write_log(entry)
            return {"rc": 126, "stdout": "", "stderr": "Denied by user", "cmd": argv, "cwd": str(cwd or os.getcwd())}

    try:
        p = subprocess.Popen(
            argv,
            cwd=str(cwd) if cwd else None,
            env={**os.environ, **(env or {})},
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            out, err = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            out, err = p.communicate()
            rc = 124
        else:
            rc = p.returncode
    except FileNotFoundError as e:
        out, err, rc = "", str(e), 127
    except Exception as e:
        out, err, rc = "", str(e), 1

    entry = {
        "ts": _now_iso(),
        "cmd": argv,
        "cwd": str(cwd or os.getcwd()),
        "env_keys": sorted(list((env or {}).keys())),
        "mode": mode,
        "rc": rc,
        "stdout": _truncate(out),
        "stderr": _truncate(err),
    }
    _write_log(entry)

    return {"rc": rc, "stdout": out or "", "stderr": err or "", "cmd": argv, "cwd": str(cwd or os.getcwd())}


def spawn_cmd(
    cmd: Sequence[str] | str,
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Spawn a detached process (no capture); still logs the intent."""
    argv = _ensure_list(cmd)
    rc = 0
    try:
        subprocess.Popen(
            argv,
            cwd=str(cwd) if cwd else None,
            env={**os.environ, **(env or {})},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        rc = 0
    except FileNotFoundError as e:
        rc = 127
    except Exception:
        rc = 1
    entry = {
        "ts": _now_iso(),
        "cmd": argv,
        "cwd": str(cwd or os.getcwd()),
        "env_keys": sorted(list((env or {}).keys())),
        "mode": "spawn",
        "rc": rc,
    }
    _write_log(entry)
    return rc
