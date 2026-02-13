#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

# Allow running without package install
BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

RUNTIME_DIR = BASE_DIR / "runtime"
PID_PATH = RUNTIME_DIR / "discord_bot.pid"
LOG_PATH = RUNTIME_DIR / "discord_bot_service.log"
TOKEN_PATH = RUNTIME_DIR / "discord_bot_token"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}"],
                capture_output=True,
                text=True,
                check=False,
            )
            txt = (res.stdout or "") + (res.stderr or "")
            return str(pid) in txt
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _load_pid() -> int:
    try:
        if not PID_PATH.exists():
            return 0
        data = json.loads(PID_PATH.read_text(encoding="utf-8") or "{}")
        return int(data.get("pid") or 0)
    except Exception:
        return 0


def _save_pid(pid: int) -> None:
    try:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        PID_PATH.write_text(json.dumps({"pid": int(pid), "ts": time.time()}, ensure_ascii=True, indent=2), encoding="utf-8")
        try:
            os.chmod(PID_PATH, 0o600)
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


def _token_from_env_or_file() -> tuple[str, str]:
    env_tok = (os.environ.get("DISCORD_BOT_TOKEN") or "").strip()
    if env_tok:
        return env_tok, "env"
    try:
        if TOKEN_PATH.exists():
            val = (TOKEN_PATH.read_text(encoding="utf-8") or "").strip()
            if val:
                return val, "file"
    except Exception:
        pass
    return "", ""


def cmd_status() -> int:
    pid = _load_pid()
    running = _pid_alive(pid)
    token, source = _token_from_env_or_file()
    print(f"Discord bot: {'running' if running else 'stopped'}")
    print(f"PID file: {PID_PATH}")
    if pid:
        print(f"PID: {pid}")
    print(f"Log: {LOG_PATH}")
    print(f"Token: {'configured' if token else 'missing'}{f' ({source})' if source else ''}")
    return 0


def cmd_start(force: bool = False) -> int:
    pid = _load_pid()
    if _pid_alive(pid):
        if not force:
            print(f"Discord bot already running (pid={pid})")
            return 0
        cmd_stop(force=True)

    token, source = _token_from_env_or_file()
    if not token:
        print("Missing token. Set DISCORD_BOT_TOKEN env var or use /remote bot token set TOKEN.")
        return 1

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    log = LOG_PATH.open("a", encoding="utf-8")
    env = os.environ.copy()
    env["DISCORD_BOT_TOKEN"] = token

    cmd = [sys.executable, str(BASE_DIR / "scripts" / "run_discord_bot.py")]
    kwargs: dict = {"stdout": log, "stderr": log, "env": env}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True

    p = subprocess.Popen(cmd, cwd=str(BASE_DIR), **kwargs)  # noqa: S603
    _save_pid(p.pid)

    # Give startup a moment; if it exits quickly, report failure.
    time.sleep(0.6)
    if not _pid_alive(p.pid):
        _clear_pid()
        print(f"Discord bot exited during startup. Check log: {LOG_PATH}")
        return 1

    print(f"Discord bot started (pid={p.pid}, token={source}). Log: {LOG_PATH}")
    return 0


def cmd_stop(force: bool = False) -> int:
    pid = _load_pid()
    if pid <= 0:
        print("No managed Discord bot PID found.")
        return 0

    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
            time.sleep(0.2)
            if force and _pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
        except Exception:
            pass

    _clear_pid()
    print(f"Stop requested for Discord bot pid={pid}.")
    return 0


def cmd_token_status() -> int:
    token, source = _token_from_env_or_file()
    print(f"Discord token: {'configured' if token else 'missing'}{f' ({source})' if source else ''}")
    print(f"Token file: {TOKEN_PATH}")
    return 0


def cmd_token_set(token: str) -> int:
    tok = (token or "").strip()
    if not tok:
        print("Token is empty.")
        return 1
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(tok, encoding="utf-8")
    try:
        os.chmod(TOKEN_PATH, 0o600)
    except Exception:
        pass
    print(f"Saved Discord bot token to {TOKEN_PATH}")
    return 0


def cmd_token_clear() -> int:
    try:
        if TOKEN_PATH.exists():
            TOKEN_PATH.unlink()
    except Exception:
        pass
    print(f"Cleared Discord bot token file: {TOKEN_PATH}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Manage Discord DM bot as a background service.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="Show bot status")
    p_status.set_defaults(fn=lambda _: cmd_status())

    p_start = sub.add_parser("start", help="Start bot in background")
    p_start.add_argument("--force", action="store_true", help="Restart if already running")
    p_start.set_defaults(fn=lambda a: cmd_start(force=bool(a.force)))

    p_stop = sub.add_parser("stop", help="Stop managed bot process")
    p_stop.add_argument("--force", action="store_true", help="Force kill on POSIX")
    p_stop.set_defaults(fn=lambda a: cmd_stop(force=bool(a.force)))

    p_token_status = sub.add_parser("token-status", help="Show token status")
    p_token_status.set_defaults(fn=lambda _: cmd_token_status())

    p_token_set = sub.add_parser("token-set", help="Store bot token in runtime file")
    p_token_set.add_argument("token", help="Discord bot token")
    p_token_set.set_defaults(fn=lambda a: cmd_token_set(a.token))

    p_token_clear = sub.add_parser("token-clear", help="Delete stored token file")
    p_token_clear.set_defaults(fn=lambda _: cmd_token_clear())

    args = ap.parse_args()
    fn = getattr(args, "fn", None)
    if not fn:
        return 2
    return int(fn(args))


if __name__ == "__main__":
    raise SystemExit(main())
