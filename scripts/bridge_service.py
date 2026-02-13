#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

# Allow running without package install
BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

RUNTIME_DIR = BASE_DIR / "runtime"
BRIDGE_STATE = RUNTIME_DIR / "bridge.json"
PID_PATH = RUNTIME_DIR / "bridge.pid"
LOG_PATH = RUNTIME_DIR / "bridge_service.log"


def _bridge_alive(url: str, token: str, timeout: float = 1.5) -> bool:
    url = (url or "").strip().rstrip("/")
    token = (token or "").strip()
    if not url or not token:
        return False
    try:
        req = urllib.request.Request(
            url=urllib.parse.urljoin(url + "/", "v1/status"),
            method="GET",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status) == 200
    except Exception:
        return False


def _load_bridge_state() -> tuple[str, str]:
    try:
        if not BRIDGE_STATE.exists():
            return "", ""
        obj = json.loads(BRIDGE_STATE.read_text(encoding="utf-8") or "{}")
        return str(obj.get("url") or "").strip(), str(obj.get("token") or "").strip()
    except Exception:
        return "", ""


def _load_pid() -> int:
    try:
        if not PID_PATH.exists():
            return 0
        obj = json.loads(PID_PATH.read_text(encoding="utf-8") or "{}")
        return int(obj.get("pid") or 0)
    except Exception:
        return 0


def _save_pid(pid: int) -> None:
    try:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        PID_PATH.write_text(json.dumps({"pid": int(pid), "ts": time.time()}, ensure_ascii=True, indent=2), encoding="utf-8")
        try:
            os.chmod(str(PID_PATH), 0o600)
        except Exception:
            pass
    except Exception:
        pass


def _clear_pid() -> None:
    try:
        if PID_PATH.exists():
            PID_PATH.unlink()
    except Exception:
        pass


def cmd_status() -> int:
    url, token = _load_bridge_state()
    pid = _load_pid()
    alive = _bridge_alive(url, token) if url and token else False
    if alive:
        print(f"Bridge: running at {url}")
    else:
        print("Bridge: not running (or unreachable).")
    if pid:
        print(f"PID file: {pid} ({PID_PATH})")
    return 0


def cmd_start(port: int = 0, force: bool = False) -> int:
    url, token = _load_bridge_state()
    if not force and url and token and _bridge_alive(url, token):
        print(f"Bridge already running at {url}")
        return 0

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    log = LOG_PATH.open("a", encoding="utf-8")

    cmd = [sys.executable, str(BASE_DIR / "scripts" / "run_bridge.py")]
    if port:
        cmd += ["--port", str(int(port))]
    if force:
        cmd.append("--force")

    kwargs: dict = {"stdout": log, "stderr": log}
    if os.name == "nt":
        # DETACHED + NEW_PROCESS_GROUP so it survives when this terminal exits.
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True

    p = subprocess.Popen(cmd, cwd=str(BASE_DIR), **kwargs)  # noqa: S603
    _save_pid(p.pid)

    # Wait briefly for runtime/bridge.json to appear + become reachable.
    for _ in range(20):
        url, token = _load_bridge_state()
        if url and token and _bridge_alive(url, token, timeout=0.8):
            print(f"Bridge started at {url} (pid={p.pid}). Logs: {LOG_PATH}")
            return 0
        time.sleep(0.15)

    print(f"Bridge spawned (pid={p.pid}) but not reachable yet. Check logs: {LOG_PATH}")
    return 0


def cmd_stop(force: bool = False) -> int:
    pid = _load_pid()
    if not pid:
        url, token = _load_bridge_state()
        if url and token and _bridge_alive(url, token):
            print("Bridge is running, but no PID file exists (likely started by StarkyGUI).")
            print("Stop StarkyGUI to stop its bridge, or re-run start via bridge_service.py so we can manage PID.")
            return 0
        print("No managed bridge PID found.")
        return 0

    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:
            if force:
                try:
                    os.kill(pid, signal.SIGKILL)
                except Exception:
                    pass

    _clear_pid()
    print(f"Stop requested for pid={pid}.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Manage the local Starky bridge as a background service.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show bridge status")

    p_start = sub.add_parser("start", help="Start bridge in background (writes runtime/bridge.json)")
    p_start.add_argument("--port", type=int, default=0, help="Port to listen on (0 = auto)")
    p_start.add_argument("--force", action="store_true", help="Start a new bridge even if one is already running")

    p_stop = sub.add_parser("stop", help="Stop the managed bridge (PID file)")
    p_stop.add_argument("--force", action="store_true", help="Force kill (Unix only)")

    args = ap.parse_args()
    if args.cmd == "status":
        return cmd_status()
    if args.cmd == "start":
        return cmd_start(port=int(args.port or 0), force=bool(args.force))
    if args.cmd == "stop":
        return cmd_stop(force=bool(args.force))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

